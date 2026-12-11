import argparse
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    root=tmp/"project"
    root.mkdir()
    guide=root/"AGENTS.md"
    original=root/"README.md"
    original.write_text("Run make check",encoding="utf8")
    tid=server.dispatch("new",dict(root=str(root)))
    with server.db() as c:
        c.execute("insert into turns(topic,question,answer,status) values(?,'私有历史','别的任务','done')",(tid,))
    calls=[]
    draft="# 项目约定\n\n按 README.md 运行 make check。\n"
    def model(cfg,messages,tools):
        calls.append(1)
        names={t["function"]["name"] for t in tools}
        if messages[-1]["content"]=="读取约定":
            assert any(draft in m.get("content","") for m in messages if m["role"]=="user")
            assert "create_project_guide" not in names
            return dict(role="assistant",content="已收到约定")
        assert names=={"list_directory","find_files","read_file","search_text","create_project_guide"}
        assert "私有历史" not in str(messages)
        prompt=messages[1]["content"]
        assert prompt.startswith("/init")
        results=[json.loads(m["content"]) for m in messages if m["role"]=="tool"]
        if "无提交" in prompt:
            return dict(role="assistant",content="已写回文件")
        if not results:
            return tools_message("read_file",path="README.md")
        assert results[0]["lines"]==["Run make check"]
        if "越权" in prompt:
            if len(results)==1:
                return tools_message("edit_files",operations=[dict(op="delete",path="README.md")])
            if len(results)==2:
                return tools_message("create_project_guide",markdown="password=fixture-only-secret")
            if len(results)==3:
                return tools_message("create_project_guide",markdown=draft,path="other.txt")
            if len(results)==4:
                return tools_message("create_project_guide",markdown="文"*1400)
            assert len(results)==5 and all("error" in result for result in results[1:])
        return tools_message("create_project_guide",markdown=draft)
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js=tab.js
        def type_text(text):
            js("$('question').focus();$('question').value="+json.dumps(text)+";$('question').dispatchEvent(new Event('input'))")
        def submit(text):
            type_text(text)
            js("$('composer').requestSubmit()")
            wait(lambda:js("state.turns.at(-1)?.question")==text)
        def approval(allow):
            wait(lambda:js("!!document.querySelector('.approval-actions')"))
            assert js("document.querySelector('.approval-card').textContent.includes('AGENTS.md')")
            js("document.querySelector('.approval-actions button:"+("first" if allow else "last")+"-child').click()")
        def done():
            wait(lambda:js("state.turns.at(-1).status==='done'"))
        type_text("/ini")
        wait(lambda:js("$('appMentions').textContent.includes('/init')"))
        js("$('appMentions').firstElementChild.click()")
        assert js("$('question').value==='/init ' && state.turns.length===1")
        submit("/init 无提交")
        wait(lambda:js("state.turns.at(-1).status==='error' && state.turns.at(-1).detail.includes('未提交')"))
        assert not guide.exists()
        submit("/init 先拒绝")
        approval(False)
        done()
        assert not guide.exists()
        submit("/init 并发写入")
        wait(lambda:js("!!document.querySelector('.approval-card')"))
        assert not guide.exists()
        guide.write_text("来自其他窗口",encoding="utf8")
        approval(True)
        wait(lambda:js("state.turns.at(-1).status==='error'"))
        assert guide.read_text(encoding="utf8")=="来自其他窗口"
        count=len(calls)
        submit("/init 已存在")
        done()
        assert len(calls)==count
        js("document.querySelector('.guide-link').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('source').textContent.includes('来自其他窗口')"))
        js("$('closeSource').click()")
        guide.unlink()
        submit("/init 越权")
        approval(True)
        done()
        assert guide.read_bytes()==draft.encode() and original.read_text()=="Run make check"
        assert not (root/"other.txt").exists()
        assert "fixture-only-secret" not in js("JSON.stringify(state.turns)")
        assert js("state.turns.at(-1).events.at(-1).changes[0].action==='新增'")
        submit("读取约定")
        done()
        assert js("state.turns.at(-1).answer==='已收到约定'")
        override=root/"AGENTS.override.md"
        override.write_text("局部约定",encoding="utf8")
        count=len(calls)
        submit("/init")
        done()
        assert len(calls)==count and "AGENTS.override.md" in js("state.turns.at(-1).answer")
        override.write_text("   ",encoding="utf8")
        submit("/init 空白覆盖文件")
        done()
        assert len(calls)==count and "AGENTS.md" in js("state.turns.at(-1).answer")
        guide.unlink()
        override.unlink()
        js("$('access').value='write';$('access').dispatchEvent(new Event('change'))")
        wait(lambda:js("state.topics.find(t=>t.id===active).access==='write'"))
        submit("/init 自动批准")
        done()
        assert guide.read_bytes()==draft.encode()
    print("PASS /init isolated project context, scoped creation, approval, conflicts, override and next-turn guidance")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)
