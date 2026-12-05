"""Connect an existing catalog entry and grant one MCP tool using the real UI."""
import json


def grant_search_tool(js, until, title, wanted):
    js("window.inPanel = () => [...document.querySelectorAll('[role=dialog]')].at(-1) || $('extensionsDialog');"
       "window.panelButton = label => [...(inPanel()?.querySelectorAll('button')||[])].find(b=>b.innerText.trim()===label && b.getClientRects().length)")

    def click(expr):
        until("Boolean((" + expr + ") && !(" + expr + ").disabled)")
        js("(" + expr + ").click()")

    row = "[...document.querySelectorAll('article[data-app-name]')].find(el=>el.querySelector('h3')?.textContent===" + json.dumps(title) + ")"
    click(row + "?.querySelector('button:last-of-type[aria-label]') || " + row + "?.querySelector('button')")
    until("document.querySelectorAll('[role=dialog]').length === 1")
    connect = "[...inPanel().querySelectorAll('[role=tabpanel] button')].find(b=>b.innerText.trim()==='连接')"
    if not js("Boolean("+connect+")"):
        click("panelButton('连接')")
    click(connect)
    checkbox = "document.querySelector(" + json.dumps('input[aria-label="'+wanted+'"]') + ")"
    until("Boolean(" + checkbox + ")",60)
    click("panelButton('全局启用')")
    until("!(" + checkbox + ").disabled")
    assert js("[...inPanel().querySelectorAll('input[type=checkbox]')].every(box=>!box.checked)")
    click(checkbox)
    click("panelButton('保存更改')")
    until("inPanel()?.innerText.includes('可用 1 /')")
    click("inPanel()?.querySelector('button[aria-label=关闭]')")
    click("$('settingsBack')")
    until("!document.body.classList.contains('pb-apps-open')")
