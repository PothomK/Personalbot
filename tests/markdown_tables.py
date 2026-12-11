import argparse
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    tid=server.dispatch("new",{})
    header="| 模块 | 数值 | 状态 | 百分比 | 备注 | 类型 | 定位 |"
    separator="| --- | ---: | :---: | ---: | --- | --- | --- |"
    rows=["| **项目** | -12.5 | 等待 | +23% | [手册](https://example.org) | `abc` | =1+2 |",
          "| @ref | +cmd | -text | 1% | &#9;=SUM(A1) | x&#10;y | &lt;script&gt; |"]
    rows.extend(f"| 第 {i} 项 | {i} | 通过 | 10% | 结果 | Alpha | 行尾{i:03d} |" for i in range(120))
    raw="\n".join([header,separator,*rows])
    with server.db() as c:
        c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                  (tid,"查看结果","## 任务明细\n\n"+raw+"\n\n文末"))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("!!document.querySelector('.md-table-tools')"))
        js("""Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>window.copied=value}});
              window.bar=document.querySelector('.md-table-tools');
              window.inlineTable=document.querySelector('.md-table');
              $('question').value='保留草稿';$('question').dispatchEvent(new Event('input'));
              bar.lastElementChild.click()""")
        lines=js("copied").splitlines()
        assert len(lines)==123 and all(len(row.split("\t"))==7 for row in lines)
        assert lines[1]=="项目\t-12.5\t等待\t+23%\t手册\tabc\t'=1+2",lines[1]
        assert lines[2]=="'@ref\t'+cmd\t'-text\t1%\t'=SUM(A1)\tx y\t<script>",lines[2]
        assert js("inlineTable.scrollWidth>inlineTable.clientWidth && $('chat').scrollWidth<=$('chat').clientWidth")
        js("bar.querySelector('button').click()")
        assert js("$('tableReader').open && $('tableCount').textContent==='122 行' && document.activeElement===$('tableFilter')")
        assert js("!$('tableViewport').querySelector('a,button,script') && $('tableReader').scrollWidth<=$('tableReader').clientWidth")
        js("$('tableViewport').scrollTop=300; $('tableViewport').scrollLeft=80")
        assert js("Math.abs($('tableViewport').querySelector('th').getBoundingClientRect().top-$('tableViewport').getBoundingClientRect().top)<2")
        js("""window.filterRows=value=>{$('tableFilter').value=value;$('tableFilter').dispatchEvent(new Event('input'))};
              filterRows('ALPHA 行尾119')""")
        assert js("$('tableCount').textContent==='1 / 122 行' && !$('tableViewport').scrollTop")
        js("$('tableActions').firstElementChild.click()")
        assert js("copied")=="\n".join([lines[0],lines[-1]])
        js("$('tableActions').lastElementChild.click()")
        assert js("copied")==raw
        js("filterRows('absent')")
        assert js("!$('tableEmpty').hidden && $('tableActions').firstElementChild.disabled")
        js("$('tableReader').querySelector('[data-close]').click()")
        wait(lambda:js("!$('tableViewport').childElementCount"))
        js("$('findTopic').click();$('searchMessages').click();$('topicQuery').value='行尾117';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("!!$('topicMatches').querySelector('[data-hit]')"))
        js("$('topicMatches').querySelector('[data-hit]').click()")
        wait(lambda:js("!!CSS.highlights.get('message-match')"))
        assert js("""(()=>{const r=[...CSS.highlights.get('message-match')][0].getBoundingClientRect();
                      const area=inlineTable.getBoundingClientRect(),box=$('chat').getBoundingClientRect();
                      return r.left>=area.left && r.right<=area.right && r.top>=box.top && r.bottom<=box.bottom})()""")
        assert js("$('question').value==='保留草稿'")
        js("bar.querySelector('button').click()")
        assert js("""(()=>{const cell=$('tableViewport').querySelector('.table-match');
                      const r=cell.getBoundingClientRect(),area=$('tableViewport').getBoundingClientRect();
                      return cell.textContent==='行尾117' && r.top>area.top && r.bottom<=area.bottom &&
                        r.left>=cell.parentElement.firstElementChild.getBoundingClientRect().right && r.right<=area.right})()""")
        js("$('tableReader').close()")
        js("$('closeMatches').click();bar.querySelector('button').click()")
        assert js("!$('tableFilter').value && !$('tableViewport').scrollLeft")
        server.dispatch("archive",dict(topic=tid,archived=True))
        js("refresh(active)")
        wait(lambda:js("!$('tableReader').open && !$('tableViewport').childElementCount"))
    print("PASS wide tables, sticky header, row filtering, Markdown, safe TSV, mobile search and scope reset")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)
