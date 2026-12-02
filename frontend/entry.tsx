import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot, type Root } from "react-dom/client";
import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { AppsCatalogSettings, DEFAULT_CUSTOM_MCP_FORM, type AppsCatalogFilter } from "@/components/settings/system/AppsSettings";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import type { McpOAuthFlowPayload, McpPresetInfo } from "@/lib/types";
import { WorkspaceContext, type Item, type Policy } from "@/workspace-tools";
import zh from "@/zh.json";
import { mcpName, mergeMcpCatalog, mergeCliCatalog, type CliEntry } from "./catalog";

void i18n.use(initReactI18next).init({lng:"zh-CN", fallbackLng:"zh-CN", resources:{"zh-CN":{translation:zh}},
  interpolation:{escapeValue:false}, initAsync:false});

type Params = Record<string, unknown>;
interface Host {
  root: string;
  request<T>(action: string, data?: Params): Promise<T>;
  close(prompt?: string, destination?: "workspace" | "terminal"): void;
}
interface Catalog {apps: CliEntry[]; warnings?: string[]}
type Setup = {name:string; tab:"connection" | "tools"};
const initialForm = {...DEFAULT_CUSTOM_MCP_FORM, transport:"streamableHttp" as const};
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const textOf = (error: unknown) => error instanceof Error ? error.message : String(error);
const cliLabel = {install:"安装", update:"更新", uninstall:"卸载", test:"测试"};

