import argparse
import base64
import json
import os
import tempfile
from pathlib import Path

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(temp, package, screenshots):
    os.environ["LOCALAPPDATA"] = str(temp / "profile")
    import server

    server.initialize()
    server.dispatch("settings", {"provider": "自定义", "model": "fixture", "base": "http://127.0.0.1:1/v1"})
    topic = server.dispatch("state", {})["active"]
    server.dispatch("rename_topic", {"topic": topic, "title": "项目测试怎么运行"})
    project = temp / "sample"
    project.mkdir()
    (project / "README.md").write_text("项目测试入口\n", encoding="utf-8")
    nested=project/"设计 稿"
    nested.mkdir()
    (nested/"记录.md").write_text("\n".join(f"本地预览第 {i} 行" for i in range(1,65)),encoding="utf-8")
    (nested/".env").write_text("example",encoding="utf-8")
    (project/"node_modules").mkdir()
    (project/"node_modules"/"记录.md").write_text("vendor",encoding="utf8")
    other = server.dispatch("new", {"root": str(project)})
    long_topic = server.dispatch("new", {})
    server.dispatch("rename_topic", {"topic": other, "title": "核对项目说明"})
    server.dispatch("select", {"topic": topic})
    code = "python -m unittest discover"
    answer = ("## 运行项目测试\n\n1. 安装开发依赖。\n2. 在项目目录运行测试。\n\n"
              f"```bash\n{code}\n```\n\n| 结果 | 下一步 |\n| --- | --- |\n"
              "| 全部通过 | 继续开发 |\n| 有失败 | 查看失败用例 |")
    reference = "[[README.md#L1]]"
    citations = f"说明见 {reference}。示例写法为 `{reference}`。另见 [[other.py#L1]]。"
    with server.db() as con:
        con.executemany("insert into turns(topic,question,answer,evidence,status) values (?,?,?,?,'done')", [
            (long_topic, "阅读长回复", "\n\n".join(f"第 {i} 段" for i in range(150)), "[]"),
            (topic, "请给我项目测试的步骤和命令。", answer, "[]"),
            (other, "说明在哪里？", citations, json.dumps(["README.md#L1"])),
        ])
        con.executemany("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
            [(long_topic,f"追问 {i}",f"补充说明 {i}") for i in range(2074)])

    with open_ui(temp, server, package) as (_, entry), browser(entry, temp / "chrome") as tab:
        js = tab.js

        def select_topic(tid):
            js(f"""document.querySelector('[data-topic="{tid}"] button').click()""")
            wait(lambda: js("active") == tid)

        def point_in(element_id):
            return js(f"""(() => {{const box = $({json.dumps(element_id)}).getBoundingClientRect();
                return {{x: box.left + box.width / 2, y: box.top + box.height / 2}};}})()""")

        def mouse_click(element_id):
            point = point_in(element_id)
            for event in ("mousePressed", "mouseReleased"):
                tab.call("Input.dispatchMouseEvent", type=event, button="left", clickCount=1, **point)

        def touch(element_id):
            tab.call("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point_in(element_id)])
            tab.call("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])

        def press_tab(backwards=False):
            for event in ("rawKeyDown", "keyUp"):
                tab.call("Input.dispatchKeyEvent", type=event, key="Tab", code="Tab",
                         windowsVirtualKeyCode=9, modifiers=8 if backwards else 0)

        def editor_appearance():
            return js("""['composer','question'].map(id => {
                const s = getComputedStyle($(id));
                return [s.border, s.backgroundColor, s.boxShadow, s.outlineStyle];
            })""")

        def check_composer_layout():
            expected=["question","plus","access"]
            if js("innerWidth>650"): expected.append("topicModel")
            assert js("""[...$('composer').querySelectorAll('textarea, button, input, select')]
                .filter(el => el.getClientRects().length).map(el => el.id)""") == [*expected,"send"]
            assert js("""(() => {
                const s = getComputedStyle($('composer'));
                return s.backgroundColor === getComputedStyle(document.querySelector('body > aside')).backgroundColor
                    && parseFloat(s.borderTopLeftRadius) > 0;
            })()""")
            assert js("$('send').getAttribute('aria-label')") == "发送"
            bounds = js("""Object.fromEntries(['composer','question','plus','send'].map(
                id => [id, $(id).getBoundingClientRect().toJSON()]))""")
            form, question, plus, send = [bounds[id] for id in ("composer", "question", "plus", "send")]
            assert form["height"] <= 100, bounds
            pane = js("document.querySelector('body > main').getBoundingClientRect().toJSON()")
            left_gap, right_gap = form["left"] - pane["left"], pane["right"] - form["right"]
            assert left_gap>=15 and abs(left_gap-right_gap)<=1,(pane,bounds)
            js("$('question').value = 'line\\n'.repeat(30)")
            assert js("$('question').clientHeight") > question["height"]
            assert js("$('question').scrollHeight > $('question').clientHeight")
            js("$('question').value = ''")
            assert js("$('composer').getBoundingClientRect().height") == form["height"]
            assert 0 <= form["left"] and form["right"] <= js("innerWidth") + 1, bounds
            column=js("""(() => {
                const chat=$('chat').getBoundingClientRect(), form=$('composer').getBoundingClientRect();
                const main=document.querySelector('main').getBoundingClientRect();
                return [Math.abs(chat.left-form.left),Math.abs(chat.right-form.right),
                        Math.abs((form.left-main.left)-(main.right-form.right)),form.width,
                        parseFloat(getComputedStyle(document.documentElement).fontSize)*56];
            })()""")
            assert max(column[:3])<=1 and column[3]<=column[4]+1,column
            assert 0 <= form["top"] and form["bottom"] <= js("innerHeight") + 1, bounds
            assert question["bottom"] <= min(plus["top"], send["top"]) + 1, bounds
            assert question["width"] > form["width"] / 2, bounds
            for rect in (question, plus, send):
                assert (form["left"] <= rect["left"] < rect["right"] <= form["right"]
                        and form["top"] <= rect["top"] < rect["bottom"] <= form["bottom"]), bounds
            assert plus["right"] < form["left"] + form["width"] / 2 < send["left"], bounds
            assert abs(send["height"] - send["width"]) <= 1, bounds

        def check_add_menu(activate):
            activate("plus")
            wait(lambda: js("$('plus').getAttribute('aria-expanded') === 'true'"))
            assert js("""[...$('addMenu').querySelectorAll('button:not([hidden])')].map(b => b.textContent.trim())""") == [
                "添加文件", "选择工作区", "只读规划", "对话模型", "会话状态", "快捷键与命令"
            ]
            assert js("""['addFile','chooseWorkspace','showChatStatus','showHelp'].every(id => {
                const button = $(id), r = button.getBoundingClientRect();
                const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                return r.width > 0 && r.height > 0 && r.left >= 0 && r.right <= innerWidth
                    && r.top >= 0 && r.bottom <= innerHeight && button.contains(hit);
            })""")
            activate("plus")
            wait(lambda: js("$('addMenu').hidden"))

        def capture(name, clip=None):
            if screenshots:
                screenshots.mkdir(parents=True, exist_ok=True)
                options = {"clip": clip} if clip else {}
                data = tab.call("Page.captureScreenshot", format="png", **options)["data"]
                (screenshots / name).write_bytes(base64.b64decode(data))

        assert js("document.querySelector('#chat h2').textContent") == "运行项目测试"
        assert js("$('startActions').hidden")
        js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
        start_width=js("$('topicNavigation').offsetWidth")
        point=point_in("sidebarWidth")
        tab.call("Input.dispatchMouseEvent",type="mousePressed",button="left",buttons=1,clickCount=1,**point)
        tab.call("Input.dispatchMouseEvent",type="mouseMoved",buttons=1,x=point["x"]+48,y=point["y"])
        tab.call("Input.dispatchMouseEvent",type="mouseReleased",button="left",x=point["x"]+48,y=point["y"])
        sized=js("$('topicNavigation').offsetWidth")
        assert abs(sized-start_width-48)<=2,(sized,start_width,point)
        js(f"document.querySelector('[data-topic=\"{topic}\"] .more').click()")
        js("[...$('topicMenu').children].find(b=>b.textContent==='固定到分组顶部').click()")
        wait(lambda: js("$('topics').firstElementChild?.querySelector('.pinned-topic') !== null"))
        tab.call("Page.reload")
        wait(lambda: js("!!document.querySelector('#topics .pinned-topic')"))
        assert js("$('topicNavigation').offsetWidth")==sized
        js("$('sidebarWidth').focus()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="Enter",code="Enter",windowsVirtualKeyCode=13)
        assert js("$('topicNavigation').offsetWidth")==start_width
        assert js("$('topics').firstElementChild.dataset.topic") == str(topic)
        js(f"document.querySelector('[data-topic=\"{topic}\"] .more').click()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent", type=kind, key="ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40)
        assert js("document.activeElement.textContent") == "重命名"
        js("[...$('topicMenu').children].find(b=>b.textContent==='归档').click()")
        wait(lambda: js("!$('archiveSection').hidden"))
        js("if (!$('archiveSection').open) $('archiveSection').querySelector('summary').click()")
        wait(lambda: js("!!document.querySelector('#archives .topic-row')"))
        js(f"document.querySelector('#archives [data-topic=\"{topic}\"] button').click()")
        wait(lambda: js("!$('restore').hidden"))
        mouse_click("restore")
        wait(lambda: js("!!document.querySelector('#topics .pinned-topic') && $('restore').hidden"))
        select_topic(long_topic)
        assert js("state.turns.length === 50 && state.has_earlier && !!$('olderMessages')")
        assert js("$('chat').scrollTop > 800 && $('latestMessage').hidden")
        js("$('chat').scrollTop = 320")
        wait(lambda: js("!$('latestMessage').hidden"))
        select_topic(other)
        select_topic(long_topic)
        assert abs(js("$('chat').scrollTop") - 320) <= 1
        mouse_click("latestMessage")
        wait(lambda: js("$('latestMessage').hidden && $('chat').scrollTop > 800"))
        select_topic(topic)
        mouse_click("findTopic")
        mouse_click("searchMessages")
        tab.call("Input.insertText", text="第 74 段")
        wait(lambda: js("$('topicMatches').querySelector('small')?.textContent.includes('第 74 段')"))
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13)
        wait(lambda: js("document.activeElement.matches('.markdown-answer')"))
        assert js("active") == long_topic
        assert js("state.turns.length===50 && historical.turns.length===50 && !$('historyPageBar').hidden")
        assert js("""(() => {
            const [range] = CSS.highlights.get('message-match');
            const rect = range.getBoundingClientRect(), chat = $('chat').getBoundingClientRect();
            return range.toString() === '第 74 段' && rect.top >= chat.top && rect.bottom <= chat.bottom;
        })()""")
        js("$('nextHistory').click()")
        wait(lambda:js("historical.turns[0].question==='追问 49'"))
        assert js("document.querySelectorAll('#chat .user').length===50 && !$('previousHistory').disabled")
        js("$('previousHistory').click()")
        wait(lambda:js("historical.turns[0].question==='阅读长回复' && $('previousHistory').disabled"))
        js("$('returnToLive').click()")
        assert js("!historical && $('historyPageBar').hidden && state.turns.at(-1).question==='追问 2073'")
        js("$('olderMessages').click()")
        wait(lambda:js("state.turns.length===100 && $('chat').querySelectorAll('.user').length===100"))
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="F",code="KeyF",modifiers=10)
        wait(lambda:js("$('topicFinder').open && $('searchScope').value==='topic' && $('searchMessages').checked"))
        tab.call("Input.insertText",text="补充说明")
        wait(lambda:js("$('topicMatches').querySelectorAll('mark').length===40"))
        js("$('topicMatches').querySelector('.more-matches').click()")
        wait(lambda:js("$('topicMatches').querySelectorAll('small').length===80"))
        assert js("new Set([...$('topicMatches').querySelectorAll('small')].map(el=>el.textContent)).size===80")
        js("$('topicQuery').value='项目测试的步骤'; $('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('topicMatches').textContent.includes('没有找到')"))
        js("$('searchScope').value='workspace'; $('searchScope').dispatchEvent(new Event('change'))")
        wait(lambda:js("$('topicMatches').querySelector('mark')?.textContent==='项目测试的步骤'"))
        js("$('topicFinder').close()")
        select_topic(topic)
        assert js("document.querySelectorAll('#chat ol li').length") == 2
        js("$('question').focus()")
        tab.call("Input.insertText", text="/comp")
        assert js("!$('appMentions').hidden && $('appMentions').children.length === 1")
        for kind in ("keyDown", "keyUp"):
            tab.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13)
        assert js("$('question').value === '/compact ' && $('appMentions').hidden && state.turns.length === 1")
        js("$('question').value = ''; $('question').dispatchEvent(new Event('input'))")
        assert js("document.querySelectorAll('#chat tbody tr').length") == 2
        for width, height, layout in [(1366, 820, "桌面"), (390, 844, "窄屏")]:
            mobile = width < 780
            tab.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                     deviceScaleFactor=1, mobile=mobile)
            wait(lambda: js("innerWidth") == width)
            check_composer_layout()
            if not mobile:
                assert js("$('send').disabled")
                js("""const pasted = new DataTransfer(); pasted.items.add(new File(['A'],'clipboard.txt'));
                    $('question').dispatchEvent(new ClipboardEvent('paste',{clipboardData:pasted,bubbles:true}));""")
                assert js("!$('send').disabled && $('pendingFiles').textContent.includes('clipboard.txt')")
                js("document.querySelector('#pendingFiles [aria-label=\"移除 clipboard.txt\"]').click()")
                assert js("$('send').disabled")
                js("""$('question').value='设置返回草稿';$('question').dispatchEvent(new Event('input'));
                    const dropped=new DataTransfer();dropped.items.add(new File(['test'],'draft.txt'));
                    $('composer').dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:dropped}));""")
                wait(lambda: js("$('pendingFiles').textContent.includes('draft.txt')"))
                mouse_click("openSettingsMenu")
                wait(lambda: js("!$('settingsPage').hidden && !$('config').hidden"))
                capture("设置-模型连接.png")
                for entry, ready in (
                    ("preferencesOpen", "$('prefs').childElementCount"),
                    ("openWebTools", "$('webProvider').value === 'bing'"),
                    ("extensionsOpen", "document.querySelector('#pluginCatalog article')"),
                    ("channelOpen", "$('channelAccounts').textContent.includes('微信')"),
                    ("localOpen", "$('sandboxChecks').textContent.includes('Windows 沙盒')"),
                ):
                    mouse_click(entry)
                    wait(lambda: js(f"Boolean({ready})"))
                    assert js(f"!$($('{entry}').dataset.panel).hidden")
                mouse_click("settingsBack")
                assert js("$('settingsPage').hidden && $('question').value==='设置返回草稿' && $('pendingFiles').textContent.includes('draft.txt')")
                js("document.querySelector('[aria-label=\"移除 draft.txt\"]').click();$('question').value='';$('question').dispatchEvent(new Event('input'))")
                mouse_click("openSettingsMenu")
                assert js("!$('localPanel').hidden")
                mouse_click("settingsBack")
                check_composer_layout()
            js("document.activeElement.blur()")
            neutral = editor_appearance()
            if mobile:
                tab.call("Emulation.setTouchEmulationEnabled", enabled=True)
                assert js("getComputedStyle($('question')).webkitTapHighlightColor") == "rgba(0, 0, 0, 0)"
                activate = touch
            else:
                activate = mouse_click
                js("$('plus').focus()")
                press_tab(backwards=True)
                assert js("document.activeElement === $('question') && getComputedStyle($('question')).outlineStyle !== 'none'")
                tab.call("Input.insertText", text="键盘顺序")
                press_tab()
                assert js("document.activeElement === $('plus')")
                press_tab()
                assert js("document.activeElement === $('access')")
                press_tab()
                if js("innerWidth>650"):
                    assert js("document.activeElement === $('topicModel')")
                    press_tab()
                assert js("document.activeElement === $('send')")
                js("$('question').value = ''; $('question').dispatchEvent(new Event('input', {bubbles:true}))")
            activate("question")
            wait(lambda: js("document.activeElement === $('question')"))
            assert editor_appearance() == neutral
            capture(f"第四版-{layout}会话.png")
            if screenshots and layout == "桌面":
                rect = js("""(() => {const r = $('composer').getBoundingClientRect();
                    return {x:r.x-4, y:r.y-4, width:r.width+8, height:r.height+8, scale:1}})()""")
                capture("第四版-输入框.png", rect)
            tab.call("Input.insertText", text="检查发送状态")
            assert js("""$('question').value === '检查发送状态' && !$('send').disabled
                && getComputedStyle($('send')).backgroundColor === 'rgb(171, 235, 197)'""")
            js("$('question').value = ''; $('question').dispatchEvent(new Event('input', {bubbles:true}))")
            check_add_menu(activate)
        tab.call("Emulation.setTouchEmulationEnabled", enabled=False)
        tab.call("Emulation.clearDeviceMetricsOverride")
        js("""Object.defineProperty(navigator, 'clipboard', {value: {
            writeText: async text => {window.copiedCode = text}
        }}); document.querySelector('#chat .markdown-answer button').click()""")
        assert js("window.copiedCode") == code
        js("document.querySelector('#chat .copy-answer').click()")
        assert js("window.copiedCode") == answer
        js("""const selectedHeading=document.querySelector('#chat .markdown-answer h2');
            const quoteRangeTest=new Range(); quoteRangeTest.selectNodeContents(selectedHeading);
            getSelection().removeAllRanges(); getSelection().addRange(quoteRangeTest);""")
        wait(lambda:js("!$('quoteSelection').hidden"))
        mouse_click("quoteSelection")
        assert js("$('question').value") == "> 运行项目测试\n\n"
        js("$('question').value=''; $('question').dispatchEvent(new Event('input'))")
        js("$('question').focus()")
        tab.call("Input.insertText", text="保留这一条未发问题")
        mouse_click("toggleSidebar")
        assert js("!$('topicNavigation').getClientRects().length")
        tab.call("Input.dispatchKeyEvent", type="keyDown", key="k", code="KeyK", modifiers=2)
        tab.call("Input.dispatchKeyEvent", type="keyUp", key="k", code="KeyK", modifiers=2)
        wait(lambda: js("$('topicFinder').open && document.activeElement === $('topicQuery')"))
        tab.call("Input.insertText", text="无此对话")
        assert js("!$('topicMatches').querySelector('button')")
        js("$('topicQuery').select()")
        tab.call("Input.insertText", text="sample 核对")
        assert js("$('topicMatches').querySelectorAll('button').length") == 1
        for key in ("ArrowDown", "Enter"):
            for kind in ("keyDown", "keyUp"):
                tab.call("Input.dispatchKeyEvent", type=kind, key=key, code=key,
                         windowsVirtualKeyCode=40 if key == "ArrowDown" else 13)
        wait(lambda: js("active") == other)
        assert js("!$('topicFinder').open && $('question').value === ''")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="P",code="KeyP",modifiers=10)
        wait(lambda:js("$('topicFinder').open && $('finderTitle').textContent==='工作台操作'"))
        assert js("$('searchFilters').hidden && $('topicMatches').textContent.includes('浏览项目文件')")
        tab.call("Input.insertText",text="会话状态")
        assert js("$('topicMatches').querySelectorAll('button').length===1")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="Enter",code="Enter",windowsVirtualKeyCode=13)
        wait(lambda:js("$('chatStatus').open && !$('topicFinder').open"))
        js("$('chatStatus').close()")
        mouse_click("toggleSidebar")
        assert js("$('topicNavigation').getClientRects().length")
        assert js("$('composer').contains($('access')) && !$('access').hidden")
        prior=js("state.turns.length")
        js("$('question').value='已有草稿';$('question').dispatchEvent(new Event('input'));$('plus').click();$('browseFiles').click()")
        wait(lambda:js("$('workspaceFiles').open && !!$('workspaceFileList').querySelector('.directory')"))
        js("$('workspaceFileList').querySelector('[aria-label=\"打开目录 设计 稿/\"]').click()")
        wait(lambda:js("$('currentFolder').textContent==='设计 稿/' && !!$('workspaceFileList').querySelector('.file')"))
        js("$('parentFolder').click();$('fileQuery').value='记录';$('fileQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('workspaceFileList').firstElementChild?.textContent==='设计 稿/记录.md'"))
        js("$('workspaceFileList').firstElementChild.click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('source').textContent.includes('本地预览第 27 行')"))
        js("[...$('sourceTools').children].find(b=>b.textContent==='下段').click()")
        wait(lambda:js("$('source').firstElementChild.textContent.includes('本地预览第 28 行')"))
        assert js("state.turns.length")==prior and js("$('question').value")=="已有草稿"
        js("$('closeSource').click();$('question').value='';$('question').dispatchEvent(new Event('input'))")
        js("$('plus').click(); $('mentionFile').click()")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').getAttribute('aria-label')==='工作区文件'"))
        js("[...$('appMentions').children].find(b=>b.textContent==='设计 稿/').click()")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').firstElementChild.textContent==='设计 稿/记录.md'"))
        assert js("[...$('appMentions').children].map(item=>item.textContent)")==["设计 稿/记录.md","引用目录 · 设计 稿/"]
        js("$('appMentions').firstElementChild.click()")
        assert js("$('question').value") == "「设计 稿/记录.md」 "
        js("""window.realLookupFetch=window.fetch;
          window.lookups=[];
          window.fetch=(url,opts)=>{
            if(url==='/api/file_suggestions'){
              const prefix=JSON.parse(opts.body).prefix;
              lookups.push(prefix);
              if(prefix==='delay') return new Promise((_,reject)=>window.failLookup=reject);
            }
            return realLookupFetch(url,opts);
          };
          window.filePrefix=value=>{ $('question').value='@/'+value; $('question').dispatchEvent(new Event('input')); };
          filePrefix('delay')""")
        wait(lambda:js("!!window.failLookup"))
        js("filePrefix('设');filePrefix('设计');filePrefix('设计 稿/')")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').firstElementChild.textContent==='设计 稿/记录.md'"))
        js("failLookup(Error('superseded lookup'))")
        assert js("!$('appMentions').hidden && lookups.join('|')==='delay|设计 稿/'")
        js("window.fetch=realLookupFetch")
        js("filePrefix('记录')")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').children.length===1 && $('appMentions').firstElementChild.textContent==='设计 稿/记录.md'"))
        js("$('appMentions').firstElementChild.click()")
        assert js("$('question').value")== "「设计 稿/记录.md」 "
        js("$('question').value=''; $('question').dispatchEvent(new Event('input'))")
        for width, height, layout in [(1366, 820, "桌面"), (390, 844, "窄屏")]:
            tab.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                     deviceScaleFactor=1, mobile=width < 780)
            assert abs(point_in("access")["y"] - point_in("plus")["y"]) <= 1,(width,point_in("access"),point_in("plus"))
            if width > 780:
                tab.call("Input.dispatchMouseEvent", type="mouseMoved", **point_in("plus"))
                assert js("getComputedStyle($('access')).borderTopColor === 'rgba(0, 0, 0, 0)'")
                assert not js("$('accessHint').getClientRects().length")
                tab.call("Input.dispatchMouseEvent", type="mouseMoved", **point_in("access"))
                wait(lambda: js("$('accessHint').getClientRects().length > 0"))
                assert js("getComputedStyle($('access')).borderTopColor !== 'rgba(0, 0, 0, 0)'")
                capture("第四版-更改权限提示.png")
            mouse_click("access")
            wait(lambda: js("$('access').matches(':open')"))
            assert not js("$('accessHint').getClientRects().length")
            assert js("""[...$('access').options].every(o => {
                const r = o.getBoundingClientRect();
                return r.width > 0 && r.left >= 0 && r.right <= innerWidth &&
                    r.top >= 0 && r.bottom <= innerHeight && getComputedStyle(o).display === 'grid';
            })""")
            capture(f"第四版-{layout}权限菜单.png")
            permission = "write" if width > 780 else "read"
            point = js(f"""(() => {{const r = $('access').querySelector('[value="{permission}"]').getBoundingClientRect();
                return {{x: r.x + r.width / 2, y: r.y + r.height / 2}};}})()""")
            for event in ("mousePressed", "mouseReleased"):
                tab.call("Input.dispatchMouseEvent", type=event, button="left", clickCount=1, **point)
            wait(lambda: js(f"state.topics.find(t => t.id === active).access === '{permission}' && !$('access').disabled"))
        tab.call("Emulation.clearDeviceMetricsOverride")
        assert js("$('question').value") == ""
        assert js("document.querySelectorAll('#chat .cite').length") == 1
        assert js("document.querySelector('#chat code').textContent") == reference
        js("document.querySelector('#chat .cite').click()")
        wait(lambda: js("!document.querySelector('aside').hidden && !!document.querySelector('#source .line')"))
        assert "项目测试入口" in js("document.querySelector('#source .line').textContent")
        assert js("document.activeElement === $('closeSource')")
        mouse_click("moreSource")
        wait(lambda:js("$('sourceMenu').matches(':popover-open') && document.activeElement.textContent==='复制代码片段'"))
        js("document.activeElement.click()")
        assert js("window.copiedCode") == "项目测试入口"
        tab.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        tab.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        assert js("!sourceDrawer.hidden && !$('sourceMenu').matches(':popover-open') && document.activeElement===$('moreSource')")
        tab.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        tab.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        assert js("document.querySelector('aside').hidden && document.activeElement.matches('.cite')")
        select_topic(topic)
        assert js("$('question').value") == "保留这一条未发问题"
        tab.call("Page.reload")
        wait(lambda: js("document.querySelector('#question')?.value") == "保留这一条未发问题")
        js("$('question').select()")
        tab.call("Input.insertText", text="请记住：回答先给结论")
        js("$('send').click()")
        wait(lambda: js("$('question').value === '' && state.turns.length === 2"))
        select_topic(other)
        select_topic(topic)
        assert js("$('question').value") == ""
        js("""window.previousAnswer = document.querySelector('#chat .markdown-answer');
              window.previousTopicButton = document.querySelector('.topic-row [aria-current]')""")
        with server.db() as con:
            running = con.execute("insert into turns(topic,question,status) values(?,?,'running')",
                                  (topic, "后台进行的请求")).lastrowid
        js("refresh(active)")
        delta = server.dispatch("state", {"topic":topic, "from_turn":running})
        assert delta["from_turn"] == running and [t["id"] for t in delta["turns"]] == [running]
        fallback = server.dispatch("state", {"topic":other, "from_turn":running})
        assert "from_turn" not in fallback and fallback["turns"][0]["topic"] == other
        js("""const nativeFetch = window.fetch;
              window.fetch = (...args) => {
                if (args[0] === '/api/state') {
                  window.fetch = nativeFetch;
                  return Promise.reject(new TypeError('test connection interrupted'));
                }
                return nativeFetch(...args);
              };""")
        wait(lambda: js("!$('syncStatus').hidden"))
        with server.db() as con:
            con.execute("update turns set status='done',answer=? where id=?", ("已完成", running))
        wait(lambda: js("state.turns.at(-1).status === 'done'"))
        assert js("$('syncStatus').hidden")
        assert js("previousAnswer.isConnected && previousTopicButton.isConnected && state.turns.length === 3")

        tab.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
        wait(lambda: js("innerWidth === 390 && $('openTopicNav').getBoundingClientRect().width > 0"))
        assert js("$('openTopicNav').getAttribute('aria-expanded')") == "false"
        assert js("$('topicNavigation').getClientRects().length") == 0
        assert js("document.documentElement.scrollWidth <= innerWidth")
        assert js("$('composer').getBoundingClientRect().bottom <= innerHeight + 1")
        js("document.activeElement.blur()")
        neutral = editor_appearance()
        js("$('openTopicNav').click()")
        wait(lambda: js("$('topicNavigation').getClientRects().length > 0"))
        mouse_click("openSettingsMenu")
        wait(lambda: js("!$('settingsPage').hidden"))
        mouse_click("settingsCategories")
        mouse_click("channelOpen")
        wait(lambda: js("!$('channelPanel').hidden && $('channelAccounts').textContent.includes('微信')"))
        mouse_click("settingsCategories")
        mouse_click("settings")
        assert js("!$('config').hidden && document.documentElement.scrollWidth <= innerWidth")
        capture("设置-窄屏模型连接.png")
        mouse_click("settingsCategories")
        mouse_click("settingsBack")
        js("$('openTopicNav').click()")
        select_topic(other)
        wait(lambda: js("$('openTopicNav').getAttribute('aria-expanded') === 'false'"))
        js("$('openTopicNav').click()")
        tab.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        tab.call("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        wait(lambda: js("document.activeElement === $('openTopicNav')"))
        assert js("$('topicNavigation').getClientRects().length") == 0
        mouse_click("openTopicNav")
        mouse_click("new")
        wait(lambda: js("document.activeElement === $('question') && active !== " + str(other)))
        assert editor_appearance() == neutral
        assert js("document.querySelector('#chat .empty').textContent") == "从一个问题开始"
        for width, height, layout in [(390, 844, "窄屏"), (1366, 820, "桌面")]:
            tab.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                     deviceScaleFactor=1, mobile=width < 780)
            wait(lambda: js("innerWidth") == width)
            centers = js("""(() => {
                const range = document.createRange();
                range.selectNodeContents(document.querySelector('#chat .empty'));
                const text = range.getBoundingClientRect();
                const composer = $('composer').getBoundingClientRect(), chat = $('chat').getBoundingClientRect();
                return {textX: text.left + text.width / 2, composerX: composer.left + composer.width / 2,
                        textY: text.top + text.height / 2, chatY: chat.top + chat.height / 2};
            })()""")
            assert abs(centers["textX"] - centers["composerX"]) <= 1, (layout, centers)
            assert abs(centers["textY"] - centers["chatY"]) <= 2, (layout, centers)
            assert js("""Math.abs($('composer').getBoundingClientRect().top+$('composer').offsetHeight/2-innerHeight/2)<90
                && $('startActions').getBoundingClientRect().top>$('composer').getBoundingClientRect().bottom""")
            capture(f"第四版-{layout}空对话.png")
        mouse_click("startWorkspace")
        wait(lambda:js("$('project').open"))
        js("$('recentWorkspaces').firstElementChild.click()")
        wait(lambda:js("$('startWorkspace').textContent==='浏览文件'"))
        mouse_click("startWorkspace")
        wait(lambda:js("$('workspaceFiles').open"))
        js("$('workspaceFiles').close();$('question').value='整理测试入口';$('question').dispatchEvent(new Event('input'))")
        mouse_click("startPlan")
        assert js("$('question').value==='/plan 整理测试入口' && document.activeElement===$('question') && !state.turns.length")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=540,deviceScaleFactor=1,mobile=True)
        js("""const manyFiles=new DataTransfer();
            for(let i=0;i<8;i++)manyFiles.items.add(new File(['x'], '很长的项目说明'.repeat(12)+i+'.txt'));
            $('composer').dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:manyFiles}));
            $('question').value='正文\\n'.repeat(26);$('question').dispatchEvent(new Event('input'))""")
        assert js("""$('pendingFiles').children.length===8 && $('pendingFiles').scrollHeight>$('pendingFiles').clientHeight
            && $('send').getBoundingClientRect().bottom<=innerHeight && document.documentElement.scrollWidth<=innerWidth""")
        print("PASS Markdown, code copy, trusted source preview, topic drafts, refresh, "
              "send, desktop/mobile composer layout and add menu, navigation, mouse/touch focus, keyboard order "
              "and centered empty conversation prompt.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder), args.package, args.screenshots)
