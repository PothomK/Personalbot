"""Receive a file card and a separate question using the actual SQLite, AES and PDF paths."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager


@contextmanager
def replace(obj, name, value):
    previous=getattr(obj,name)
    setattr(obj,name,value)
    try:
        yield
    finally:
        setattr(obj,name,previous)

if "--packaged" not in sys.argv:
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def encrypted_pdf(app):
    sys.path.insert(0,str(app/"vendor/pypdf-6.21.4.zip"))
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject, DictionaryObject
    writer=PdfWriter()
    page=writer.add_blank_page(width=240,height=120)
    font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),
                           NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
    stream=DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 15 70 Td (Resume fixture 9382) Tj ET")
    page[NameObject("/Contents")]=writer._add_object(stream)
    data=io.BytesIO()
    writer.write(data)
    key=bytes(range(16))
    script="""$aes=[Security.Cryptography.Aes]::Create()
$aes.Key=[byte[]](0..15)
$aes.Mode='ECB'
$raw=[Convert]::FromBase64String([Console]::ReadLine())
[Convert]::ToBase64String($aes.CreateEncryptor().TransformFinalBlock($raw,0,$raw.Length))"""
    ciphertext=subprocess.check_output(["powershell","-NoProfile","-Command",script],
                                       input=base64.b64encode(data.getvalue())+b"\n")
    return key,data.getvalue(),base64.b64decode(ciphertext)


def exercise(folder):
    os.environ["LOCALAPPDATA"]=folder
    import channels, weixin_files, server, agent
    from storage import db,initialize,state
    key,plain,cipher=encrypted_pdf(Path(server.__file__).parent)
    assert weixin_files.decrypt(cipher,base64.b64encode(key))==plain
    initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    with db() as c:
        c.execute("insert into channel_accounts values(1,'weixin','bot','',1,'')")
        c.execute("insert into channel_peers values(1,'paired','test',1)")
        account=dict(c.execute("select * from channel_accounts").fetchone())
    media=dict(encrypt_query_param="example",aes_key=base64.b64encode(key.hex().encode()).decode())
    card=dict(type=4,file_item=dict(file_name="简历.pdf",media=media))
    def message(mid,item,sender="paired"):
        return dict(message_id=mid,message_type=1,from_user_id=sender,context_token="test",item_list=[item])
    request=message("file",card)
    incoming=[message("unknown",card,"stranger"),request,request,
              message("ask",dict(type=1,text_item={"text":"总结刚才的文件"}))]
    stopped=threading.Event()
    def poll(*args,**kw):
        if not incoming:
            stopped.set()
            return {}
        batch=incoming.copy()
        incoming.clear()
        return dict(msgs=batch,get_updates_buf="finished")
    sent={}
    def model(cfg,messages,tools):
        if messages[-1]["role"]=="tool":
            assert "Resume fixture 9382" in messages[-1]["content"]
            return {"role":"assistant","content":"读到简历正文 9382"}
        prompt=messages[-1]["content"]
        previous=json.loads(prompt.split("本话题较早附件：\n")[1].splitlines()[0])
        assert previous[0]["name"]=="简历.pdf"
        return {"role":"assistant","tool_calls":[{"id":"read","type":"function","function":{
            "name":"read_attachment","arguments":json.dumps({"id":previous[0]["id"]})}}]}
    def send(account,secret,row,text,ctx,label):
        sent[row["mid"]]=text
    downloads=[]
    class CDN:
        def open(self,url,timeout):
            downloads.append(url)
            return io.BytesIO(cipher)
    with replace(channels.protocol,"wx",poll),replace(weixin_files,"build_opener",lambda *_:CDN()), \
         replace(channels.provider,"put_key",lambda *_:None),replace(channels.provider,"key",lambda *_:"test"), \
         replace(channels.provider.vault,"CredDeleteW",lambda *_:True),replace(agent,"completion",model), \
         replace(channels.protocol,"send",send):
        channels.listen(account,"test",stopped)
        assert downloads==[weixin_files.CDN+"/download?encrypted_query_param=example"]
        initialize()  # crash after cursor commit, before turn creation
        stopped.clear()
        for _ in range(180):
            channels.tick(account,"test",stopped)
            if "ask" in sent: break
            time.sleep(.03)
        assert "已收到 简历.pdf" in sent["file"] and sent["ask"]=="读到简历正文 9382",sent
        assert "配对码" in sent["unknown"]
        with db() as c:
            assert c.execute("select count(*) from channel_files").fetchone()[0]==0
            assert c.execute("select count(*) from attachments").fetchone()[0]==1
            tid=c.execute("select topic from channel_requests where mid='file'").fetchone()[0]
        assert state(tid)["turns"][0]["attachments"][0]["size"]==len(plain)
        bad=message("bad",dict(type=4,file_item=dict(file_name="bad.pdf",media={"full_url":"http://localhost","aes_key":""})))
        msg=channels.protocol.weixin_message(bad)
        channels.prepare_files(1,msg)
        channels.receive(1,msg)
        channels.tick(account,"test",stopped)
        assert "无法从微信下载" in sent["bad"] and len(downloads)==1
    print("PASS file card, scoped download, native AES, PDF extraction, deduplication, restart, separate question, attachment tool and error reply")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        exercise(folder)