function Apps({host, dismiss}: {host:Host; dismiss:(prompt?:string, destination?:"workspace" | "terminal")=>void}) {
  const [items, setItems] = useState<Item[]>([]);
  const [presets, setPresets] = useState<McpPresetInfo[] | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<AppsCatalogFilter>({kind:"all", status:"all"});
  const initializedFilter = useRef(false);
  const [action, setAction] = useState<string | null>(null);
  const lock = useRef(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [failures, setFailures] = useState<Record<string, string>>({});
  const [fields, setFields] = useState<Record<string, Record<string, string>>>({});
  const [form, setForm] = useState<typeof DEFAULT_CUSTOM_MCP_FORM>(initialForm);
  const [config, setConfig] = useState("");
  const [setup, setSetup] = useState<Setup | null>(null);
  const [cliFocus, setCliFocus] = useState<string | null>(null);
  const [oauth, setOAuth] = useState<McpOAuthFlowPayload | null>(null);
  const [proxy, setProxy] = useState({configured:false,address:""});
  const [proxyEditor, setProxyEditor] = useState(false);
  const [proxyDraft, setProxyDraft] = useState("");
  const flowId = useRef("");
  const alive = useRef(true);
  const mcpRows = mergeMcpCatalog(presets || [], items, failures);
  const cliRows = mergeCliCatalog(catalog?.apps || [], items);
  const tell = (info: string) => { setError(""); setMessage(info); };
  const request = host.request;

  async function reload() {
    const results = await Promise.allSettled([
      request<{items:Item[]}>("state"), request<{presets:McpPresetInfo[];proxy_configured?:boolean;proxy_address?:string}>("mcp_catalog"), request<Catalog>("cli_catalog")
    ]);
    if (!alive.current) return;
    const [state, mcp, cli] = results;
    if (state.status === "fulfilled") {
      setItems(state.value.items);
      if (!initializedFilter.current) {
        initializedFilter.current = true;
        const ready = state.value.items.some(item => item.checked && item.enabled &&
          (item.type === "cli" || Object.values(item.policies).some(mode => mode !== "off")));
        if (ready) setFilter({kind:"all",status:"ready"});
      }
    }
    if (mcp.status === "fulfilled") {
      setPresets(mcp.value.presets);
      setProxy({configured:Boolean(mcp.value.proxy_configured),address:mcp.value.proxy_address || ""});
    }
    if (cli.status === "fulfilled") setCatalog(cli.value);
    const failed = results.find(result => result.status === "rejected");
    if (failed?.status === "rejected") throw failed.reason;
  }
  useEffect(() => {
    alive.current = true;
    reload().catch(e => setError(textOf(e))).finally(() => setLoading(false));
    return () => {
      alive.current = false;
      if (flowId.current) void request("mcp_oauth_cancel", {flow_id:flowId.current}).catch(() => {});
    };
  }, [host]);

  async function run(key: string, work: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setAction(key); setError(""); setMessage("");
    try { await work(); }
    catch (err) { setError(textOf(err)); }
    finally {
      try { await reload(); }
      catch (err) { setError(previous => previous || textOf(err)); }
      lock.current = false; setAction(null);
    }
  }
  function close(prompt?:string, destination?:"workspace" | "terminal") {
    if (lock.current && !flowId.current) return;
    dismiss(prompt, destination);
  }

  async function refreshCatalog() {
    const refreshed = await request<Catalog>("cli_catalog", {refresh:true});
    setCatalog(refreshed);
    tell(refreshed.warnings?.join("\n") || `目录已更新，共 ${refreshed.apps.length} 个 CLI 应用。`);
  }
  function openProxy() {setProxyDraft(""); setProxyEditor(true);}
  async function saveProxy(address:string) {
    await request("mcp_proxy_save", {address});
    setProxyDraft(""); setProxyEditor(false); tell(address ? "代理地址已保存。" : "代理地址已清除。");
  }
  async function prepareDependency(name:string) {
    const plan = await request<{token:string;purpose:string;root:string;command:string}>("mcp_dependency_plan", {preset:name});
    if (!confirm([plan.purpose,"工作区：" + plan.root,"此次操作需要联网。",plan.command,"下载这些运行依赖？"].join("\n\n"))) return;
    const result = await request<{message:string}>("mcp_dependency_apply", {token:plan.token});
    tell(result.message);
  }
  async function toggle(item: Item) {
    await request("enable", {id:item.id, enabled:!item.enabled});
    if (item.type === "cli") setCliFocus(item.enabled ? null : item.name);
    tell(item.enabled ? "已在此工作区停用。" : item.type === "cli" ? "已在此工作区启用。" :
      "已在此工作区启用。勾选需要的工具，再应用更改。");
  }
  async function savePolicies(item: Item, policies: Record<string, Policy>) {
    await request("policies", {id:item.id, revision:item.revision, policies});
    tell(`已保存，此工作区可用 ${Object.keys(policies).length} 个工具。`);
  }
  async function cliAction(operation: keyof typeof cliLabel, name: string) {
    const app = cliRows.find(value => value.name === name)!;
    const item = app.workspaceItem;
    if (app.registeredOnly && item) {
      if (operation === "uninstall") {
        if (!confirm("移除「" + name + "」的登记及其全部工作区授权？")) return;
        await request("remove", {id:item.id}); setCliFocus(null); tell("已移除登记。");
      } else {
        await request("test", {id:item.id});
        setCliFocus(item.enabled ? name : null); tell("已在隔离环境中找到程序。" + (item.enabled ? "" : "在当前工作区启用后即可使用。"));
      }
      return;
    }
    const plan = await request<{token:string; command:string; purpose:string; network:boolean; root:string}>("cli_plan", {name,action:operation});
    if (operation !== "test" && !confirm([plan.purpose, "工作区：" + plan.root,
      plan.network ? "此次操作需要联网。" : "此次操作断网执行。", plan.command, "确认" + cliLabel[operation] + "？"].join("\n\n"))) return;
    const result = await request<{id?:string; message:string}>("cli_apply", {token:plan.token});
    if (operation === "uninstall") setCliFocus(null);
    else if (item?.enabled) setCliFocus(name);
    tell(result.message + (operation === "install" ? " 在此工作区启用后，可在对话中使用 @" + name + "。" : ""));
  }
  function clearFailure(name:string) {
    setFailures(previous => {const next = {...previous}; delete next[name]; return next;});
  }
  async function discover(name:string, id:string, openTools:boolean) {
    try {
      const result = await request<{count:number}>("test", {id});
      clearFailure(name);
      tell(`连接成功，发现 ${result.count} 个工具。`);
      if (openTools) setSetup({name,tab:"tools"});
    } catch (err) {
      setFailures(previous => ({...previous,[name]:textOf(err)}));
      throw err;
    }
  }
  async function prepare(name:string, values: Record<string,string>) {
    const preset = mcpRows.find(row => row.name === name)!;
    const item = preset.workspaceItem;
    const wantsProxy = preset.transport !== "stdio" && values.use_proxy !== undefined ? values.use_proxy === "true" : undefined;
    const proxyChanged = wantsProxy !== undefined && wantsProxy !== Boolean(item?.use_proxy);
    const updates = Object.fromEntries(Object.entries(values).filter(([key,value]) => key !== "use_proxy" && value.trim()));
    let id = item?.id;
    if (preset.source === "custom") {
      if (!id) throw Error("连接已被移除，请重新打开工具目录。");
      if (item && proxyChanged) await request("mcp_update", {id,revision:item.revision,keep_fields:item.field_names || [],
        config:{type:item.type,url:item.url,auth:item.auth || "none",toolTimeout:item.tool_timeout || 30,useProxy:wantsProxy}});
      if (updates.bearer) await request("key", {id,secret:updates.bearer});
    } else if (!id || Object.keys(updates).length || proxyChanged) {
      id = await request<string>("mcp_connect", {preset:name, id, values:updates,use_proxy:wantsProxy});
    }
    setFields(previous => {const next = {...previous}; delete next[name]; return next;});
    return id!;
  }
  async function mcpAction(operation:string, name:string, values:Record<string,string> = {}) {
    const item = mcpRows.find(p => p.name === name)?.workspaceItem;
    if (operation === "remove" && item) {
      if (!confirm("移除「" + item.name + "」及其全部工作区授权？")) return;
      await request("remove", {id:item.id}); clearFailure(name); tell("已移除连接。"); return;
    }
    if (operation === "test" && item) {
      await discover(name, item.id, false); return;
    }
    const id = await prepare(name, values);
    // A failed first test still leaves a registered connection users can repair.
    await reload();
    await discover(name, id, true);
  }
  async function startOAuth(name:string, values:Record<string,string> = {}) {
    const id = await prepare(name, values);
    await reload();
    const flow = await request<McpOAuthFlowPayload>("mcp_oauth_start", {id});
    flowId.current = flow.flow_id;
    const current = {...flow, name, status:"authorization_required" as const};
    setOAuth(current);
    // Offer a real user-initiated link for browsers that block asynchronous popups.
    if (flow.authorization_url) window.open(flow.authorization_url, "_blank", "noopener,noreferrer");
    try {
      while (alive.current && flowId.current === flow.flow_id) {
        await delay(1200);
        if (!alive.current || flowId.current !== flow.flow_id) break;
        const status = await request<McpOAuthFlowPayload>("mcp_oauth_status", {flow_id:flow.flow_id});
        if (!alive.current || flowId.current !== flow.flow_id) break;
        if (status.status === "connected") {await discover(name, id, true); return;}
        if (status.status === "failed") throw Error(status.error || "登录失败，请重试。");
        if (status.status === "cancelled") {tell("已取消登录。"); return;}
        setOAuth({...current,...status,name});
      }
    } finally {flowId.current = ""; setOAuth(null);}
  }
  async function cancelOAuth() {
    if (!flowId.current) return;
    try {
      await request("mcp_oauth_cancel", {flow_id:flowId.current});
      flowId.current = ""; setOAuth(null); tell("已取消登录。");
    } catch (err) {setError(textOf(err));}
  }
  async function saveCustom() {
    const type = form.transport === "streamableHttp" ? "http" : form.transport;
    const connection: Params = type === "stdio" ? {type, command:form.command.trim(),
      args:form.args.trim() ? JSON.parse(form.args) : []} : {type, url:form.url.trim()};
    if (type === "stdio" && form.env.trim()) connection.env = JSON.parse(form.env);
    if (type !== "stdio" && form.auth === "headers" && form.headers.trim()) connection.headers = JSON.parse(form.headers);
    if (type !== "stdio" && form.auth === "oauth") connection.auth = "oauth";
    if (type !== "stdio") connection.useProxy = form.useProxy;
    if (form.toolTimeout.trim()) connection.toolTimeout = Number(form.toolTimeout);
    const id = await request<string>("add", {kind:"mcp", name:form.name.trim(), config:connection});
    setForm(initialForm); setSetup({name:"custom-" + id, tab:"connection"}); setFilter({kind:"mcp",status:"all"}); setQuery("");
    tell("连接已登记。请测试连接以发现工具。");
  }
  async function importConfig() {
    const raw = JSON.parse(config);
    const servers = raw.mcpServers ?? raw;
    const preview = await request<Array<{name:string;type:string;url?:string;command?:string}>>("preview", {servers});
    if (!confirm("确认登记以下 MCP 连接？\n\n" + preview.map(row => [row.name,row.type,row.url || row.command].join(" · ")).join("\n"))) return;
    const ids = await request<string[]>("import", {servers});
    setConfig(""); setQuery(""); setFilter({kind:"mcp",status:"all"});
    if (ids.length === 1) setSetup({name:"custom-" + ids[0],tab:"connection"});
    tell(`已登记 ${ids.length} 个连接。点击连接以发现工具。`);
  }
  async function addCli(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formNode = event.currentTarget;
    const data = new FormData(formNode);
    await run("custom:cli", async () => {
      const name = String(data.get("name")).trim();
      const args = String(data.get("args") || "");
      await request("add", {kind:"cli",name,config:{type:"cli",command:String(data.get("command")).trim(),args:args ? args.split(/\r?\n/) : []}});
      formNode.reset(); setFilter({kind:"cli",status:"all"}); setQuery(name); tell("已登记。打开该程序的操作菜单，检测程序。");
    });
  }
  const catalogBusy = loading || Boolean(action);
  const focus = cliRows.find(app => app.name === cliFocus && app.workspaceItem?.checked && app.workspaceItem.enabled);
  return <WorkspaceContext.Provider value={{root:host.root, busy:catalogBusy, message, error,
    toggle:item => void run("workspace:" + item.id, () => toggle(item)),
    apply:(item, policies) => void run("tools:" + mcpName(item), () => savePolicies(item, policies)),
    selectCli:setCliFocus,
    prepareDependency:name => void run("dependency:" + name, () => prepareDependency(name)),
    editConnection:(item, config, keep) => void run("edit:" + item.id, async () => {
      await request("mcp_update", {id:item.id, revision:item.revision, config, keep_fields:keep});
      clearFailure(mcpName(item)); tell("连接配置已保存。点击连接以检测服务。");
    }),
    removeKey:item => void run("key:" + item.id, async () => {
      if (!confirm("移除凭据并撤销此连接的工作区授权？")) return;
      await request("key", {id:item.id,secret:""}); tell("凭据已移除，请重新连接。");
    }), chooseWorkspace:() => close(undefined,"workspace")}}>
    <Dialog open onOpenChange={opened => {if (!opened) close();}}>
      <DialogContent id="extensionsDialog" showCloseButton={false} className="pb-apps-shell">
        <div className="pb-apps-bar">
          <div><DialogTitle>应用与工具</DialogTitle><DialogDescription>{host.root ? "当前工作区 · " + host.root : "独立对话 · 选择工作区后即可启用工具"}</DialogDescription></div>
          <Button type="button" variant="ghost" className="ext-close" onClick={() => close()}>关闭</Button>
        </div>
        <div className="pb-apps-scroll">
          <div className="pb-apps-links">
            <Button type="button" variant="ghost" disabled={catalogBusy} onClick={openProxy}>代理设置</Button>
            <Button type="button" variant="ghost" disabled={catalogBusy} onClick={() => void run("refresh:catalog",refreshCatalog)}>刷新 CLI 目录</Button>
            <Button type="button" variant="ghost" disabled={catalogBusy} onClick={() => host.root ? close(undefined,"terminal") : close(undefined,"workspace")}>
              {host.root ? "隔离环境设置" : "选择工作区"}
            </Button>
          </div>
          <AppsCatalogSettings setupName={setup?.name} setupTab={setup?.tab} onSetupOpened={() => setSetup(null)}
            onConfigureProxy={proxy.configured ? undefined : openProxy}
            cliApps={catalog || items.length ? {apps:cliRows,installed_count:cliRows.filter(app => app.installed).length} : null}
            mcpPresets={presets || items.length ? {presets:mcpRows,installed_count:mcpRows.filter(p => p.installed).length} : null}
            cliAppsLoading={loading} mcpPresetsLoading={loading} query={query} filter={filter}
            onQueryChange={setQuery} onFilterChange={value => {initializedFilter.current = true; setFilter(value);}} cliActionKey={action} mcpActionKey={action}
            mcpOAuthFlow={oauth} mcpOAuthPopupBlocked={true} mcpOAuthCallbackUrl="" mcpOAuthCompleting={false} mcpOAuthCallbackError={null}
            cliError={null} cliMessage={null} cliFocusName={focus?.name || null} mcpError={error} mcpMessage={message}
            mcpFieldValues={fields} customMcpForm={form} mcpConfigImport={config} showBrandLogos={false} requiresRestartPending={false}
            onCliAction={(op,name) => void run(op + ":" + name, () => cliAction(op,name))}
            onMcpAction={(op,name,values) => void run(op + ":" + name, () => mcpAction(op,name,values))}
            onMcpOAuthConnect={(name,_reset,values) => void run("oauth:" + name, () => startOAuth(name,values))}
            onMcpOAuthCancel={() => void cancelOAuth()} onMcpOAuthOpen={() => {if (oauth?.authorization_url) window.open(oauth.authorization_url,"_blank","noopener,noreferrer");}}
            onMcpOAuthCallbackUrlChange={() => {}} onMcpOAuthComplete={() => {}}
            onDismissStatus={() => tell("")} onBackToChat={() => close(focus?.example || (focus ? "@" + focus.name + " 看看这个程序能做什么。" : undefined))}
            onMcpFieldChange={(name,key,value) => setFields(prev => ({...prev,[name]:{...prev[name],[key]:value}}))}
            onCustomMcpFormChange={setForm} onMcpConfigImportChange={setConfig} onSaveCustomMcp={() => void run("custom:mcp",saveCustom)}
            onImportMcpConfig={() => void run("import",importConfig)}
            onMcpToolsChange={() => {}} />
          {filter.kind === "cli" && <details className="pb-custom-cli">
            <summary>登记隔离环境中已有的程序</summary>
            <form onSubmit={addCli}>
              <label>调用名称<input name="name" required placeholder="例如 python" /></label>
              <label>隔离环境内的程序<input name="command" required placeholder="例如 python3" /></label>
              <label>固定参数（每行一个，可选）<textarea name="args" rows={2}/></label>
              <Button type="submit" disabled={catalogBusy}>登记 CLI</Button>
            </form>
          </details>}
          {(error || message) && <output className="ext-message sr-only">{error || message}</output>}
        </div>
      </DialogContent>
    </Dialog>
    <Dialog open={proxyEditor} onOpenChange={opened => {if (!lock.current) {setProxyEditor(opened); setProxyDraft("");}}}>
      <DialogContent className="max-w-md">
        <DialogTitle>远程 MCP 代理</DialogTitle>
        <DialogDescription>{proxy.configured ? "当前代理 · " + proxy.address : "使用 HTTP CONNECT 代理连接启用了代理的远程 MCP 服务。"}</DialogDescription>
        <form className="pb-proxy-form" onSubmit={event => {event.preventDefault(); void run("global:proxy",() => saveProxy(proxyDraft.trim()));}}>
          <label>代理地址<input type="password" required autoComplete="new-password" placeholder="http://127.0.0.1:7890"
            value={proxyDraft} onChange={event => setProxyDraft(event.target.value)} /></label>
          <p>如需认证，可填写 http://用户名:密码@主机:端口。</p>
          {error && <p role="alert" className="pb-inline-error">{error}</p>}
          <div className="flex justify-end gap-2">
            {proxy.configured && <Button type="button" variant="outline" disabled={catalogBusy}
              onClick={() => {if (confirm("清除已保存的代理地址和凭据？")) void run("global:proxy", () => saveProxy(""));}}>清除代理</Button>}
            <Button disabled={catalogBusy || !proxyDraft.trim()} type="submit">保存代理</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </WorkspaceContext.Provider>;
}

let mount: Root | null = null;
(window as Window & {personalbotApps?: unknown}).personalbotApps = {
  open(host: Host) {
    if (mount) return;
    const node = document.createElement("div");
    document.body.append(node);
    document.body.classList.add("pb-apps-open");
    mount = createRoot(node);
    mount.render(<Apps host={host} dismiss={(prompt, destination) => {
      mount?.unmount(); mount = null; node.remove();
      document.body.classList.remove("pb-apps-open"); host.close(prompt,destination);
    }}/>);
  }
};
