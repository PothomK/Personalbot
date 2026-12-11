import argparse
import os
import tempfile
from pathlib import Path

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp, package):
    os.environ["LOCALAPPDATA"] = str(tmp / "profile")
    import server

    server.initialize()
    server.dispatch("settings", dict(provider="自定义", model="fixture", base="http://127.0.0.1:1/v1"))
    other = server.dispatch("state", {})["active"]
    project = tmp.resolve() / ("项目 工作区" * 9)
    project.mkdir()
    topic = server.dispatch("new", dict(root=str(project)))
    server.dispatch("rename_topic", dict(topic=topic, title="窄屏下的长对话标题" * 6))
    with server.db() as db:
        for question in ("第一轮", "第二轮"):
            turn = db.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                              (topic, question, "完成")).lastrowid
        db.execute("""insert into attachments(turn,name,draft,kind,mime,data,body)
                      values(?,'记录.md',0,'text','text/plain',?,'text')""", (turn, b"text"))

    with open_ui(tmp, server, package) as (_, entry), browser(entry, tmp / "chrome") as tab:
        js = tab.js
        tab.call("Emulation.setFocusEmulationEnabled", enabled=True)

        def click(name):
            point = js(f"""(()=>{{const r=$('{name}').getBoundingClientRect();
                return {{x:r.x+r.width/2,y:r.y+r.height/2}}}})()""")
            for kind in ("mousePressed", "mouseReleased"):
                tab.call("Input.dispatchMouseEvent", type=kind, button="left", clickCount=1, **point)

        def key(name, code):
            for kind in ("rawKeyDown", "keyUp"):
                tab.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code)

        def menu(name):
            click(name)
            wait(lambda: js("document.activeElement.matches('.header-menu:popover-open > button')"))
            assert js("""(()=>{const box=document.querySelector('.header-menu:popover-open');
                const r=box.getBoundingClientRect();
                return r.x>=0 && r.y>=0 && r.right<=innerWidth && r.bottom<=innerHeight
                    && box.scrollWidth<=box.clientWidth})()""")

        js("""$('question').value='草稿';$('question').dispatchEvent(new Event('input'));
              Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>window.copied=text}})""")
        for width in (1440, 1100, 955, 781, 780, 690, 560, 391, 320):
            tab.call("Emulation.setDeviceMetricsOverride", width=width, height=710, deviceScaleFactor=1, mobile=width<600)
            assert js("""(()=>{const header=$('title').closest('header');
                return header.offsetHeight<=60 && header.scrollWidth<=header.clientWidth
                    && document.documentElement.scrollWidth<=innerWidth && $('title').offsetWidth>40
                    && !!$('moreChatActions').offsetWidth!==!!$('showChangeHistory').offsetWidth
                    && !$('root').offsetWidth && !!$('workspaceCrumb').offsetWidth})()"""), width
            menu("workspaceCrumb")
            assert js("$('root').textContent") == str(project)
            click("workspaceCrumb")
            assert js("!$('workspaceAccess').matches(':popover-open')")
        js("""state.topics.find(t=>t.id!==active).activity='approval';updateApprovalTopics()""")
        assert js("""$('showApprovals').offsetWidth>0 && $('title').offsetWidth>32
                  && $('showApprovals').getBoundingClientRect().right<=innerWidth""")
        js("""state.topics.find(t=>t.id!==active).activity=null;updateApprovalTopics()""")
        menu("workspaceCrumb")
        js("document.activeElement.click()")
        assert js("window.copied") == str(project)
        key("ArrowDown", 40)
        assert js("document.activeElement.textContent") == "浏览项目文件"
        for width in (1280, 320):
            tab.call("Emulation.setDeviceMetricsOverride", width=width, height=710, deviceScaleFactor=1, mobile=width<600)
            js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
            assert js("""document.activeElement.textContent==='浏览项目文件'
                      && $('workspaceAccess').getBoundingClientRect().right<=innerWidth""")
        js("document.activeElement.click()")
        wait(lambda: js("$('workspaceFiles').open"))
        js("$('workspaceFiles').close()")
        menu("workspaceCrumb")
        js("$('workspaceAccess').querySelectorAll('button')[2].click()")
        wait(lambda: js("$('changeHistory').open && $('changeScope').value==='workspace'"))
        js("$('changeHistory').close()")
        menu("moreChatActions")
        assert js("Array.from($('chatTools').children,x=>x.textContent)") == ["提问记录", "对话文件", "对话改动"]
        key("Escape", 27)
        assert js("document.activeElement===$('moreChatActions')")
        for index, dialog in enumerate(("questionIndex", "topicFiles", "changeHistory")):
            menu("moreChatActions")
            js(f"$('chatTools').children[{index}].click()")
            wait(lambda: js(f"$('{dialog}').open"))
            if dialog == "changeHistory":
                assert js("$('changeScope').value==='topic'")
            js(f"$('{dialog}').close()")
        menu("workspaceCrumb")
        js(f"select({other})")
        wait(lambda: js(f"active==={other} && !$('workspaceAccess').matches(':popover-open')"))
        assert js("$('workspaceCrumb').hidden && !$('moreChatActions').offsetWidth")
        js(f"select({topic})")
        wait(lambda: js(f"active==={topic}"))
        menu("workspaceCrumb")
        key("End", 35)
        js("document.activeElement.click()")
        wait(lambda: js(f"active!=={topic} && active!=={other}"))
        assert js("$('root').textContent") == str(project)
        assert js("!$('question').value")
        js(f"select({topic})")
        wait(lambda: js(f"active==={topic} && $('question').value==='草稿'"))
    print("PASS compact header, workspace actions, copy, menu toggles, scope, keyboard, drafts and 9 viewport widths")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--package", type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder), cli.parse_args().package)
