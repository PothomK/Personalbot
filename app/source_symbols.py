import io
from pathlib import Path
import re
import tokenize

from project import Notice,source_text


class OutlineLimit(Exception):
    pass


def python_symbols(text):
    if not re.search(r"\b(?:def|class)\s",text):
        return
    scopes=[]
    level=0
    pending=None
    beginning=True
    for index,token in enumerate(tokenize.generate_tokens(io.StringIO(text).readline)):
        if index>=200000:
            raise OutlineLimit
        if token.type==tokenize.INDENT:
            level+=1
        elif token.type==tokenize.DEDENT:
            level-=1
        if token.type in (tokenize.INDENT,tokenize.DEDENT,tokenize.COMMENT,tokenize.NL):
            continue
        if beginning:
            while scopes and scopes[-1][0]>=level:
                scopes.pop()
        beginning=token.type==tokenize.NEWLINE
        if token.type==tokenize.NAME and pending:
            keyword,line=pending
            parent=scopes[-1][1] if scopes else ""
            method=bool(scopes and scopes[-1][2]=="class")
            kind="类" if keyword=="class" else "方法" if method else "函数"
            yield token.string,kind,line,parent
            scopes.append((level,token.string,keyword))
        pending=(token.string,token.start[0]) if token.string in ("def","class") else None


_MARKER=re.compile(r"""//|/\*|['"`]""")
_NAME=r"(?:[^\W\d]|\$)[\w$]*"
_DECLARATION=re.compile(
    rf"(?:(?:export|default|declare|abstract|async)\s+)*"
    rf"(?:(function)(?:\s*\*\s*|\s+)|(class|interface|type|enum|namespace)\s+)({_NAME})(?![\w$])")
_BINDING=re.compile(rf"(?:export\s+)?(?:const|let|var)\s+({_NAME})(?:\s*:[^=]+)?\s*=\s*(.*)")
_NAMED_FUNCTION=re.compile(rf"[(:,=]\s*(?:async\s+)?function(?:\s*\*\s*|\s+)({_NAME})\s*\(")
_PARAMETERS=re.compile(rf"(?:async\s+)?(?:<[^>]+>\s*)?({_NAME}\s*=>|\()")
_METHOD=re.compile(
    rf"(?:(?:async|static|override|public|protected|private|readonly|get|set|abstract)\s+)*"
    rf"\*?\s*(#?{_NAME})\s*(?:\?\s*)?(?:<[^>]+>\s*)?\(")
_KINDS={"class":"类","interface":"接口","type":"类型","enum":"枚举","namespace":"命名空间"}
_MODULE=re.compile(r"""declare\s+(?:global\b|module\s+(['"])([^'"\r\n]+)\1)""")


def code_lines(text):
    quote=""
    for number,line in enumerate(io.StringIO(text),1):
        if number>50000:
            raise OutlineLimit
        parts=[]
        pos=0
        while pos<len(line):
            if not quote:
                marker=_MARKER.search(line,pos)
                if marker is None:
                    parts.append(line[pos:])
                    break
                parts.append(line[pos:marker.start()])
                if marker.group()=="//":
                    break
                parts.append(" ")
                quote=marker.group()
                pos=marker.end()
            if quote=="/*":
                end=line.find("*/",pos)
                if end<0:
                    break
                pos=end+2
                quote=""
                continue
            while pos<len(line):
                char=line[pos]
                pos+=1
                if char=="\\":
                    pos+=1
                elif char==quote or char=="\n" and quote!="`":
                    quote=""
                    break
        yield number,"".join(parts).strip(),line


def script_symbols(text):
    depth=0
    scopes=[]
    pending=None
    arrow=None
    for number,line,original in code_lines(text):
        if not line:
            continue
        head=line[:4096]
        if pending and head.startswith("{"):
            scopes.append((depth+1,pending))
        pending=None
        parent=scopes[-1][1] if scopes else ""
        declaration=_DECLARATION.match(head)
        binding=_BINDING.match(head)
        named=_NAMED_FUNCTION.search(head) if "function" in head else None
        module=_MODULE.match(original.lstrip()) if head.startswith("declare") else None
        if module:
            arrow=None
            yield module[2] or "global","模块",number,parent
        elif declaration:
            arrow=None
            function,keyword,name=declaration.groups()
            if keyword!="type" or not head[declaration.end():].lstrip().startswith((",","}")):
                yield name,"函数" if function else _KINDS[keyword],number,parent
            if keyword in ("class","interface","namespace"):
                if "{" in line:
                    scopes.append((depth+1,name))
                else:
                    pending=name
        elif named:
            arrow=None
            yield named[1],"函数",number,parent
        elif binding:
            name,expression=binding.groups()
            arrow=None
            if re.match(r"(?:async\s+)?function\b",expression):
                yield name,"函数",number,parent
            elif _PARAMETERS.match(expression):
                arrow=name,number,parent,0
        elif parent and scopes[-1][0]==depth:
            method=_METHOD.match(head)
            if method:
                yield method[1],"方法",number,parent
        if arrow:
            name,start,owner,balance=arrow
            before,separator,_=(expression if binding else head).partition("=>")
            balance+=before.count("(")-before.count(")")
            arrow=None
            if separator and balance==0:
                yield name,"函数",start,owner
            elif not separator and balance>0 and number-start<30:
                arrow=name,start,owner,balance
        depth=max(0,depth+line.count("{")-line.count("}"))
        while scopes and scopes[-1][0]>depth:
            scopes.pop()


def outline(root,path,version):
    suffix=Path(path).suffix.lower()
    if suffix in (".py",".pyw",".pyi"):
        extract=python_symbols
    elif suffix in (".js",".jsx",".cjs",".mjs",".ts",".tsx",".mts",".cts"):
        extract=script_symbols
    else:
        raise Notice("此文件类型不支持符号查找。")
    text,current=source_text(root,path,"符号查找")
    if current!=version:
        raise Notice("文件已变化，请重新打开后查找符号。")
    symbols=[]
    truncated=False
    try:
        for name,kind,line,parent in extract(text):
            if len(symbols)>=2000:
                truncated=True
                break
            symbols.append(dict(name=name[:180],kind=kind,line=line,parent=parent[:180]))
    except (tokenize.TokenError,SyntaxError,OutlineLimit):
        truncated=True
    return dict(symbols=symbols,truncated=truncated)
