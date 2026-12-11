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
    import agent
    import server
    server.initialize()
    root=tmp/"project"
    folder=root/"src"
    folder.mkdir(parents=True)
    rows=[f"{i:03d}"+'文"\\'*70 for i in range(48)]
    (root/"large.txt").write_text("\n".join(rows),encoding="utf8")
    matches=["ß"*275+" 📄 target "+str(i)+"测"*180 for i in range(56)]
    (folder/"大.txt").write_text("\n".join(matches),encoding="utf8")
    secret="sensitive-fixture-value"
    (root/"config.txt").write_text('{"api_key": "'+"z"*120+secret+'-only"}',encoding="utf8")
    (root/"local.txt").write_text('password="'+secret+'"',encoding="utf8")
    listing=root/"many"
    listing.mkdir()
    names=[f"{i:03d}"+"目录"*14+".txt" for i in range(207)]
    for name in reversed(names):
        (listing/name).touch()
    crowded=agent.fit_workspace_page(agent.listing(root,"many"),20000//12)
    assert crowded["truncated"] and crowded["entries"]==names[:len(crowded["entries"])]
    assert agent.size(agent.dump(crowded))-2<=20000//12
    tid=server.dispatch("new",dict(root=str(root)))
    seen=[]
    loaded=[]
    listed=[]
    calls=[]
    def model(cfg,messages,tools):
        if not tools:
            assert secret not in str(messages)
            return dict(role="assistant",content="逐页核对已完成。")
        calls.append(messages)
        if messages[-1]["role"]=="user":
            task=messages[-1]["content"]
            if "拒绝" in task:
                return tools_message("search_text",query="fixture-value-only")
            if "批准" in task:
                return tools_message("read_file",path="local.txt")
            if "复查" in task:
                assert secret not in str(messages)
                return dict(role="assistant",content="已复查")
            assert any(t["function"]["name"]=="search_text" and
                       "after" in t["function"]["parameters"]["properties"] for t in tools)
            return tools_message("list_directory",path="many")
        content=messages[-1]["content"]
        assert agent.size(content)-2<=12000
        result=json.loads(content)
        assert "error" not in result and "version" not in result
        if "entries" in result:
            listed.extend(result["entries"])
            if result["truncated"]:
                return tools_message("list_directory",path="many",after=result["after"])
            return tools_message("read_file",path="large.txt",count=200)
        if result.get("path")=="local.txt":
            assert secret in content
            return dict(role="assistant",content="已检查本机配置")
        if "lines" in result:
            assert result["start"]==1+len(loaded) and result["lines"]
            loaded.extend(result["lines"])
            if result["has_more"]:
                assert result["next_start"]==1+len(loaded)
                return tools_message("read_file",path="large.txt",start=result["next_start"],count=200)
            assert "next_start" not in result
            return tools_message("search_text",path="./src",query="target")
        for hit in result["matches"]:
            assert hit["path"]=="src/大.txt" and "target" in hit["text"]
            seen.append(hit["line"])
        if result["truncated"]:
            return tools_message("search_text",path="./src",query="target",after=result["after"])
        return dict(role="assistant",content="已核对 [[src/大.txt#L56]]")

    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def ask(text):
            js("$('question').value="+json.dumps(text)+";$('composer').requestSubmit()")
            wait(lambda:js("state.turns.at(-1)?.question")==text)
        def done():
            wait(lambda:js("state.turns.at(-1)?.status!=='running'"))
            assert js("state.turns.at(-1).status")=="done",js("state.turns.at(-1).detail")
        ask("逐页检查")
        done()
        assert loaded==rows and seen==list(range(1,57)) and listed==names
        events=js("state.turns[0].events")
        assert sum(ev.get("entry_count",0) for ev in events)==len(names)
        assert sum(ev.get("read_count",0) for ev in events)==len(rows)
        assert sum(len(ev.get("locations",[])) for ev in events)==len(matches)
        assert sum(bool(ev.get("truncated")) for ev in events)>=4
        with server.db() as c:
            refs=json.loads(c.execute("select evidence from turns where topic=?",(tid,)).fetchone()[0])
        assert set(refs)=={f"large.txt#L{i+1}" for i in range(48)}|{f"src/大.txt#L{i}" for i in seen}
        def follow(expected):
            js("document.querySelector('.cite').click()")
            wait(lambda:js("!sourceDrawer.hidden && !!$('source').querySelector('mark')"))
            assert js("$('source').querySelector('mark').textContent==='target' && $('source').scrollLeft>0")
            assert js("$('source').querySelector('mark').getBoundingClientRect().right<=$('source').getBoundingClientRect().right")
            assert expected in js("$('sourceComparison').textContent")
            js("$('closeSource').click()")
        follow("一致")
        (folder/"大.txt").write_text("new\n"+"\n".join(matches),encoding="utf8")
        follow("第 57 行")
        for task,button in (("拒绝搜索",1),("批准本次读取",0)):
            count=len(calls)
            ask(task)
            wait(lambda:js("!!document.querySelector('.approval-card .approval-actions')"))
            assert len(calls)==count+1 and secret not in js("JSON.stringify(state.turns)")
            assert ("config.txt" if button else "local.txt") in js("document.querySelector('.approval-card pre').textContent")
            js(f"document.querySelectorAll('.approval-card .approval-actions button')[{button}].click()")
            done()
            assert len(calls)==count+2-button
        ask("复查历史")
        done()
        with server.db() as c:
            for row in c.execute("select exchange,events,evidence from turns where topic=?",(tid,)):
                assert secret not in str(tuple(row))
        print("PASS complete lines, escaped byte budget, Unicode excerpts, cursors, evidence and single-use approvals",len(events))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)
