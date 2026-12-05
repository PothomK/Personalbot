"""Preview immutable skill files before installing. No installer or skill code runs here."""
import base64
import io
import json
import re
import secrets
import sqlite3
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from project import Notice
from provider import NoRedirect
from storage import db, topic
from workspace import relative
from plugin_mentions import named

MAX_BYTES = 8 * 1024 * 1024
NAME = re.compile(r"[\w][\w.-]{0,63}", re.UNICODE)
REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
previews = {}
preview_lock = threading.Lock()


def initialize(c):
    c.execute("create table if not exists skills(name text primary key collate nocase, source text not null)")
    c.execute("create table if not exists skill_files(skill text, path text, data blob not null, primary key(skill,path))")
    if "enabled" not in {row[1] for row in c.execute("pragma table_info(skills)")}:
        c.execute("alter table skills add column enabled integer not null default 0")
        if c.execute("select 1 from sqlite_master where type='table' and name='skill_enabled'").fetchone():
            c.execute("update skills set enabled=1 where name in (select skill from skill_enabled)")


def valid_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name) or name != relative(name):
        raise Notice("技能名应为 1 至 64 个字母、汉字、数字、点、下划线或连字符。")
    return name


def validated_files(pairs):
    files, spellings, dirs = {}, {}, set()
    size = 0
    for path, data in pairs:
        if not isinstance(path, str) or len(path) > 220 or path != relative(path) or not isinstance(data, bytes):
            raise Notice("技能文件含无效相对路径。")
        parts = path.split("/")
        for i in range(len(parts)):
            name = "/".join(parts[:i+1])
            if spellings.setdefault(name.casefold(), name) != name:
                raise Notice("技能文件有大小写冲突。")
            if i < len(parts)-1:
                if name in files:
                    raise Notice("技能文件与目录重名。")
                dirs.add(name)
        if path in files or path in dirs:
            raise Notice("技能包包含重名文件或目录。")
        size += len(data)
        if size > MAX_BYTES or len(files) >= 256:
            raise Notice("单个技能包最多 256 个文件、解压后合计 8 MiB。")
        files[path] = data
    return files


def unpack(blob, selection=None):
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            members = [i for i in z.infolist() if not i.is_dir()]
            if len(members) > 30000:
                raise Notice("ZIP 的文件数超出上限。")
            prefix = ""
            if selection:
                found = [i.filename for i in members if i.filename.endswith("/"+selection+"/SKILL.md")]
                if not found and len([i for i in members if i.filename.count("/")==1 and i.filename.endswith("/SKILL.md")])==1:
                    found = [i.filename for i in members if i.filename.count("/")==1 and i.filename.endswith("/SKILL.md")]
                if len(found) != 1:
                    raise Notice("无法在来源仓库中唯一定位此技能。")
                prefix = found[0][:-len("SKILL.md")]
                members = [i for i in members if i.filename.startswith(prefix)]
            elif members and all("/" in i.filename for i in members):
                first = members[0].filename.partition("/")[0]+"/"
                if all(i.filename.startswith(first) for i in members):
                    prefix = first
            if sum(i.file_size for i in members) > MAX_BYTES or len(members)>256:
                raise Notice("技能包超过大小或文件数量限制。")
            for info in members:
                if info.filename != relative(info.filename) or stat.S_IFMT(info.external_attr >> 16) not in (0,stat.S_IFREG):
                    raise Notice("技能包只接受普通文件。")
            return validated_files((i.filename[len(prefix):], z.read(i)) for i in members)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise Notice("无效、加密或不支持的 ZIP 格式。") from None


