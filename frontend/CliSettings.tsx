import { useRef, useState } from "react";
import type { Item } from "@/workspace-tools";

type Request = <T>(action:string, args?: Record<string, unknown>) => Promise<T>;
type Entry = {name:string; title:string; itemId?:string; supported:boolean};
type Plan = {token:string; purpose:string; command:string; root:string; network:boolean};
const actions = {install:"安装", update:"更新", test:"检测", uninstall:"卸载"};

export function CliSettings({root, request, items, reload, chooseWorkspace}: {
  root:string; request:Request; items:Item[]; reload:() => Promise<void>; chooseWorkspace:() => void;
}) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [selected, setSelected] = useState("python");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const custom = items.filter(item => item.type === "cli" && !item.catalogName);
  const entry = entries.find(app => app.name === selected);
  const item = entry ? items.find(value => value.id === entry.itemId) : custom.find(value => value.id === selected);
  async function load() {
    const data = await request<{apps:Entry[]}>("cli_catalog");
    setEntries(data.apps);
  }
  async function run(work:() => Promise<void>) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setMessage("");
    try { await work(); }
    catch (error) { setMessage(error instanceof Error ? error.message : String(error)); }
    finally { running.current = false; setBusy(false); }
  }
  async function apply(action:keyof typeof actions) {
    if (entry) {
      const plan = await request<Plan>("cli_plan", {name:entry.name, action});
      if (!confirm([plan.purpose, plan.root, plan.network ? "此次操作需要联网" : "此次操作断网执行", plan.command].join("\n\n"))) return;
      const result = await request<{message:string}>("cli_apply", {token:plan.token});
      setMessage(result.message);
    } else if (item) {
      if (action === "uninstall" && !confirm("移除登记及该程序在所有工作区的授权？")) return;
      await request(action === "uninstall" ? "remove" : "test", {id:item.id});
      setMessage(action === "uninstall" ? "已移除登记。" : "检测完成。");
    }
    await Promise.all([reload(), load()]);
  }
  return <details className="cli-settings" onToggle={event => {
    if (event.currentTarget.open && !entries.length) void run(load);
  }}>
    <summary>CLI 工具</summary>
    {root ? <p>当前工作区 · {root}</p> : <button onClick={chooseWorkspace}>选择工作区以管理 CLI 工具</button>}
    <fieldset disabled={busy || !root}>
      <label>程序<select value={selected} onChange={event => setSelected(event.target.value)}>
        {entries.map(app => <option key={app.name} value={app.name}>{app.title}</option>)}
        {custom.map(tool => <option key={tool.id} value={tool.id}>{tool.name}</option>)}
      </select></label>
      {entry && !entry.supported && <p>当前隔离环境暂不支持此程序。</p>}
      {(Object.keys(actions) as (keyof typeof actions)[]).filter(action =>
        item ? action !== "install" && (action !== "update" || entry) : action === "install"
      ).map(action => <button key={action} disabled={entry ? !entry.supported : !item}
        onClick={() => void run(() => apply(action))}>{actions[action]}</button>)}
      {item && <button disabled={!item.checked} onClick={() => void run(async () => {
        await request("enable", {id:item.id, enabled:!item.enabled});
        await reload();
      })}>{item.enabled ? "在此工作区停用" : "在此工作区启用"}</button>}
      <details><summary>登记自定义程序</summary><form onSubmit={event => {
        event.preventDefault();
        const form = event.currentTarget;
        const fields = new FormData(form);
        void run(async () => {
          const id = await request<string>("add", {kind:"cli", name:fields.get("name"),
            config:{type:"cli", command:fields.get("command"), args:String(fields.get("args") || "").split(/\r?\n/).filter(Boolean)}});
          await reload(); setSelected(id); form.reset(); setMessage("已登记。检测通过后可在此工作区启用。");
        });
      }}>
        <label>名称<input name="name" required /></label>
        <label>命令<input name="command" required /></label>
        <label>固定参数（每行一个）<textarea name="args" /></label>
        <button>登记 CLI</button>
      </form></details>
    </fieldset>
    <output role="status">{message}</output>
  </details>;
}
