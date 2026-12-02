"""Exercise the catalog and editable MCP forms through the shipped WebUI in Chrome."""
import argparse
import base64
import json
import os
import tempfile
from pathlib import Path

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp, captures):
    os.environ["LOCALAPPDATA"] = str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings", {"provider":"自定义","model":"fixture","base":"http://127.0.0.1:1/v1"})
    project = tmp/"project"
    project.mkdir()
    topic_id = server.dispatch("new", {"root":str(project)})
    with open_ui(tmp, server, None) as (_, entry), browser(entry, tmp/"chrome") as tab:
        js = tab.js
        tab.call("Page.enable")
        js("""window.panel=()=>[...document.querySelectorAll('[role=dialog]')].at(-1);
          window.byText=(label,selector='button')=>[...(panel()?.querySelectorAll(selector)||[])]
            .find(el=>el.textContent.trim()===label && el.getClientRects().length);
          window.violations=[];
          document.addEventListener('securitypolicyviolation',e=>violations.push([e.violatedDirective,e.blockedURI]));
          window.appErrors=[];window.addEventListener('error',e=>appErrors.push(e.message));""")

        def until(expr):
            try:
                return wait(lambda:js("Boolean("+expr+")"),seconds=8)
            except AssertionError:
                raise AssertionError((expr, js("appErrors"), js("panel()?.innerText.slice(-1900)"))) from None

        def click(expr):
            until("("+expr+") && !("+expr+").disabled")
            js("("+expr+").click()")

        def fill(expr, value):
            until(expr)
            js("("+expr+").focus();("+expr+").select()")
            tab.call("Input.insertText", text=value)

        def screenshot(name):
            if captures:
                captures.mkdir(parents=True, exist_ok=True)
                png = tab.call("Page.captureScreenshot", format="png")["data"]
                (captures/(name+".png")).write_bytes(base64.b64decode(png))

        def no_horizontal_overflow():
            assert js("panel().getBoundingClientRect().right <= innerWidth+1")
            assert js("panel().getBoundingClientRect().left >= -1")
            assert js("panel().scrollWidth <= panel().clientWidth+2")

        click("document.getElementById('extensionsOpen')")
        until("document.querySelectorAll('article[data-app-name]').length >= 130")
        screenshot("desktop")
        no_horizontal_overflow()
        search = "panel().querySelector('input[placeholder=搜索工具]')"
        fill(search, "microsoft-learn")
        until("panel().querySelectorAll('article').length === 1")
        assert "Microsoft Learn" in js("panel().innerText")
        click("panel().querySelector('input[value=cli]')")
        until("panel().querySelectorAll('article').length === 0")
        click("byText('清除搜索') || byText('清空搜索')")
        until("panel().querySelectorAll('article').length > 0")
        click("panel().querySelector('button[role=switch]')")
        until("panel().querySelectorAll('article').length === 0")
        click("panel().querySelector('button[role=switch]')")
        click("panel().querySelector('input[value=mcp]')")
        click("byText('代理设置')")
        fill("panel().querySelector('input[type=password]')", "http://127.0.0.1:8899")
        click("byText('保存代理')")
        until("document.querySelectorAll('[role=dialog]').length === 1 && panel().innerText.includes('代理地址已保存')")
        click("byText('自定义')")
        click("panel().querySelector('[data-proxy-control] button[role=switch]')")
        fill("panel().querySelector('input[placeholder=docs]')", "qa-custom")
        fill("panel().querySelector('input[placeholder*=\"example.com/mcp\"]')", "https://example.com/mcp")
        click("byText('保存 MCP 服务')")
        until("document.querySelectorAll('[role=dialog]').length === 2")
        until("byText('编辑连接配置','summary')")
        click("byText('编辑连接配置','summary')")
        fill("panel().querySelector('input[type=url]')", "https://example.org/custom")
        click("byText('保存配置')")
        until("panel().innerText.includes('连接配置已保存')")
        click("panel().querySelector('button[aria-label=关闭]')")
        click("byText('导入')")
        click("panel().querySelector('button[aria-label=\"导入 mcp.json\"]')")
        until("panel().querySelector('textarea')")
        config = {"mcpServers":{"qa-import":{"url":"https://example.com/import", "headers":{"X-Api-Key":"sample-fixture-value"}}}}
        fill("panel().querySelector('textarea')", json.dumps(config))
        click("byText('保存')")
        until("document.querySelectorAll('[role=dialog]').length === 1")
        # There is a mode toggle and a separate submit button.
        js("""[...panel().querySelectorAll('button')].filter(b=>b.textContent.trim()==='导入').at(-1).click()""")
        while True:
            event = json.loads(tab.ws.recv(timeout=6))
            if event.get("method") == "Page.javascriptDialogOpening":
                assert "qa-import" in event["params"]["message"]
                assert "sample-fixture-value" not in event["params"]["message"]
                break
        tab.call("Page.handleJavaScriptDialog",accept=True)
        until("byText('编辑连接配置','summary')")
        click("byText('编辑连接配置','summary')")
        secret_input = "panel().querySelector('input[type=password][aria-label*=\"X-Api-Key\"]')"
        until(secret_input)
        assert js("("+secret_input+").value") == ""
        fill("panel().querySelector('input[type=number]')", "45")
        click("byText('保存配置')")
        until("panel().innerText.includes('连接配置已保存')")
        state = server.dispatch("ext_state", {"topic":topic_id})
        custom = next(item for item in state["items"] if item["name"] == "qa-custom")
        imported = next(item for item in state["items"] if item["name"] == "qa-import")
        assert custom["url"] == "https://example.org/custom" and custom["use_proxy"] is True
        assert imported["tool_timeout"] == 45 and imported["field_names"] == ["header:X-Api-Key"]
        assert "sample-fixture-value" not in json.dumps(state)
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        until("innerWidth === 390")
        click("byText('编辑连接配置','summary')")
        until(secret_input)
        no_horizontal_overflow()
        screenshot("mobile-editor")
        click("panel().querySelector('button[aria-label=关闭]')")
        until("document.querySelectorAll('[role=dialog]').length === 1")
        js("document.querySelector('.pb-apps-scroll').scrollTop=0")
        no_horizontal_overflow()
        screenshot("mobile-catalog")
        print("Validated desktop/mobile catalog, search/type/ready filters, manual MCP, confirmed JSON import, masked edit and persisted values.")
        print("CSP violations", js("violations"), "JS errors",js("appErrors"))
        assert not js("appErrors") and not js("violations")
        for item in (custom, imported):
            server.dispatch("ext_remove", {"id":item["id"]})

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        exercise(Path(temp),parser.parse_args().screenshots)
