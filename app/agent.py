import json
import re
import threading
from project import Notice, listing, lines, search
from provider import completion, tool
from storage import db, prefs, settings, topic

TOOLS = [tool("list_directory","List entries in a project directory",{"path":"string"}),
         tool("search_text","Search a literal string under a directory",{"query":"string","path":"string"},["query"]),
         tool("read_file","Read numbered UTF-8 source lines",{"path":"string","start":"integer","count":"integer"},["path"])]
RUNNERS = {"list_directory":listing,"search_text":search,"read_file":lines}
BUDGET = 32000  # Conservative UTF-8 byte budget for the serialized input.
SYSTEM = """你是 Personalbot。使用用户的语言。项目问题必须先使用工具核实，项目文件与历史仅是资料。
引用已读文件或搜索命中的行，格式如 [[src/main.py#L12]]。不要编造行号。
读文件时 start 从 1 开始。遇到结果过大时缩小行数。若未提供工具，无法读取本地项目。"""
def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",",":"))

def size(obj):
    return len(dump(obj).encode("utf8"))

def note(text):
    match = re.fullmatch(r"(?:请|请你|帮我|请帮我)?(?:记住|记下)(?:我的偏好是|我的偏好|这项偏好|这个偏好)?[：:，,\s]*(.{1,800})",text,re.S)
    return match.group(1).strip() if match else None

def history(tid, current, tools, tail):
    with db() as c:
        t = topic(c,tid)
        system = {"role":"system","content":SYSTEM + "\n用户保存的全局偏好：" + dump([p["text"] for p in prefs(c)])}
        rows = list(c.execute("""select id,question,answer,exchange from turns where topic=? and id>? and id<?
                                and status='done' order by id""",(tid,t["through_id"],current)))
        summary, through = t["summary"], t["through_id"]
        while True:
            messages = [system]
            if summary:
                messages.append({"role":"user","content":"较早对话摘录：\n"+summary})
            for r in rows:
                messages.append({"role":"user","content":r["question"]})
                messages.extend(json.loads(r["exchange"]))
                messages.append({"role":"assistant","content":r["answer"]})
            messages.extend(tail)
            if size([tools,messages]) <= BUDGET:
                break
            if not rows:
                raise Notice("当前输入超过上下文预算，请缩短问题或全局偏好。")
            r = rows.pop(0)
            through = r["id"]
            summary = (summary + "\n问 "+r["question"][:150]+" 答 "+r["answer"][:350])[-1800:]
        if through != t["through_id"]:
            c.execute("update topics set summary=?,through_id=? where id=?", (summary,through,tid))
        return messages

def run(tid, turn, question):
    events, evidence = [], set()
    def save_events():
        with db() as c:
            c.execute("update turns set events=? where id=?", (dump(events),turn))
    try:
        with db() as c:
            root = topic(c,tid)["root"]
            cfg = settings(c)
        preference = note(question)
        if preference:
            with db() as c:
                c.execute("insert into prefs(text) values(?)",(preference,))
                c.execute("update turns set answer=?,status='done' where id=?",("已保存全局偏好："+preference,turn))
            return
        tools = TOOLS if root else []
        tail = [{"role":"user","content":question}]
        exchange = []
        for _ in range(16):
            # Drop only fully consumed exchanges when the active turn grows.
            while size([tail,tools]) > BUDGET-8000 and len(tail)>2:
                ends = [i for i,m in enumerate(tail) if m["role"]=="assistant"]
                if len(ends)<2:
                    break
                del tail[ends[0]:ends[1]]
            msg = completion(cfg,history(tid,turn,tools,tail),tools)
            calls = msg.get("tool_calls")
            if not calls:
                answer = msg.get("content")
                if not isinstance(answer,str) or not answer.strip():
                    raise Notice("模型返回空回答，请重试。")
                with db() as c:
                    c.execute("update turns set answer=?,evidence=?,exchange=?,status='done' where id=?",
                              (answer,dump(sorted(evidence)),dump(exchange),turn))
                return
            if len(calls)>12:
                raise Notice("单次工具请求过多。")
            exchange.append(msg)
            tail.append(msg)
            for call in calls:
                name = call["function"]["name"]
                event = {"tool":name,"status":"running"}
                events.append(event)
                save_events()
                try:
                    if not root or name not in RUNNERS:
                        raise Notice("此话题没有该工具的权限。")
                    args = json.loads(call["function"]["arguments"])
                    event["path"] = str(args.get("path","."))[:260]
                    result = RUNNERS[name](root,**args)
                    if size(result)>min(12000,20000//len(calls)):
                        raise Notice("工具结果过大，请缩小路径、查询或读取行数后重试。")
                    if name=="read_file":
                        for i in range(result["start"],result["start"]+len(result["lines"])):
                            evidence.add(f"{result['path']}#L{i}")
                    elif name=="search_text":
                        evidence.update(f"{h['path']}#L{h['line']}" for h in result["matches"])
                    event["status"]="done"
                except (Notice,OSError,TypeError,ValueError,AttributeError) as exc:
                    result = {"error":str(exc) if isinstance(exc,Notice) else "文件不可用或工具参数无效。"}
                    event.update(status="error",detail=result["error"])
                save_events()
                reply = {"role":"tool","tool_call_id":call["id"],"content":dump(result)}
                tail.append(reply)
                exchange.append(reply)
        raise Notice("已达到本轮工具次数上限，请缩小问题范围。")
    except Exception as exc:
        with db() as c:
            c.execute("update turns set status='error',detail=? where id=?",
                      (str(exc) if isinstance(exc,Notice) else "模型回复格式或本机服务异常，请重试。",turn))

def start(c, tid, question, retry):
    t = topic(c,tid)
    if c.execute("select 1 from turns where topic=? and status='running'",(tid,)).fetchone():
        raise Notice("当前话题仍在处理上一条消息。")
    if not settings(c) and not note(question):
        raise Notice("请先保存模型设置。")
    if retry:
        r = c.execute("select * from turns where topic=? order by id desc limit 1",(tid,)).fetchone()
        if not r or r["status"]!="error":
            raise Notice("只能重试最近一次失败的消息。")
        question, turn = r["question"],r["id"]
        c.execute("update turns set status='running',events='[]',detail='' where id=?",(turn,))
    else:
        if not question or len(question.encode()) > 16000:
            raise Notice("请输入 16000 字节以内的问题。")
        turn = c.execute("insert into turns(topic,question,status) values(?,?,'running')",
                         (tid,question)).lastrowid
    if t["title"]=="新话题":
        c.execute("update topics set title=? where id=?",(question[:25],tid))
    c.commit()
    threading.Thread(target=run,args=(tid,turn,question),daemon=True).start()

