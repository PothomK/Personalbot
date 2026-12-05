"""Approval decisions shared by project tools and sandbox writeback."""
import re
from collections import Counter
from pathlib import PureWindowsPath


def credential_path(path):
    p = PureWindowsPath(path.lower())
    return (p.name in {"login data", "logins.json", "key4.db", "credentials", ".netrc", ".npmrc",
                       ".pypirc", ".git-credentials", "credentials.json", "secrets.json"}
            or p.name == ".env" or p.name.startswith(".env.") and p.name not in {".env.example", ".env.sample", ".env.template"}
            or p.suffix in {".key", ".pem", ".p12", ".pfx"}
            or p.name in {"id_rsa","id_dsa","id_ed25519","id_ecdsa","id_ed25519_sk","id_ecdsa_sk"}
            or any(v in {".ssh", ".aws", ".gnupg"} for v in p.parts))


_CREDENTIAL = re.compile(
    r"\.env\b|\.ssh\b|\.aws\b|id_(?:rsa|ed25519|ecdsa)|login data|logins\.json|"
    r"private[ _-]?key|api[ _-]?key|access[ _-]?token|password|凭据|私钥|密码", re.I)
_DESTRUCTIVE = re.compile(
    r"\bgit\b[^\n;&|]*\breset\b[^\n;&|]*--hard|\bgit\s+clean\b[^\n;&|]*-[a-z]*f|"
    r"\b(?:remove-item|del|erase|rm|rmdir|rd|ri)\b[^\n;&|]*(?:-rec\w*|-[rf]*r[rf]*\b|/s\b)|"
    r"\b(?:drop\s+(?:database|table|schema)|truncate\s+table|delete\s+from)\b", re.I)
_SECURITY = re.compile(
    r"\b(?:set-netfirewallprofile|new-netfirewallrule|disable-netfirewallrule|set-acl|icacls|chmod)\b|"
    r"netsh\b.*(?:firewall|portproxy)|0\.0\.0\.0|\[::\]|公网|关闭防火墙", re.I)


def credential_request(text):
    return bool(_CREDENTIAL.search(text))

def credential_material(text):
    return bool(re.search(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
                          r"(?:api[_-]?key|password|access[_-]?token|client[_-]?secret)\s*[:=]\s*[\"']?[^\s\"']{5,}",text,re.I))

def external_risk(text):
    return credential_request(text) or bool(re.search(
        r"客户|私有源码|customer[_ -]?(?:id|name|email)|-----BEGIN .*KEY|"
        r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|Traceback \(most recent|(?:^|\n)\s*(?:def|class|import|function)\s", text,re.I))


def command_risks(text):
    # Registered CLI invocations quote each executable and argument separately.
    words = text.replace("'", "").replace('"', "")
    return [reason for pattern, reason in (
        (_DESTRUCTIVE, "可能成批删除数据或丢弃未提交修改"),
        (_SECURITY, "涉及访问控制、防火墙或对外监听"),
        (_CREDENTIAL, "涉及凭据或敏感配置"),
    ) if pattern.search(words)]


def lost_paths(changes):
    created = Counter(ch.after for ch in changes if ch.before is None)
    lost = set()
    for ch in changes:
        if ch.before is None or ch.after or ch.before == ch.after:
            continue
        if created[ch.before]:
            created[ch.before] -= 1
        else:
            lost.add(ch.path.casefold())
    return lost


def change_risk(changes, previous_losses=()):
    for ch in changes:
        p = PureWindowsPath(ch.path.lower())
        if credential_path(ch.path) or ".git" in p.parts or p.name == "authorized_keys":
            return "将改动凭据、安全配置或版本控制数据"
        if ch.before is not None and (p.suffix in {".db", ".sqlite", ".sqlite3", ".mdb", ".mdf", ".db3"}
                                      or ch.before.startswith(b"SQLite format 3\x00")):
            return "将改写或删除已有数据库文件"
        if ch.after and p.suffix in {".ps1",".bat",".cmd",".sh",".sql"}:
            before = set((ch.before or b"").decode("utf8","replace").splitlines())
            added = "\n".join(line for line in ch.after.decode("utf8","replace").splitlines() if line not in before)
            if _SECURITY.search(added) or _DESTRUCTIVE.search(added):
                return "将保存可能删除数据或更改安全设置的脚本"
    # Moving ordinary files preserves the data under a new name.
    lost = lost_paths(changes)
    if lost and len(lost.union(previous_losses)) > 1:
        return "本轮将删除或清空多个文件"
    return ""
