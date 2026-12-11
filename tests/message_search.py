import argparse
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def exercise(tmp,measure):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    tid=server.dispatch("state",{})["active"]
    other=server.dispatch("new",{})
    answer="本地模型处理测试上下文，保留项目原始文件。"*64
    total=12000 if measure else 800
    with server.db() as c:
        first=c.execute("insert into turns(topic,question,answer,status) values(?,'跨页样本','[定位字样] 索引 CAFÉ','done')",(tid,)).lastrowid
        c.executemany("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                      ((tid if i%2 else other,f"普通提问 {i}",answer) for i in range(total)))
    def search(query,**extra):
        return server.dispatch("search_messages",dict(topic=tid,query=query,**extra))
    if measure:
        for query in ("[定位字样]","missing ASCII"):
            times=[]
            for _ in range(4):
                start=time.perf_counter()
                search(query)
                times.append((time.perf_counter()-start)*1000)
            print(f"{total} turns, {query!r}, median {statistics.median(times):.1f} ms")
    assert search("[定位字样]")["matches"][0]["id"]==first
    assert not search("本.*模型")["matches"]
    hit=search("café")["matches"][0]
    assert hit["id"]==first and hit["matched"]=="CAFÉ"
    page=search("普通提问",scope="topic")
    assert page["more"] and len(page["matches"])==40 and all(x["topic"]==tid for x in page["matches"])
    earlier=search("普通提问",scope="topic",before=page["matches"][-1]["id"])
    assert len(earlier["matches"])==40 and earlier["matches"][0]["id"]<page["matches"][-1]["id"]
    with server.db() as c:
        c.execute("begin immediate")
        note=c.execute("insert into turn_inputs(topic,turn,wait,text,status) values(?,?,'sample','说明 İNDEX Δοκιμή','included')",
                       (tid,first)).lastrowid
        assert not search("index")["matches"]
        c.commit()
    hits=search("index")["matches"]
    assert len(hits)==1 and hits[0]["matched"]=="İNDEX" and hits[0]["input_id"]==note
    assert search("δοκιμή")["matches"][0]["input_id"]==note
    assert not search("index",case_sensitive=True)["matches"]
    assert search("İNDEX",case_sensitive=True,whole_word=True)["matches"][0]["match_offset"]==3
    assert not search("δοκι",whole_word=True)["matches"]
    assert not search("上下文",whole_word=True)["matches"]
    assert search("文件",case_sensitive=True)["matches"]
    for bad in (dict(case_sensitive="false"),dict(whole_word=0),dict(field="events"),dict(field=None)):
        try:
            search("文件",**bad)
        except server.Notice:
            continue
        raise AssertionError("invalid search options")
    with server.db() as c:
        c.execute("update topics set root=? where id=?",(str(tmp/"other"),other))
        c.execute("update turns set answer='new İNDEX sample' where id=?",(first,))
    assert search("index")["matches"][0]["field"]=="answer"
    assert search("index",field="input")["matches"][0]["input_id"]==note
    assert not search("index",field="question")["matches"]
    page=search("普通提问",scope="workspace")
    assert all(x["topic"]==tid for x in page["matches"])
    print("PASS Unicode literals, note precedence, pagination, committed changes and workspace scope")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--measure",action="store_true")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),parser.parse_args().measure)
