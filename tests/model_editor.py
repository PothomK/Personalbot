import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
from threading import Barrier
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    defaults=dict(provider="自定义",base="http://127.0.0.1:1/test",model="first")
    def editor():
        return server.dispatch("model_profiles",dict(editor=True))
    def conflict(action,request):
        try:
            server.dispatch(action,request)
        except server.Notice as err:
            assert "配置已变化" in str(err)
            return
        raise AssertionError(action)
    initial=editor()["editor_revision"]
    gate=Barrier(6)
    def save(index):
        gate.wait(timeout=10)
        try:
            return server.dispatch("settings",dict(defaults,model=str(index),editor_revision=initial,key="fixture"))
        except server.Notice as err:
            assert "配置已变化" in str(err)
    with patch.object(server.provider,"put_key") as put,ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(save,range(6)))
        assert put.call_count==1 and sum(bool(r) for r in results)==1
        latest=editor()
        assert results[int(latest["config"]["model"])]["editor_revision"]==latest["editor_revision"]
        conflict("save_model_profile",dict(defaults,editor_revision=initial,key="fixture"))
        assert put.call_count==1 and not editor()["profiles"]
        put.side_effect=server.Notice("fixture")
        try:
            server.dispatch("settings",dict(defaults,editor_revision=latest["editor_revision"],key="fixture"))
        except server.Notice as err:
            assert str(err)=="fixture"
        else:
            raise AssertionError("failed credential write")
        assert editor()==latest
    server.dispatch("settings",defaults)
    revision=editor()["editor_revision"]
    with patch.object(server.provider,"put_key") as put,patch.object(server.provider,"probe") as probe:
        server.dispatch("settings",dict(defaults,key="fixture",editor_revision=revision))
        conflict("test",dict(editor_revision=revision))
        conflict("settings",dict(defaults,key="stale",editor_revision=revision))
        assert put.call_count==1 and not probe.called
    profile=dict(defaults,model="other")
    server.dispatch("save_model_profile",profile)
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=700,deviceScaleFactor=1,mobile=True)
        js("showSettings('config')")
        wait(lambda:js("!!$('profileList').querySelector('.load-profile')"))
        js("$('model').value='unsaved'")
        server.dispatch("settings",dict(defaults,model="changed"))
        js("refresh(active)")
        wait(lambda:js("state.settings.model==='changed'"))
        js("$('configForm').requestSubmit()")
        wait(lambda:js("$('testResult').textContent.includes('重新载入')"))
        assert js("$('model').value==='unsaved' && $('config').scrollWidth<=$('config').clientWidth")
        assert editor()["config"]["model"]=="changed"
        js("$('model').value='';$('reloadModel').click()")
        wait(lambda:js("$('model').value==='changed' && !$('testResult').textContent && !$('reloadModel').disabled"))
        js("$('profileList').querySelector('.load-profile').click();$('vision').checked=true")
        server.dispatch("save_model_profile",dict(profile,call_limit=64))
        js("$('saveProfile').click()")
        wait(lambda:js("$('testResult').textContent.includes('重新载入')"))
        assert editor()["profiles"][0]["config"]["call_limit"]==64
        js("$('reloadModel').click()")
        wait(lambda:js("$('model').value==='changed' && !$('reloadModel').disabled"))
        js("$('profileList').querySelector('.load-profile').click()")
        assert js("$('callLimit').value==='64'")
        js("$('callLimit').value='8';$('saveProfile').click()")
        wait(lambda:js("$('testResult').textContent.includes('已保存') && !$('saveProfile').disabled"))
        assert editor()["profiles"][0]["config"]["call_limit"]==8
        js("[...$('profileList').querySelectorAll('button')].find(b=>b.textContent==='移除').click()")
        wait(lambda:js("$('profilePanel').hidden"))
        js("$('model').value='new-default';$('configForm').requestSubmit()")
        wait(lambda:js("state.settings.model==='new-default' && !$('test').disabled"))
        js("""window.realApi=api;window.probes=0;
            api=async(name,args)=>{
                if(name==='test'){probes++; await new Promise(r=>window.resumeProbe=r);}
                return realApi(name,args);
            };
            $('test').click();$('test').click()""")
        wait(lambda:js("typeof window.resumeProbe==='function'"))
        server.dispatch("settings",defaults)
        js("resumeProbe()")
        wait(lambda:js("$('testResult').textContent.includes('配置已变化')"))
        assert js("probes===1 && !$('test').disabled") and editor()["config"]["model"]=="first"
    print("PASS concurrent model saves, stale defaults, profiles and probe, rollback, reload, removal and mobile controls")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)
