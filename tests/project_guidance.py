import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from browser_flow import wait

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    repo=tmp/"项目"
    repo.mkdir()
    other=tmp/"其他"
    other.mkdir()
    tid=server.dispatch("new",dict(root=str(repo)))
    normal=repo/"AGENTS.md"
    override=repo/"AGENTS.override.md"
    normal.write_text("项目一约定",encoding="utf-8-sig")
    snapshots=[]

    def model(cfg,messages,tools):
        snapshots.append((messages,{t["function"]["name"] for t in tools}))
        return {"role":"assistant","content":"收到"}

    def send(text):
        server.dispatch("chat",dict(topic=tid,text=text))
        def latest():
            t=server.dispatch("state",dict(topic=tid))["turns"][-1]
            return t if t["question"]==text and t["status"]!="running" else None
        t=wait(latest)
        assert t["status"]=="done",t
        return t["events"]

    def guidance():
        return [m["content"] for m in snapshots[-1][0] if m["role"]=="user"
                and m["content"].startswith("当前工作区文件 ")]

    with patch.object(agent,"completion",model):
        assert send("一般问题")[0]["path"]=="AGENTS.md"
        assert len(guidance())==1 and "项目一约定" in guidance()[0]
        override.write_text("  ",encoding="utf8")
        assert send("空白覆盖文件")[0]["path"]=="AGENTS.md"
        override.write_text("覆盖约定 $fake @fake\n"+"样"*1800,encoding="utf8")
        event=send("/plan 制定方案")[0]
        assert event["path"]=="AGENTS.override.md" and "4 KiB" in event["detail"]
        assert len(guidance())==1 and "覆盖约定" in guidance()[0] and "项目一约定" not in str(snapshots[-1][0])
        assert "run_terminal" not in snapshots[-1][1] and "edit_files" not in snapshots[-1][1]
        override.write_text("password=fixture-only-secret",encoding="utf8")
        assert send("检查敏感文件")[0]["status"]=="error"
        assert not guidance() and "fixture-only-secret" not in str(snapshots[-1][0])
        override.write_bytes(b"\xffinvalid")
        assert send("不可解码文件")[0]["status"]=="error" and not guidance()
        assert not send("请记住：保持简洁") and len(snapshots)==5
        override.write_text("根目录规则",encoding="utf8")
        child=repo/"src"/"forms"
        child.mkdir(parents=True)
        sibling=repo/"src"/"payments"
        sibling.mkdir()
        (child.parent/"AGENTS.md").write_text("src 层规则",encoding="utf8")
        (child/"AGENTS.md").write_text("普通表单规则",encoding="utf8")
        (child/"AGENTS.override.md").write_text("覆盖表单规则",encoding="utf8")
        (sibling/"AGENTS.md").write_text("未被引用的同级规则",encoding="utf8")
        rules=send("/plan 检查「src/forms/doc.txt」和「src/forms/another.txt」")
        assert [e["path"] for e in rules]==["AGENTS.override.md","src/AGENTS.md","src/forms/AGENTS.override.md"]
        contents=guidance()[0]
        assert contents.index("根目录规则")<contents.index("src 层规则")<contents.index("覆盖表单规则")
        assert "未被引用的同级规则" not in contents and "普通表单规则" not in contents
        assert "edit_files" not in snapshots[-1][1]
        directories=send(r"只检查「src/forms/」和「src\forms\」")
        assert [e["path"] for e in directories]==[e["path"] for e in rules]
        assert "覆盖表单规则" in guidance()[0] and "未被引用的同级规则" not in guidance()[0]
        private=repo/".ssh"
        private.mkdir()
        (private/"AGENTS.md").write_text("private directory fixture",encoding="utf8")
        assert len(send("检查「.ssh/file.txt」和「../out/doc.txt」"))==1
        assert "private directory fixture" not in str(snapshots[-1][0]) and "覆盖表单规则" not in str(snapshots[-1][0])
        (other/"AGENTS.md").write_text("项目二约定",encoding="utf8")
        server.dispatch("move",dict(topic=tid,root=str(other)))
        assert send("切换工作区")[0]["path"]=="AGENTS.md"
        assert "项目二约定" in guidance()[0] and "项目一约定" not in str(snapshots[-1][0])
        tid=server.dispatch("new",{})
        assert not send("独立对话") and not guidance()
    print("PASS project guidance precedence, limits, encoding, sensitive content, plan permissions and scope changes")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))
