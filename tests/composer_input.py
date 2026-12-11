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
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def enter(modifiers=0):
            tab.call("Input.dispatchKeyEvent",type="keyDown",key="Enter",code="Enter",
                     windowsVirtualKeyCode=13,modifiers=modifiers,text="\r")
            tab.call("Input.dispatchKeyEvent",type="keyUp",key="Enter",code="Enter",
                     windowsVirtualKeyCode=13,modifiers=modifiers)
        js("$('question').focus()")
        js("const q=$('question');q.value='  第一行\\n第二行';q.dispatchEvent(new Event('input'));q.setSelectionRange(2,5);$('plus').click();$('planDraftAction').click()")
        assert js("[$('question').value,$('question').selectionStart,$('question').selectionEnd]")==["/plan   第一行\n第二行",8,11]
        assert js("!$('readOnlyMode').hidden && $('access').parentElement.hidden && !state.turns.length")
        js("$('readOnlyMode').click()")
        assert js("[$('question').value,$('question').selectionStart,$('question').selectionEnd]")==["  第一行\n第二行",2,5]
        js("q.value='!echo sample';q.dispatchEvent(new Event('input'));$('plus').click()")
        assert js("$('planDraftAction').hidden && q.value==='!echo sample'")
        js("$('plus').click();q.value='';q.dispatchEvent(new Event('input'));$('plus').click();$('planDraftAction').click()")
        assert js("$('send').disabled && q.value==='/plan '")
        js("$('composer').requestSubmit();$('readOnlyMode').click()")
        assert js("!q.value && !state.turns.length && document.activeElement===q")
        tab.call("Input.insertText",text="第一行")
        enter(8)
        tab.call("Input.insertText",text="第二行")
        assert js("$('question').value")=="第一行\n第二行"
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="/",code="Slash",modifiers=2)
        assert js("$('workbenchHelp').open && $('helpKeys').textContent.includes('Shift + Enter') && $('helpCommands').textContent.includes('/implement')")
        js("$('workbenchHelp').querySelector('[data-close]').click()")
        wait(lambda:js("document.activeElement===$('question')"))
        assert js("$('question').value")=="第一行\n第二行"
        js("window.composes=0; $('composer').addEventListener('submit',()=>window.composes++)")
        js("for(const args of [{isComposing:true},{keyCode:229},{repeat:true}]) $('question').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,...args}))")
        assert js("window.composes===0 && !state.turns.length")
        js("$('openSettingsMenu').click();document.querySelector('[data-panel=appearance]').click()")
        js("$('sendShortcut').value='ctrl_enter';$('sendShortcut').dispatchEvent(new Event('change'))")
        wait(lambda:js("state.send_shortcut==='ctrl_enter' && !$('sendShortcut').disabled"))
        js("$('settingsBack').click();$('question').focus()")
        enter()
        assert js("$('question').value.endsWith('第二行\\n') && !window.composes")
        tab.call("Page.reload")
        wait(lambda:js("typeof state!=='undefined' && state?.send_shortcut==='ctrl_enter'"))
        js("window.fill=text=>{$('question').value=text;$('question').dispatchEvent(new Event('input'));$('question').focus()}")
        js("fill('/help')")
        enter(2)
        wait(lambda:js("$('workbenchHelp').open && !$('question').value && !state.turns.length"))
        assert js("$('helpKeys').textContent.includes('Ctrl + Enter') && !$('helpKeys').textContent.includes('Shift + Enter')")
        js("$('workbenchHelp').querySelector('[data-close]').click()")
        js("fill('/model ');$('send').click()")
        wait(lambda:js("$('modelPicker').open && !$('question').value && !state.turns.length"))
        js("$('modelPicker').querySelector('[data-close]').click();fill('/files src');$('send').click()")
        assert js("$('notice').textContent.includes('先选择工作区') && $('question').value==='/files src' && !state.turns.length")
        js("fill('/MODEL fixture');$('send').click()")
        wait(lambda:js("$('modelPicker').open && $('modelFilter').value==='fixture' && !$('question').value && !state.turns.length"))
        js("$('modelPicker').close();fill('/STATUS fixture');$('send').click()")
        assert js("$('notice').textContent.includes('单独输入') && $('question').value==='/STATUS fixture' && !state.turns.length")
        js("fill('中'.repeat(5332)+'😀')")
        assert js("!$('send').disabled && $('messageLength').textContent==='还可输入 0 字节'")
        tab.call("Input.insertText",text="a")
        assert js("$('send').disabled && $('messageLength').textContent.includes('超出 1 字节')")
        enter(2)
        assert js("!state.turns.length && $('question').value.length===5335 && $('question').getAttribute('aria-invalid')==='true'")
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        assert js("document.documentElement.scrollWidth<=innerWidth && $('messageLength').getBoundingClientRect().bottom<=$('send').getBoundingClientRect().top")
        js("fill('请记住：测试时保留原始输出')")
        enter(2)
        wait(lambda:js("state.turns.length===1 && state.turns[0].status==='done' && !$('question').value"))
        assert js("$('messageLength').hidden && $('chat').textContent.includes('已保存全局偏好')")
    print("PASS Enter/Shift+Enter/Ctrl+Enter, composition and held keys, reload, 16000 UTF-8 bytes and narrow layout")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)
