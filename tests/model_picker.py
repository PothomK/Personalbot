import argparse
import json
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
    tid=server.dispatch("new",{})
    def config(index):
        return dict(provider="自定义",model=f"Runner-{index:02}",base=f"http://127.0.0.1:1/service/{index:02}/v1",
                    vision=index%2==0,stream=index%3==0,chat_budget=64000)
    server.dispatch("settings",config(0))
    for index in range(1,37):
        server.dispatch("save_model_profile",config(index))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def key(name,code):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name,windowsVirtualKeyCode=code)
        def open_picker():
            js("$('topicModel').click()")
            wait(lambda:js("$('modelPicker').open && document.activeElement===$('modelFilter')"))
        def query(text):
            js("$('modelFilter').value="+json.dumps(text)+";$('modelFilter').dispatchEvent(new Event('input'))")
        def visible():
            return js("[...$('modelChoices').querySelectorAll('button:not([hidden]) strong')].map(n=>n.textContent)")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=640,deviceScaleFactor=1,mobile=True)
        js("$('question').value='/model runner-1 图片 流式';$('composer').requestSubmit()")
        wait(lambda:js("$('modelPicker').open && !$('question').value && !$('modelFilter').hidden"))
        assert visible()==["Runner-12","Runner-18"]
        assert js("$('modelPicker').scrollWidth<=$('modelPicker').clientWidth && $('topicEffortLabel').hidden")
        key("ArrowDown",40)
        assert js("document.activeElement.firstElementChild.textContent==='Runner-12'")
        key("End",35)
        assert js("document.activeElement.firstElementChild.textContent==='Runner-18'")
        key("Escape",27)
        assert js("document.activeElement===$('modelFilter') && !$('modelFilter').value && !$('topicEffortLabel').hidden")
        assert len(visible())==37
        query("not-a-provider")
        key("Enter",13)
        assert not visible() and js("$('modelPicker').open && $('modelStatus').textContent.includes('没有匹配')")
        query("SERVICE/18")
        key("Enter",13)
        wait(lambda:js("!$('modelPicker').open && state.connection.config.model==='Runner-18'"))
        js("$('question').value='需要保留的草稿';$('question').dispatchEvent(new Event('input'))")
        open_picker()
        query("Runner-12")
        server.dispatch("save_model_profile",dict(config(12),vision=False))
        key("Enter",13)
        wait(lambda:js("$('modelStatus').textContent.includes('所选模型配置已变化')"))
        js("refresh(active)")
        assert js("state.connection.config.model==='Runner-18' && $('modelPicker').open")
        js("$('modelPicker').close()")
        open_picker()
        query("Runner-12 图片")
        assert not visible()
        query("跟随默认")
        server.dispatch("settings",dict(config(0),model="changed-default"))
        key("Enter",13)
        wait(lambda:js("$('modelStatus').textContent.includes('所选模型配置已变化')"))
        js("$('modelPicker').close()")
        open_picker()
        server.dispatch("save_model_profile",dict(config(18),chat_budget=128000))
        js("$('topicEffort').value='high';$('topicEffort').dispatchEvent(new Event('change'))")
        wait(lambda:js("$('modelStatus').textContent.includes('配置已变化')"))
        js("$('modelPicker').close();refresh(active)")
        assert js("state.connection.effort_choice===null && state.connection.config.chat_budget===128000")
        tab.call("Emulation.clearDeviceMetricsOverride")
        open_picker()
        query("Runner-12")
        js("""window.nativeApi=api;window.pickCount=0;
          api=async(name,args)=>{if(name==='select_model'){window.pickCount++;await new Promise(r=>window.finishPick=r)}
            return window.nativeApi(name,args)}""")
        key("Enter",13)
        key("Enter",13)
        assert js("window.pickCount===1 && $('topicEffort').disabled")
        js("$('modelPicker').close();window.finishPick()")
        wait(lambda:js("state.connection.config.model==='Runner-12'"))
        assert js("!$('modelPicker').open && $('question').value==='需要保留的草稿' && !state.turns.length")
        assert js("active")==tid
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=640,deviceScaleFactor=1,mobile=True)
        js("api=nativeApi;showSettings('config')")
        wait(lambda:js("!$('profileFilter').hidden && $('profileList').childElementCount===36"))
        js("""window.profileQuery=text=>{$('profileFilter').focus();$('profileFilter').value=text;
              $('profileFilter').dispatchEvent(new Event('input'))};
              window.profileHits=()=>[...document.querySelectorAll('.model-entry:not([hidden])')];
              profileQuery('Runner-1 图片 流式')""")
        assert js("profileHits().map(row=>row.querySelector('strong').textContent)")==["Runner-18"]
        key("ArrowDown",40)
        assert js("document.activeElement.classList.contains('load-profile')")
        js("document.activeElement.click()")
        assert js("$('model').value==='Runner-18' && $('chatBudget').value==='128000' && document.activeElement===$('model')")
        js("profileQuery('unknown route')")
        assert js("!profileHits().length && $('profileStatus').textContent.includes('没有匹配')")
        key("Escape",27)
        assert js("!$('config').hidden && profileHits().length===36 && !$('profileFilter').value")
        js("profileQuery('service/17')")
        server.dispatch("save_model_profile",dict(config(17),vision=True))
        for label in ("测试连接","移除"):
            js(f"window.row=profileHits()[0];row.querySelector('output').textContent='';[...row.querySelectorAll('button')].find(el=>el.textContent==='{label}').click()")
            wait(lambda:js("row.querySelector('output').textContent.includes('配置已变化')"))
        assert len(server.dispatch("model_profiles",{}))==36
        assert js("$('settingsPage').querySelector('.settings-content').scrollWidth<=innerWidth")
        js("$('leaveSettings').click()")
        assert js("$('settingsPage').hidden && $('question').value==='需要保留的草稿'")
    print("PASS 37 model choices, filter shortcut, mobile, keyboard, stale target/default, effort conflict and duplicate selection")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)
