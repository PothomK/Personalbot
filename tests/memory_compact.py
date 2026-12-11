import json
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))

def exercise(tmp):
    os.environ["LOCALAPPDATA"] = tmp
    import agent
    import memory
    from storage import db, initialize, state
    from project import Notice
    initialize()
    tid = state()["active"]
    with db() as c:
        c.execute("insert into settings values('model','{}')")
        c.execute("update settings set value=? where name='model'",(json.dumps({"model":"fixture"}),))
        c.execute("insert into turns(topic,question,answer,events,status) values(1,'!secret','NO-SUMMARY','[{}]','done')")
        for i in range(14):
            c.execute("insert into turns(topic,question,answer,status) values(1,?,?,'done')",
                      ("早期决定用蓝色" if i==0 else str(i),"讨论"*650))
    with patch.object(memory.provider,"completion",side_effect=Notice("offline")):
        assert agent.size(agent.history(tid,100,[],[]))<agent.BUDGET
    short=agent.build_history(tid,100,[],[],False,budget=32000)
    large=agent.build_history(tid,100,[],[],False,budget=64000)
    assert len(large)>len(short) and 32000<agent.size([[],large])<=64000
    assert agent.size([[],short])<=32000 and not any("NO-SUMMARY" in m["content"] for m in large)
    with db() as c:
        assert c.execute("select through_id from topics").fetchone()[0]==0
    calls=[]
    def model(cfg,messages,tools):
        payload=json.loads(messages[-1]["content"])
        assert "NO-SUMMARY" not in str(messages) and "!secret" not in str(messages)
        calls.append(payload)
        return {"content":"早期决定用蓝色" if "蓝色" in str(messages) else "继续讨论"}
    with patch.object(memory.provider,"completion",model):
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _:memory.compact(tid,100),range(3)))
        while memory.compact(tid,100):
            pass
        initialize()
        assert memory.compact(tid,100)==0
        assert "早期决定用蓝色" in str(agent.history(tid,100,[],[]))
    ids=[item[0] for batch in calls for item in batch]
    assert ids==list(range(2,16)) and len(state(tid)["turns"])==15
    with db() as c:
        c.execute("update topics set touched=1 where id=1")
        c.execute("insert into turns(topic,question,answer,status) values(1,'idle decision','OK','done')")
    from unittest.mock import Mock
    stop=Mock()
    stop.wait.side_effect=[False,True]
    stop.is_set.return_value=False
    with patch.object(memory.provider,"completion",model):
        memory.idle_scan(stop)
    assert calls[-1][0][1]=="idle decision"
    from storage import new_topic
    with db() as c:
        branch=new_topic(c)
        events=json.dumps([dict(tool="project_guidance",status="done",path="AGENTS.md")])
        c.execute("insert into turns(topic,question,answer,events,status) values(?,?,?,?,'done')",
                  (branch,"公开产物使用中文","由约定得知的内容",events))
        exchange=[{"role":"assistant","tool_calls":[{"id":"call","function":{"name":"read_file","arguments":"{}"}}]},
                  {"role":"tool","tool_call_id":"call","content":"多字节\n带引号\""}]
        c.execute("insert into turns(topic,question,answer,exchange,status) values(?,?,?,?,'done')",
                  (branch,"第二轮","实际答复",json.dumps(exchange)))
    tail=[{"role":"user","content":"继续"}]
    messages=agent.build_history(branch,9999,[],tail,False)
    budget=agent.size([[],messages])
    with patch.object(agent,"BUDGET",budget):
        assert agent.build_history(branch,9999,[],tail,False)==messages
    with patch.object(agent,"BUDGET",budget-1):
        trimmed=agent.build_history(branch,9999,[],tail,False)
        assert [m["role"] for m in trimmed]==["system","user","assistant","tool","assistant","user"]
        assert trimmed[1]["content"]=="第二轮" and agent.size([[],trimmed])<=agent.BUDGET
    with patch.object(memory.provider,"completion",return_value={"content":"项目约定不属于用户陈述"}):
        memory.compact(branch,9999)
    with db() as c:
        saved=json.loads(c.execute("select candidates from memory_segments where topic=?",(branch,)).fetchone()[0])
        assert "summary" not in saved and saved["statements"][0][1]=="公开产物使用中文"
    print("PASS model payload, retry, concurrent compaction, restart, early decision and originals")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(tmp)
        import gc
        gc.collect()
