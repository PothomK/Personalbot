import argparse
import base64
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package,screenshot):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    repo=tmp/"project"
    repo.mkdir()
    (repo/"sample file.py").write_text("first\nactual source line",encoding="utf8")
    tid=server.dispatch("new",dict(root=str(repo)))
    samples=[("py",'def greet(name):\n    # 示例 Café\n    return "Hello, " + name'),
             ("html",'<strong title="literal &amp; text">sample</strong>'),
             ("powershell",'$value = "中文"\nif ($true) { Write-Output $value }'),
             ("TypeScript",'const valid: boolean = true;'),
             ("constructor",'plain "code"'),("js","let v=1;\n"*650+"    const finalLine = '"+"y"*85+"';"),("json","x"*25000)]
    answer="\n\n".join(f"```{lang}\n{text}\n```" for lang,text in samples)
    answer+="\n\n[**源文件**](sample%20file.py#L2) [未读取](sample%20file.py#L3)"
    with server.db() as c:
        c.execute("insert into turns(topic,question,answer,evidence,status) values(?,?,?,?,'done')",
                  (tid,"代码示例",answer,json.dumps(["sample file.py#L2"])))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"browser") as tab:
        js=tab.js
        wait(lambda:js("document.querySelectorAll('.md-code-block').length===7"))
        assert js("[...document.querySelectorAll('.cite')].map(b=>b.textContent)")==["源文件"]
        js("document.querySelector('.cite strong').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('source').textContent.includes('actual source line')"))
        js("$('closeSource').click()")
        js("window.examples=[...document.querySelectorAll('.md-code-block pre code')]")
        assert js("examples.map(b=>b.textContent)")==[text for _,text in samples]
        assert js("examples.map(b=>!!b.querySelector('span'))")==[True]*4+[False]*3
        assert js("examples.every(b=>!b.querySelector(':not(span)')) && getComputedStyle(examples[0].querySelector('span')).display==='inline'")
        assert js("examples[0].querySelector('.syntax-comment').textContent")== "# 示例 Café"
        js("Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>window.copiedCode=value}})")
        js("document.querySelectorAll('.md-code-block')[1].querySelector('button').click()")
        assert js("window.copiedCode")==samples[1][1]
        js("""window.large=examples[5].closest('.md-code-block');
            large.scrollIntoView();$('chat').scrollTop+=3000""")
        assert js("Math.abs(large.querySelector('.md-code-tools').getBoundingClientRect().top-$('chat').getBoundingClientRect().top)<2")
        js("large.querySelector('button[aria-pressed]').click();large.querySelector('.md-code-fold').click()")
        assert js("large.querySelector('pre').hidden && large.querySelector('.md-code-fold').getAttribute('aria-expanded')==='false'")
        js("large.querySelector('.md-code-actions button:last-child').click()")
        assert js("window.copiedCode")==samples[5][1]
        js("$('chat').scrollTop=80;saveReading()")
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('.md-code-fold')?.getAttribute('aria-expanded')==='false'"))
        assert js("!!document.querySelector('.md-code-block pre[hidden].wrap-code')")
        js("""$('question').value='再检查一下';$('question').dispatchEvent(new Event('input'));
            const sample=document.querySelector('.md-code-block pre code');
            sample.scrollIntoView({block:'center'});
            const r=new Range();
            r.selectNodeContents(sample);r.setStart(sample.querySelector('.syntax-keyword').firstChild,0);
            getSelection().removeAllRanges();getSelection().addRange(r)""")
        wait(lambda:js("!$('quoteSelection').hidden"))
        js("$('quoteSelection').click()")
        assert js("$('question').value")=="再检查一下\n\n> ```py\n> "+samples[0][1].replace("\n","\n> ")+"\n> ```\n\n"
        quote=js("""(()=>{const pre=document.createElement('pre'),block=document.createElement('div');
            block.className='md-code-block';block.append(pre);pre.dataset.language='py';
            pre.textContent="    echo('```')\\n        value = 2";
            const selected=new Range();selected.selectNodeContents(pre);return selectedQuote(selected)})()""")
        assert quote=="````py\n    echo('```')\n        value = 2\n````"
        js("$('question').value='';$('question').dispatchEvent(new Event('input'))")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="F",code="KeyF",modifiers=10)
        js("$('topicQuery').value='finalLine';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("!!$('topicMatches').querySelector('mark')"))
        js("$('topicMatches').querySelector('button').click()")
        wait(lambda:js("document.querySelector('.md-code-fold').getAttribute('aria-expanded')==='true'"))
        assert js("""(()=>{const [range]=CSS.highlights.get('message-match'),chat=$('chat').getBoundingClientRect();
            return range.toString()==='finalLine' && range.getBoundingClientRect().top>=chat.top &&
                range.getBoundingClientRect().bottom<=chat.bottom})()""")
        preview=js("(()=>{const p=document.createElement('div');PersonalbotMarkdown.render("+json.dumps(answer[:answer.index("\n\n")])+",null,p);return [p.querySelector('code').textContent,p.querySelectorAll('code span,button').length]})()")
        assert preview==[samples[0][1],0]
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="F",code="KeyF",modifiers=10)
        wait(lambda:js("$('topicFinder').open && $('searchScope').value==='topic'"))
        tab.call("Input.insertText",text="def greet(name)")
        wait(lambda:js("!!$('topicMatches').querySelector('mark')"))
        js("$('topicMatches').querySelector('button').click()")
        wait(lambda:js("CSS.highlights.get('message-match')?.values().next().value.toString()==='def greet(name)'"))
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="F",code="KeyF",modifiers=10)
        js("$('topicQuery').value='CAFÉ';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('topicMatches').querySelector('mark')?.textContent==='Café'"))
        js("$('topicMatches').querySelector('button').click()")
        wait(lambda:js("CSS.highlights.get('message-match')?.values().next().value.toString()==='Café'"))
        if screenshot:
            js("$('chat').scrollTop=0")
            screenshot.write_bytes(base64.b64decode(tab.call("Page.captureScreenshot",format="png")["data"]))
    print("PASS exact code text, inline colors, markup as text, offline rendering, unchanged copy and bounded streaming/large blocks")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    parser.add_argument("--screenshot",type=Path)
    options=parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),options.package,options.screenshot)
