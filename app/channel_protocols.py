"""Text transports adapted from nanobot 149d2b8. See vendor/nanobot-LICENSE.txt."""
import base64
import hashlib
import json
from pathlib import Path
import secrets
import sys
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, build_opener

from project import Notice
from provider import NoRedirect

sys.path.insert(0, str(Path(__file__).parent / "vendor/chat-protocols.zip"))
WEIXIN = "https://ilinkai.weixin.qq.com"
FEISHU = "https://open.feishu.cn"
REGISTRATION = "https://accounts.feishu.cn/oauth/v1/app/registration"


def http(url, body=None, headers=None, *, form=False, timeout=35):
    headers = dict(headers or {})
    data = None
    if body is not None:
        data = urlencode(body).encode() if form else json.dumps(body).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    try:
        response = build_opener(NoRedirect()).open(Request(url,data,headers),timeout=timeout)
    except HTTPError as exc:
        if not (form and exc.code == 400):
            raise Notice(f"平台 HTTP {exc.code}，请检查网络、应用权限和凭据。") from None
        response = exc
    with response:
        result = json.load(response)
    if form:
        return result  # OAuth registration reports pending authorization as an HTTP 400.
    for key in ("code","ret","errcode"):
        if result.get(key) not in (0,None):
            code = result[key]
            raise Notice(f"平台返回错误码 {code}。" if isinstance(code,int) else "平台拒绝了请求。")
    return result


def wx(base, path, body=None, token="", timeout=45):
    host = urlsplit(base)
    if host.scheme != "https" or not (host.hostname or "").endswith(".weixin.qq.com") or host.netloc != host.hostname:
        raise Notice("微信登录返回了未知服务地址。")
    headers = {"AuthorizationType":"ilink_bot_token","iLink-App-Id":"bot",
               "iLink-App-ClientVersion":str(0x020406),
               "X-WECHAT-UIN":base64.b64encode(str(secrets.randbits(32)).encode()).decode()}
    if token:
        headers["Authorization"] = "Bearer "+token
    if body is not None and not path.startswith("get_bot_qrcode?"):
        body = dict(body,base_info={"channel_version":"2.4.6","bot_agent":"Personalbot"})
    return http(base.rstrip("/")+"/ilink/bot/"+path,body,headers,timeout=timeout)


def login_begin(kind):
    if kind == "weixin":
        data = wx(WEIXIN,"get_bot_qrcode?bot_type=3",{"local_token_list":[]})
        return data["qrcode"],data["qrcode_img_content"],WEIXIN
    methods = http(REGISTRATION,{"action":"init"},form=True).get("supported_auth_methods",[])
    if "client_secret" not in methods:
        raise Notice("飞书暂未提供此扫码授权方式，可使用已有机器人凭据。")
    data = http(REGISTRATION,{"action":"begin","archetype":"PersonalAgent",
                "auth_method":"client_secret","request_user_info":"open_id"},form=True)
    url = data["verification_uri_complete"].replace("https://open.feishu.cn/page/launcher?",
                                                      "https://open.feishu.cn/page/cli?")
    return data["device_code"],url,REGISTRATION


def login_poll(kind, session, verify):
    if kind == "feishu":
        result = http(REGISTRATION,{"action":"poll","tp":"ob_app","device_code":session["device"]},form=True)
        if result.get("client_id") and result.get("client_secret"):
            return result["client_id"],result["client_secret"],FEISHU
        if result.get("error") in ("expired_token","access_denied"):
            raise Notice("授权已过期或取消，请重新扫码。")
    else:
        params = {"qrcode":session["device"]}
        if verify:
            params["verify_code"] = verify
        result = wx(session["base"],"get_qrcode_status?"+urlencode(params))
        status = result.get("status")
        if status == "confirmed" and result.get("bot_token"):
            account = result.get("ilink_bot_id") or result.get("ilink_user_id")
            if not account:
                raise Notice("微信未返回账号标识，请重新授权。")
            return account,result["bot_token"],result.get("baseurl") or WEIXIN
        if status == "scaned_but_redirect":
            session["base"] = "https://"+result["redirect_host"].removeprefix("https://")
        if status in ("expired","verify_code_blocked","binded_redirect"):
            raise Notice("请重新发起微信扫码授权。")
        session["challenge"] = status == "need_verifycode"


def qr_matrix(url):
    import qrcode
    qr = qrcode.QRCode(border=4)
    qr.add_data(url)
    return qr.get_matrix()


