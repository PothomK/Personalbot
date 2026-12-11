import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from browser_flow import wait
from operations_flow import tools_message


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    root=tmp/"project"
    root.mkdir()
    (root/"notes.txt").write_text("sample")
    for delayed in ("model","read"):
        tid=server.dispatch("new",dict(root=str(root)))
        def snapshot():
            return server.dispatch("state",dict(topic=tid))
        blocked=threading.Event()
        retrying=threading.Event()
        release_old=threading.Event()
        release_new=threading.Event()
        old_finished=threading.Event()
        calls=[]
        original_run=agent.run_and_continue
        original_read=agent.RUNNERS["read_file"]
        def run(*args):
            first=not blocked.is_set()
            try:
                original_run(*args)
            finally:
                if first:
                    old_finished.set()
        def hold():
            blocked.set()
            assert release_old.wait(12)
        def read(*args,**kwargs):
            hold()
            return original_read(*args,**kwargs)
        def completion(cfg,messages,tools):
            calls.append(messages[-1]["content"])
            if len(calls)==1:
                if delayed=="read":
                    return tools_message("read_file",path="notes.txt")
                hold()
                return dict(role="assistant",content="旧请求返回")
            if len(calls)==2:
                retrying.set()
                assert release_new.wait(12)
                return dict(role="assistant",content="重试成功")
            return dict(role="assistant",content="处理队列")
        with patch.object(agent,"completion",completion),patch.dict(agent.RUNNERS,read_file=read),patch.object(agent,"run_and_continue",run):
            try:
                server.dispatch("chat",dict(topic=tid,text="第一次请求"))
                assert blocked.wait(5)
                turn=snapshot()["turns"][0]["id"]
                server.initialize()
                assert snapshot()["turns"][0]["status"]=="error"
                server.dispatch("chat",dict(topic=tid,retry=True,turn=turn))
                assert retrying.wait(5)
                token=snapshot()["turns"][0]["model_wait"]
                server.dispatch("queue_followup",dict(topic=tid,text="重试后的消息",turn=turn,epoch=0))
                release_old.set()
                assert old_finished.wait(5)
                state=snapshot()
                assert state["followup"] and not state["followup"]["held"],(delayed,state["followup"])
                assert not state["turns"][0]["events"] and state["turns"][0]["model_wait"]==token
                assert len(calls)==2
            finally:
                release_old.set()
                release_new.set()
            wait(lambda:[t["answer"] for t in snapshot()["turns"]]==["重试成功","处理队列"])
            assert calls==["第一次请求","第一次请求","重试后的消息"]
    print("PASS late model and tool results cannot overwrite a new attempt or hold its queue")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))