def download(url, limit):
    # These URLs are constructed exclusively from fixed HTTPS hosts and validated slug components.
    req = urllib.request.Request(url, headers={"User-Agent":"Personalbot/3"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=25) as res:
            data = res.read(limit+1)
    except urllib.error.HTTPError as exc:
        raise Notice(f"在线技能服务返回 HTTP {exc.code}。") from None
    except OSError:
        raise Notice("无法连接在线技能服务，请检查网络并重试。") from None
    if len(data) > limit:
        raise Notice("在线技能仓库超过下载限制。")
    return data


def parse_skill(name, files):
    if "SKILL.md" not in files:
        raise Notice("技能根目录缺少 SKILL.md。")
    try:
        body = files["SKILL.md"].decode("utf-8-sig")
    except UnicodeError:
        raise Notice("SKILL.md 需要使用 UTF-8。") from None
    if not body.strip() or len(body.encode()) > 131072:
        raise Notice("SKILL.md 为空或超过 128 KiB。")
    if not name:
        match = re.match(r"^---\r?\n(.*?)\r?\n---(?:\s|$)",body,re.S)
        field = re.search(r"^name:\s*([^\r\n]+)$",match[1],re.M) if match else None
        name = field[1].strip().strip("'\"") if field else None
    return valid_name(name), body


def preview(files, source, name=None):
    import extensions
    units, servers = {}, {}
    if "plugin.json" in files:
        try:
            manifest = json.loads(files["plugin.json"])
            folders = manifest["skills"]
            servers = manifest["mcpServers"]
            if not isinstance(folders,list) or not folders or not isinstance(servers,dict) or not servers:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise Notice("plugin.json 需要 skills 目录列表和 mcpServers 服务清单。") from None
        for folder in folders:
            prefix = relative(folder)+"/"
            subset = {k[len(prefix):]:v for k,v in files.items() if k.startswith(prefix)}
            n, body = parse_skill(None,subset)
            if n in units:
                raise Notice("插件中的技能重名。")
            units[n] = subset, body
    else:
        n, body = parse_skill(name,files)
        units[n] = files, body
    service_info = extensions.preview_servers(servers) if servers else {}
    assets = files if any(v["type"] == "stdio" for v in service_info) else {}
    token = secrets.token_urlsafe(24)
    with preview_lock:
        now = time.monotonic()
        for key in list(previews):
            if previews[key][0] < now or len(previews)>=4:
                del previews[key]
        previews[token] = (now+900, units, source, servers, assets)
    return {"token":token, "source":source, "skills":[dict(name=n,files=sorted(f),body=b) for n,(f,b) in units.items()],
            "servers":service_info, "service_files":sorted(assets)}


def install(token):
    import extensions
    with preview_lock:
        item = previews.pop(token, None)
    if not item or item[0]<time.monotonic():
        raise Notice("安装预览已失效，请重新预览。")
    _, units, source, servers, assets = item
    try:
        with db() as c:
            c.execute("begin immediate")
            for n,(files,_) in units.items():
                c.execute("insert into skills(name,source) values(?,?)",(n,source))
                c.executemany("insert into skill_files values(?,?,?)",((n,k,v) for k,v in files.items()))
            if servers:
                extensions.install_servers(c,servers,assets=assets)
    except sqlite3.IntegrityError:
        raise Notice("已有同名技能或服务，此次安装已取消。") from None
    return list(units)


def dispatch(action, a):
    if action=="skills_search":
        query = a["query"].strip()
        if not 2 <= len(query) <= 100:
            raise Notice("搜索词需要 2 至 100 个字符。")
        rows = json.loads(download("https://skills.sh/api/search?"+urllib.parse.urlencode({"q":query,"limit":12}),512000))["skills"]
        return [{"name":r["skillId"],"repo":r["source"]} for r in rows if REPO.fullmatch(r.get("source") or "") and NAME.fullmatch(r.get("skillId") or "")][:12]
    if action=="skills_online_preview":
        n, repo = valid_name(a["name"]), a["repo"]
        if not REPO.fullmatch(repo):
            raise Notice("无效的来源仓库。")
        blob = download("https://codeload.github.com/"+repo+"/zip/HEAD", 24*1024*1024)
        return preview(unpack(blob,n), "https://skills.sh/"+repo+"/"+n, n)
    if action=="skills_preview":
        if "archive" in a:
            files = unpack(base64.b64decode(a["archive"],validate=True))
        else:
            files = validated_files((f["path"],base64.b64decode(f["data"],validate=True)) for f in a["files"])
        return preview(files, "本机导入", a.get("name"))
    if action=="skills_install":
        return install(a["token"])
    with db() as c:
        c.execute("begin immediate")
        current = topic(c,a["topic"])
        if action=="skills_list":
            return [dict(row, enabled=bool(row["enabled"])) for row in c.execute("select name,source,enabled from skills order by name")]
        if action=="skills_enable" and not current["archived"] and current["epoch"]==a.get("epoch"):
            n = valid_name(a["name"])
            if type(a["enabled"]) is not bool or not c.execute(
                "update skills set enabled=? where name=?", (a["enabled"], n)
            ).rowcount:
                raise Notice("技能不存在或授权无效。")
            return True
    raise Notice("请选择当前工作区，刷新后重试。")


def invocations(scope, question):
    with db() as c:
        scope.check(c)
        selected = []
        for row in c.execute("select name,source,enabled from skills order by name"):
            name = row["name"]
            if not named(question, name, "$"):
                continue
            if not row["enabled"]:
                if "$" + name.casefold() in question.casefold():
                    raise Notice("尚未启用技能 $" + name)
                continue
            files = {r["path"]: r["data"] for r in c.execute("select path,data from skill_files where skill=?", (name,))}
            selected.append((name, row["source"], files))
        return selected