def weixin_message(msg):
    sender = msg.get("from_user_id","")
    mid = msg.get("message_id") or msg.get("seq")
    if (msg.get("message_type") != 1 or not sender or sender.endswith("@chatroom")
            or msg.get("group_id") or not mid or not msg.get("context_token")):
        return
    text = "\n".join(i["text_item"]["text"] for i in msg.get("item_list",[])
                     if i.get("type")==1 and i.get("text_item",{}).get("text"))
    if text.strip():
        return dict(mid=str(mid),sender=sender,chat=sender,text=text,group=False,
                    thread=False,context=msg["context_token"])


def feishu_message(payload, bot):
    if payload.get("header",{}).get("event_type") != "im.message.receive_v1":
        return
    event = payload["event"]
    sender = event["sender"]
    msg = event["message"]
    if sender.get("sender_type")!="user" or msg.get("message_type")!="text" or msg.get("chat_type") not in ("p2p","group"):
        return
    group = msg["chat_type"]=="group"
    mentions = [m for m in msg.get("mentions",[]) if bot and m.get("id",{}).get("open_id")==bot]
    if group and not mentions:
        return
    text = json.loads(msg["content"]).get("text","")
    for mention in mentions:
        text = text.replace(mention["key"],"")
    if text.strip():
        return dict(mid=msg["message_id"],sender=sender["sender_id"]["open_id"],chat=msg["chat_id"],
                    text=text.strip(),group=group,thread=msg.get("thread_id") or "",context="")


def feishu_token(account,secret):
    return http(FEISHU+"/open-apis/auth/v3/tenant_access_token/internal",
                {"app_id":account,"app_secret":secret})["tenant_access_token"]


def feishu_listen(account, secret, stopped, receive, connected):
    from websockets.sync.client import connect
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame
    token = feishu_token(account,secret)
    info = http(FEISHU+"/open-apis/bot/v3/info",headers={"Authorization":"Bearer "+token})
    bot = (info.get("data") or info)["bot"]["open_id"]
    data = http(FEISHU+"/callback/ws/endpoint",{"AppID":account,"AppSecret":secret},{"locale":"zh"})["data"]
    url = data["URL"]
    service = int(parse_qs(urlsplit(url).query)["service_id"][0])
    interval = max(5,data.get("ClientConfig",{}).get("PingInterval",120))
    parts = {}
    with connect(url,proxy=None,close_timeout=2,open_timeout=15) as ws:
        connected()
        next_ping = 0
        while not stopped.is_set():
            now = time.monotonic()
            if now >= next_ping:
                ping = Frame(SeqID=0,LogID=0,service=service,method=0)
                ping.headers.add(key="type",value="ping")
                ws.send(ping.SerializeToString())
                next_ping = now+interval
            try:
                raw = ws.recv(timeout=1)
            except TimeoutError:
                continue
            frame = Frame.FromString(raw)
            headers = {h.key:h.value for h in frame.headers}
            if frame.method!=1 or headers.get("type")!="event":
                continue
            payload = frame.payload
            count = int(headers.get("sum",1))
            if count>1:
                parts = {k:v for k,v in parts.items() if now-v[0]<30}
                key = headers["message_id"]
                chunks = parts.setdefault(key,(now,{}))[1]
                chunks[int(headers["seq"])] = payload
                if len(chunks)<count:
                    continue
                payload = b"".join(chunks[i] for i in range(count))
                del parts[key]
            msg = feishu_message(json.loads(payload),bot)
            if msg:
                receive(msg)
            frame.payload = b'{"code":200}'
            ws.send(frame.SerializeToString())


def send(account, secret, row, text, context, label):
    stable_id = hashlib.sha256((str(row["id"])+"/"+row["mid"]+"/"+label).encode()).hexdigest()[:32]
    if account["kind"]=="weixin":
        wx(account["base"],"sendmessage",{"msg":{"from_user_id":"","to_user_id":row["sender"],
           "client_id":stable_id,"message_type":2,"message_state":2,"context_token":context,
           "item_list":[{"type":1,"text_item":{"text":text}}]}},secret)
    else:
        token = feishu_token(account["account"],secret)
        http(FEISHU+"/open-apis/im/v1/messages/"+quote(row["mid"],safe="")+"/reply",
             {"msg_type":"text","content":json.dumps({"text":text}),"uuid":stable_id,
              "reply_in_thread":bool(row["thread"])},{"Authorization":"Bearer "+token})

