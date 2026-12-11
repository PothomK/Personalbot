import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

def exercise(source,tmp):
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as con:
        record=con.execute("select value from settings where name='model'").fetchone()
    if not record:
        raise SystemExit("No saved model connection")
    os.environ["LOCALAPPDATA"]=tmp
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
    import memory
    from storage import db,initialize
    initialize()
    with db() as c:
        c.execute("insert into settings values('model',?)",record)
        c.execute("insert into turns(topic,question,answer,status) values(1,?,?,'done')",
                  ("项目决定：正式版本代号为青瓷七号，后续发布沿用。","已确认。"))
    assert memory.compact(1,10)==1
    with db() as c:
        assert "青瓷七号" in c.execute("select body from memory_segments").fetchone()[0]
    print("PASS real summary",json.loads(record[0])["model"],flush=True)
    memory.dream(1)
    with db() as c:
        assert any("青瓷七号" in r[0] for r in c.execute("select body from memory_pages"))
    print("PASS real Dream retained synthetic decision")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(sys.argv[1]),tmp)
