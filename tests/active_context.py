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


def paired(messages):
    expected=[]
    for message in messages:
        if message["role"]=="tool":
            assert message["tool_call_id"]==expected.pop(0)
        else:
            assert not expected
            expected=[call["id"] for call in message.get("tool_calls",[])]
    assert not expected


def verify_boundaries(agent):
    def group(tag):
        request=tools_message("read_file",path="file.py")
        request["tool_calls"][0]["id"]=tag
        return [request,dict(role="tool",tool_call_id=tag,content=tag*900)]
    tail=[dict(role="user",content="原要求"),*group("a"),dict(role="user",content="追加要求"),*group("b"),*group("c")]
    events=[dict(tool="edit_files",status="done",effect=True,
                 changes=[dict(path="src/ok.py",action="修改",diff="OMIT_DIFF")]),
            dict(tool="request_user_input",status="done",question="选择",response="保留回答"),
            dict(tool="run_terminal",status="error",effect=True,command="OMIT_COMMAND",output="OMIT_OUTPUT")]
    usage={}
    total=agent.size(tail)-1
    assert agent.fit_active_turn(tail,events,total,usage) is tail and not usage
    for limit in (total-1,2000):
        small=agent.fit_active_turn(tail,events,limit,usage)
        paired(small)
        assert agent.size(small)-1<=limit
        assert small[-1]==tail[-1] and len(tail)==8
        assert usage["omitted_batches"]==(1 if limit==total-1 else 2)
        assert [item["content"] for item in small if item["role"]=="user"][1:]==["原要求","追加要求"]
        assert all(token in small[0]["content"] for token in ("src/ok.py","保留回答","unconfirmed"))
        assert "OMIT_" not in small[0]["content"]
    try:
        agent.fit_active_turn(tail,events,80,usage)
    except agent.Notice:
        pass
    else:
        raise AssertionError("lost a required user decision")


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    verify_boundaries(agent)
    root=tmp/"large"
    nested=root/"src"/"api"
    nested.mkdir(parents=True)
    for folder in (root,root/"src",nested):
        (folder/"AGENTS.md").write_text(folder.name+"-guide\n"+"G"*3780,encoding="utf8")
    for letter in "abc":
        (nested/(letter+".txt")).write_text(letter*8800,encoding="utf8")
    tid=server.dispatch("new",dict(root=str(root)))
    requests=[]
    def model(cfg,messages,tools):
        requests.append((messages,tools))
        call=len(requests)
        if call==1:
            return tools_message("request_user_input",question="优先验证哪个环节？",options=["先核对权限","先查看布局"])
        if call==2:
            return tools_message("update_plan",steps=[dict(text="核实三个文件的权限",status="in_progress")])
        if call<=5:
            return tools_message("read_file",path="src/api/"+"abc"[call-3]+".txt",start=1,count=1)
        return dict(role="assistant",content="方案已完成。")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        js("$('question').value='/plan 检查「src/api/a.txt」';$('composer').requestSubmit()")
        wait(lambda:js("!!document.querySelector('.plan-choices button')"))
        js("document.querySelector('.plan-choices button').click();document.querySelector('.plan-question > button').click()")
        wait(lambda:js("state.turns[0].status!=='running'"))
        assert js("state.turns[0].status==='done'"),js("state.turns[0].detail")
        assert len(requests)==6
        for messages,tools in requests:
            paired(messages)
            assert agent.size([tools,messages])<=32000
            assert all(folder+"-guide" in str(messages) for folder in ["large","src","api"])
            assert not any(tool["function"]["name"]=="edit_files" for tool in tools)
        last,tools=requests[-1]
        assert "c"*8800 in last[-1]["content"] and "a"*8800 not in str(last)
        summary=next(message["content"] for message in last if "工具明细已省略" in message["content"])
        assert "先核对权限" in summary and "核实三个文件的权限" in summary and "先查看布局" not in summary
        info=server.dispatch("chat_status",dict(topic=tid))
        usage=info["usage"]
        assert usage["last_bytes"]==agent.size([tools,last]) and usage["omitted_batches"]>=3
        with server.db() as c:
            saved=json.loads(c.execute("select exchange from turns where topic=?",(tid,)).fetchone()[0])
        paired(saved)
        assert len(saved)==10 and all(ch*8800 in str(saved) for ch in "abc")
        js("$('contextUsage').click()")
        wait(lambda:js("$('chatStatusBody').textContent.includes('批工具明细')"))
        print("PASS live budget, plan, decisions, intact log, status and paired calls",usage["last_bytes"],usage["omitted_batches"])


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)
