"""Text transports adapted from nanobot 149d2b8. See vendor/nanobot-LICENSE.txt."""
import base64
import hashlib
import json
from pathlib import Path
import secrets
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from project import Notice
from provider import NoRedirect

sys.path.insert(0, str(Path(__file__).parent / "vendor/chat-protocols.zip"))
WEIXIN = "https://ilinkai.weixin.qq.com"


def http(url, body=None, headers=None, *, timeout=35):
    headers = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        response = build_opener(NoRedirect()).open(Request(url,data,headers),timeout=timeout)
    except HTTPError as exc:
        if exc.code >= 500 or exc.code == 408:
            raise OSError("平台回执未确认。") from None
        raise Notice(f"平台 HTTP {exc.code}，请检查网络和登录凭据。") from None
    with response:
        result = json.load(response)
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


def login_begin():
    data = wx(WEIXIN,"get_bot_qrcode?bot_type=3",{"local_token_list":[]})
    return data["qrcode"],data["qrcode_img_content"],WEIXIN


def login_poll(session, verify):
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
    files = [i.get("file_item") for i in msg.get("item_list",[]) if i.get("type")==4]
    if text.strip() or files:
        result = dict(mid=str(mid),sender=sender,chat=sender,text=text.strip(),group=False,
                      thread=False,context=msg["context_token"])
        if files:
            result["file_items"] = files
        return result


def send(account, secret, row, text, context, label):
    stable_id = hashlib.sha256((str(row["id"])+"/"+row["mid"]+"/"+label).encode()).hexdigest()[:32]
    wx(account["base"],"sendmessage",{"msg":{"from_user_id":"","to_user_id":row["sender"],
       "client_id":stable_id,"message_type":2,"message_state":2,"context_token":context,
       "item_list":[{"type":1,"text_item":{"text":text}}]}},secret)
