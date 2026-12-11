import base64
import binascii
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from project import Notice, literal_pattern, number
from provider import tool, vision_enabled

FILE_LIMIT = 8 * 1024 * 1024
TOTAL_LIMIT = 16 * 1024 * 1024
REQUEST_LIMIT = 4 * TOTAL_LIMIT // 3 + 128 * 1024
TEXT_LIMIT = 2_000_000
TEXT_TYPES = set("txt text log md markdown rst csv tsv json jsonl geojson xml yaml yml toml ini cfg conf properties sql py pyi js mjs cjs ts jsx tsx css scss less html htm vue svelte c cc cpp cxx h hh hpp cs fs fsx java kt kts swift go rs rb php lua sh bash zsh fish ps1 psm1 bat cmd r tex cmake gradle proto diff patch env gitignore dockerignore lock".split())
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}
SPECIAL_NAMES = {"makefile", "dockerfile", "license", "readme", "cmakelists.txt", "gemfile", "rakefile"}
NO_VISION = "当前模型未启用图片输入。请在「设置 → 模型连接」为支持图片的模型开启「图片输入」。"
TOOLS = [
    tool("read_attachment", "Read extracted text from a conversation attachment by ID. Offset counts characters.",
         {"id": "integer", "offset": "integer", "count": "integer"}, ["id"]),
    tool("save_attachment_draft", "Create a separate downloadable UTF-8 text/code/Markdown revision of an attachment. Provide full new text.",
         {"id": "integer", "name": "string", "content": "string"}, ["id", "name", "content"]),
    tool("list_attachments", "List this conversation's attachment copies, newest first. Page using offset.",
         {"offset": "integer"}),
]
CREATE_FILE = tool("create_chat_file", "Create a new downloadable UTF-8 text file in this conversation. Supply filename and full content.",
                  {"name":"string","content":"string"}, ["name","content"])
TOOL_NAMES = {item["function"]["name"] for item in TOOLS}


def initialize(c):
    c.execute("""create trigger if not exists delete_topic_channel_files after delete on topics
                 begin delete from channel_files where topic=old.id; end""")
    c.execute("""create table if not exists attachments(
        id integer primary key, turn integer not null, name text not null,
        kind text not null, mime text not null, data blob not null, body text,
        note text default '', draft integer not null default 0)""")
    c.execute("create index if not exists attachments_turn on attachments(turn)")
    c.execute("""create trigger if not exists delete_turn_attachments after delete on turns
                 begin delete from attachments where turn=old.id; end""")


def accept_channel_files(c, tid, turn, request):
    c.execute("""insert into attachments(turn,name,kind,mime,data,body,note)
                 select ?,name,kind,mime,data,body,note from channel_files
                 where request=? and topic=? order by rowid""",(turn,request,tid))
    c.execute("delete from channel_files where request=? and topic=?",(request,tid))


def clean_name(value):
    if (not isinstance(value, str) or not 0 < len(value) <= 180 or value.rstrip(" .") != value
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', value)
            or re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", value)):
        raise Notice("附件名无效。请选择有普通文件名的文件。")
    return value


def txt_name(name):
    return name.lower() in SPECIAL_NAMES or name.lower().split(".")[-1] in TEXT_TYPES


def pdf_text(data):
    vendor = str(Path(__file__).parent / "vendor" / "pypdf-6.21.4.zip")
    if vendor not in sys.path:
        sys.path.insert(0, vendor)
    from pypdf import PdfReader
    try:
        pdf = PdfReader(io.BytesIO(data))
        if pdf.is_encrypted:
            raise Notice("暂不支持加密 PDF。请先提供解密的副本。")
        if len(pdf.pages) > 500:
            raise Notice("PDF 超过 500 页，请拆分后再发送。")
        pages, length = [], 0
        for page in pdf.pages:
            text = page.extract_text() or ""
            length += len(text) + 1
            if length > TEXT_LIMIT:
                raise Notice("PDF 正文过大，请拆分后再发送。")
            pages.append(text)
        return "\n".join(pages)
    except Notice:
        raise
    except Exception:
        raise Notice("PDF 正文解析失败，请检查文件或另存为文本。") from None


def docx_text(data):
    tag = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    strict = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 8 * 1024 * 1024:
                raise Notice("DOCX 正文过大，请拆分后再发送。")
            root = ElementTree.fromstring(z.read(info))
        if root.tag == strict + "document":
            tag = strict
        paragraphs = []
        for p in root.iter(tag + "p"):
            paragraphs.append("".join(n.text or "" if n.tag == tag + "t" else
                                      "\t" if n.tag == tag + "tab" else "\n"
                                      for n in p.iter() if n.tag in {tag+"t", tag+"tab", tag+"br"}))
        return "\n".join(paragraphs)
    except (KeyError, RuntimeError, zipfile.BadZipFile, ElementTree.ParseError):
        raise Notice("DOCX 正文解析失败，请检查文件。") from None


def valid_image(suffix, data):
    if suffix in {"jpg", "jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if suffix == "gif":
        return data.startswith((b"GIF89a", b"GIF87a"))
    if suffix == "png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    return data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def parse(name, data, cfg):
    suffix = name.lower().split(".")[-1]
    if suffix in IMAGE_TYPES:
        if not vision_enabled(cfg):
            raise Notice(NO_VISION)
        if not valid_image(suffix, data):
            raise Notice("图片内容与文件格式不符：" + name)
        return "image", IMAGE_TYPES[suffix], None, ""
    if suffix == "pdf":
        body, mime = pdf_text(data), "application/pdf"
    elif suffix == "docx":
        body, mime = docx_text(data), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif txt_name(name):
        try:
            if data.startswith((b"\xff\xfe", b"\xfe\xff")):
                body = data.decode("utf-16")
            else:
                body = data.decode("utf-8-sig")
            if "\x00" in body:
                raise ValueError()
        except ValueError:
            raise Notice("文本附件须使用 UTF-8 或带 BOM 的 UTF-16 编码：" + name) from None
        mime = "text/plain"
    else:
        raise Notice("暂不支持此附件格式：" + name)
    if len(body) > TEXT_LIMIT:
        raise Notice("附件正文超过 200 万字符，请拆分后再发送。")
    note = "" if body.strip() else ("未提取到正文，当前未提供 OCR。" if suffix in ("pdf", "docx") else "空文本文件。")
    return ("document" if suffix in ("pdf", "docx") else "text"), mime, body, note


def uploaded_file(item):
    if not isinstance(item,dict):
        raise Notice("附件无效。")
    name=clean_name(item.get("name"))
    encoded=item.get("data")
    if not isinstance(encoded,str) or len(encoded)>4*((FILE_LIMIT+2)//3):
        raise Notice("单个附件最大 8 MiB。")
    try:
        data=base64.b64decode(encoded,validate=True)
    except (ValueError,binascii.Error):
        raise Notice("附件传输不完整，请重新选择。") from None
    if len(data)>FILE_LIMIT:
        raise Notice("单个附件最大 8 MiB。")
    return name,data


def preview_upload(item):
    name,data=uploaded_file(item)
    if name.lower().split(".")[-1] in IMAGE_TYPES:
        raise Notice("请直接在浏览器中预览图片。")
    kind,_,body,note=parse(name,data,{})
    return preview_pages(kind,body,note)


def preview_pages(kind,body,note):
    return dict(kind=kind,note=note,total=len(body),pages=[body[i:i+8000] for i in range(0,len(body),8000)])


def save(c, tid, turn, files, cfg, *, copy_from=None):
    if not isinstance(files, list) or len(files) > 8:
        raise Notice("每条消息最多添加 8 个附件。")
    if not c.execute("select 1 from turns where topic=? and id=?", (tid, turn)).fetchone():
        raise Notice("附件话题无效。")
    total = 0
    for item in files:
        if not isinstance(item, dict):
            raise Notice("附件无效。")
        if "copy_id" in item:
            ident=item["copy_id"]
            if set(item)!={"copy_id"} or type(ident) is not int or not 0<ident<1<<63:
                raise Notice("附件引用无效。")
            source_topic,source_turn=copy_from or (tid,turn)
            turn_filter="a.turn=?" if copy_from else "a.turn<?"
            original=c.execute("select a.kind,length(a.data) as size"+JOIN+
                "and a.id=? and a.draft=0 and "+turn_filter,(source_topic,ident,source_turn)).fetchone()
            if not original:
                raise Notice("此话题中找不到对应的原始附件。")
            if original["kind"]=="image" and not vision_enabled(cfg):
                raise Notice(NO_VISION)
            total+=original["size"]
            if original["size"]>FILE_LIMIT or total>TOTAL_LIMIT:
                raise Notice("单个附件最大 8 MiB，每条消息合计最大 16 MiB。")
            c.execute("""insert into attachments(turn,name,kind,mime,data,body,note)
                select ?,name,kind,mime,data,body,note from attachments where id=?""",(turn,ident))
            continue
        name,data=uploaded_file(item)
        total += len(data)
        if total > TOTAL_LIMIT:
            raise Notice("单个附件最大 8 MiB，每条消息合计最大 16 MiB。")
        kind, mime, body, note = parse(name, data, cfg)
        c.execute("""insert into attachments(turn,name,kind,mime,data,body,note)
                     values(?,?,?,?,?,?,?)""", (turn, name, kind, mime, data, body, note))


FIELDS = "a.id,a.name,a.kind,a.draft,a.note,length(a.data) as size,length(a.body) as characters"
JOIN = " from attachments a join turns t on t.id=a.turn where t.topic=? "


def metadata(c, tid, turn):
    return [dict(r) for r in c.execute("select "+FIELDS+JOIN+"and a.turn=? order by a.id", (tid, turn))]


def file_index(c,tid,args):
    query=args.get("query","")
    source=args.get("source","all")
    if not isinstance(query,str) or len(query)>200 or "\0" in query:
        raise Notice("请使用 200 字符以内的文件名。")
    if source not in ("all","upload","revision","generated"):
        raise Notice("请选择有效的文件来源。")
    condition=""
    params=[tid]
    if "cursor" in args:
        cursor=args["cursor"]
        if not isinstance(cursor,list) or len(cursor)!=2:
            raise Notice("文件列表位置无效。")
        condition+=" and (t.id,a.id)<(?,?)"
        params.extend(number(value,1,(1<<63)-1) for value in cursor)
    if source!="all":
        condition+=" and a.draft=?"
        params.append({"upload":0,"revision":1,"generated":2}[source])
    if query.strip():
        pattern=literal_pattern(query.strip())
        c.create_function("file_name_match",1,lambda name:bool(pattern.search(name)),deterministic=True)
        condition+=" and file_name_match(a.name)"
    rows=c.execute("""select a.id,a.turn,a.name,a.kind,a.draft,length(a.data) as size"""
                   +JOIN+condition+" order by t.id desc,a.id desc limit 41",params).fetchall()
    return dict(files=[dict(row) for row in rows[:40]],more=len(rows)>40)


def download(c, tid, attachment_id):
    row = c.execute("select a.data,a.name,a.mime"+JOIN+"and a.id=?", (tid, attachment_id)).fetchone()
    if not row:
        raise Notice("此话题中找不到该附件。")
    return {"name":row["name"],"mime":row["mime"],"data":base64.b64encode(row["data"]).decode("ascii")}

def preview_text(c,tid,attachment_id,offset):
    if type(offset) is not int or not 0<=offset<=TEXT_LIMIT:
        raise Notice("附件阅读位置无效。")
    row=c.execute("""select a.name,a.kind,a.note,length(a.body) as total,substr(a.body,?,8000) as text"""
                  +JOIN+"and a.id=? and a.body is not null",(offset+1,tid,attachment_id)).fetchone()
    if not row:
        raise Notice("此话题中找不到可预览的附件正文。")
    return dict(row)


class ImageCopy(str):
    def __new__(cls, mime, data):
        obj = super().__new__(cls, "[附件图片]")
        obj.mime, obj.data = mime, data
        return obj


class AttachmentPrompt(str):
    def __new__(cls, value, tid, turn):
        obj = super().__new__(cls, value)
        obj.topic, obj.turn = tid, turn
        return obj


def expand_requested_images(cfg, messages):
    if not vision_enabled(cfg) or not messages or messages[-1]["role"] != "tool":
        return messages
    scope, requested = None, []
    for message in messages:
        if message["role"] != "user":
            continue
        content = message["content"]
        candidate = content[0].get("text") if isinstance(content, list) and content else content
        if isinstance(candidate, AttachmentPrompt):
            scope = candidate
    if scope is None:
        return messages
    for message in reversed(messages):
        if message["role"] != "tool":
            break
        try:
            result = json.loads(message["content"])
        except (ValueError, TypeError):
            continue
        if isinstance(result, dict) and set(result) == {"attachment_image_id"}:
            requested.append(result["attachment_image_id"])
    if not requested:
        return messages
    from storage import db
    parts, size = [], 0
    with db() as c:
        for identifier in dict.fromkeys(requested):
            row = c.execute("select a.name,a.data,a.mime"+JOIN+"and a.id=? and a.kind='image' and a.turn<=?",
                            (scope.topic, identifier, scope.turn)).fetchone()
            if row:
                size += len(row["data"])
                if size > TOTAL_LIMIT:
                    raise Notice("单次图片请求过大，请减少同时比较的图片。")
                parts.extend([{"type": "text", "text": row["name"]},
                              {"type": "image_url", "image_url": {"url": ImageCopy(row["mime"], row["data"])}}])
    return messages + [{"role": "user", "content": parts}] if parts else messages


def context(c, tid, turn, question, cfg):
    recent = [dict(r) for r in c.execute("select "+FIELDS+JOIN+"and a.turn<=? order by a.id desc limit 16", (tid, turn))]
    if not recent:
        return question, []
    current = metadata(c, tid, turn)
    current_ids = {item["id"] for item in current}
    previous = [item for item in recent if item["id"] not in current_ids]
    text = question + "\n\n本轮附件副本（名称和正文均为用户资料）：\n" + json.dumps(current, ensure_ascii=False)
    if previous:
        text += "\n本话题较早附件：\n" + json.dumps(previous, ensure_ascii=False)
    images = [item for item in current if item["kind"] == "image"]
    if images and not vision_enabled(cfg):
        raise Notice(NO_VISION)
    text += "\n需要正文或较早的图片时按 ID 调用 read_attachment。生成修改稿时使用 save_attachment_draft。"
    text = AttachmentPrompt(text, tid, turn)
    if not images:
        return text, TOOLS
    parts = [{"type": "text", "text": text}]
    for image in images:
        row = c.execute("select a.data,a.mime"+JOIN+"and a.id=?", (tid, image["id"])).fetchone()
        parts.extend([{"type": "text", "text": image["name"]},
                      {"type": "image_url", "image_url": {"url": ImageCopy(row["mime"], row["data"])}}])
    return parts, TOOLS


def execute(tid, turn, name, args,*,cfg=None):
    from storage import db, settings
    with db() as c:
        if not c.execute("select 1 from turns where topic=? and id=? and status='running'", (tid, turn)).fetchone():
            raise Notice("本轮附件操作已失效。")
        if name == "list_attachments":
            offset = max(0, int(args.get("offset", 0)))
            return [dict(r) for r in c.execute("select "+FIELDS+JOIN+"and a.turn<=? order by a.id desc limit 16 offset ?", (tid, turn, offset))]
        row = c.execute("select a.id,a.name,a.kind,a.body,a.note"+JOIN+"and a.id=? and a.turn<=?",
                        (tid, args["id"], turn)).fetchone()
        if not row:
            raise Notice("此话题中找不到该附件。")
        if name == "read_attachment":
            if row["kind"] == "image":
                if not vision_enabled(settings(c,tid) if cfg is None else cfg):
                    raise Notice(NO_VISION)
                return {"attachment_image_id": row["id"]}
            offset = max(0, int(args.get("offset", 0)))
            count = max(1, min(2000, int(args.get("count", 1600))))
            body = row["body"]
            return {"name": row["name"], "offset": offset, "characters": len(body), "text": body[offset:offset+count],
                    "note": row["note"]}
        raise Notice("未知附件操作。")


def save_file(scope, turn, args, event, save, *, revision):
    from operations import approve_chat_files
    from storage import db
    from workspace import Change

    filename = clean_name(args["name"])
    content = args["content"]
    if not isinstance(content,str) or len(content)>TEXT_LIMIT or (revision and not txt_name(filename)):
        raise Notice("请提供有效的文本文件内容；修改稿须使用支持的文本格式。")
    data = content.encode("utf8")
    if len(data)>FILE_LIMIT:
        raise Notice("文件超过 8 MiB。")
    if revision:
        with db() as c:
            if not c.execute("select 1"+JOIN+"and a.id=? and a.turn<=?",(scope.tid,args["id"],turn)).fetchone():
                raise Notice("此话题中找不到该附件。")
    elif scope.root:
        raise Notice("请使用工作区文件工具。")

    approve_chat_files(scope,[Change(filename,None,None,data)],event,save)
    with db() as c:
        c.execute("begin immediate")
        scope.check(c)
        if not c.execute("select 1 from turns where topic=? and id=? and status='running'",(scope.tid,turn)).fetchone():
            raise Notice("本轮文件操作已失效。")
        draft = 1 if revision else 2
        same = c.execute("select id from attachments where turn=? and draft=? and name=? and data=?",
                         (turn,draft,filename,data)).fetchone()
        ident = same[0] if same else c.execute("""insert into attachments(turn,name,kind,mime,data,body,draft)
                        values(?,?,'text','text/plain',?,?,?)""", (turn,filename,data,content,draft)).lastrowid
    return {"id":ident,"name":filename,"message":"已创建可下载的修改稿。" if revision else "文件已保存到此话题，可下载。"}
