import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useWorkspaceTools, type Item } from "@/workspace-tools";

export function CustomConnectionEditor({item}: {item:Item}) {
  const workspace = useWorkspaceTools();
  const [type, setType] = useState(item.type);
  const [url, setUrl] = useState(item.url || "");
  const [command, setCommand] = useState(item.command || "");
  const [args, setArgs] = useState((item.args || []).join("\n"));
  const [auth, setAuth] = useState(item.auth || "none");
  const [timeout, setTimeoutValue] = useState(item.tool_timeout || 30);
  const [fields, setFields] = useState((item.field_names || []).map((key, index) => ({
    id:index, prefix:key.split(":")[0], name:key.slice(key.indexOf(":")+1), value:"", original:key
  })));
  const local = type === "stdio";
  const prefix = local ? "env" : "header";
  const visible = local || auth === "headers" ? fields.filter(field => field.prefix === prefix) : [];
  const argv = args ? args.split(/\r?\n/) : [];
  const sameDestination = type === item.type && (local ? command.trim() === item.command &&
    JSON.stringify(argv) === JSON.stringify(item.args || []) : url.trim() === item.url && auth === (item.auth || "none"));
  const update = (id:number, key:"name" | "value", value:string) =>
    setFields(previous => previous.map(field => field.id === id ? {...field,[key]:value} : field));
  const keys = visible.map(field => prefix === "header" ? field.name.trim().toLowerCase() : field.name.trim());
  const duplicate = keys.length !== new Set(keys).size;
  return <details className="pb-connection-editor">
    <summary>编辑连接配置</summary>
    <form onSubmit={event => {
      event.preventDefault();
      if (duplicate) return;
      const keep = sameDestination ? visible.filter(field => field.original === prefix + ":" + field.name.trim() && !field.value)
        .map(field => field.original) : [];
      const values = Object.fromEntries(visible.filter(field => field.value).map(field => [field.name.trim(),field.value]));
      const config = local ? {type, command:command.trim(), args:argv, env:values, toolTimeout:timeout} :
        {type, url:url.trim(), auth, headers:values, toolTimeout:timeout, useProxy:item.use_proxy};
      workspace.editConnection(item, config, keep);
    }}>
      <label>连接方式<select value={type} onChange={e => setType(e.target.value)}>
        <option value="http">HTTP</option><option value="sse">SSE</option><option value="stdio">隔离 stdio</option>
      </select></label>
      {local ? <>
        <label>隔离环境内的程序<input required value={command} onChange={e => setCommand(e.target.value)}/></label>
        <label>启动参数（每行一个）<textarea value={args} onChange={e => setArgs(e.target.value)} rows={2}/></label>
      </> : <>
        <label>服务地址<input type="url" required value={url} onChange={e => setUrl(e.target.value)}/></label>
        <label>认证方式<select value={auth} onChange={e => setAuth(e.target.value)}>
          <option value="none">无或单独填写 Bearer 凭据</option><option value="oauth">OAuth 登录</option><option value="headers">自定义请求头</option>
        </select></label>
      </>}
      <label>工具超时（秒）<input type="number" min="1" max="600" required value={timeout}
        onChange={e => setTimeoutValue(Number(e.target.value))}/></label>
      {(local || auth === "headers") && <fieldset>
        <legend>{local ? "环境变量" : "请求头"}</legend>
        {visible.map(field => <div className="pb-secret-row" key={field.id}>
          <input aria-label="字段名" required value={field.name} onChange={e => update(field.id,"name",e.target.value)}/>
          <input type="password" aria-label={field.name + " 的值"} autoComplete="new-password"
            required={!sameDestination || field.original !== prefix + ":" + field.name.trim()}
            placeholder={sameDestination && field.original ? "留空保留现有值" : "填写值"} value={field.value} onChange={e => update(field.id,"value",e.target.value)}/>
          <Button type="button" size="sm" variant="ghost" onClick={() => setFields(previous => previous.filter(value => value.id !== field.id))}>移除</Button>
        </div>)}
        <Button type="button" variant="outline" size="sm" onClick={() => setFields(previous =>
          [...previous,{id:Math.max(-1,...previous.map(field => field.id))+1,prefix,name:"",value:"",original:""}])}>添加{local ? "环境变量" : "请求头"}</Button>
      </fieldset>}
      {duplicate && <p role="alert">字段名称重复。</p>}
      {!sameDestination && <p>连接目标或认证方式已更改，原有凭据会被清除。</p>}
      <p>修改后需重新检测连接，并重新授权工具。</p>
      <Button type="submit" disabled={workspace.busy || duplicate}>保存配置</Button>
    </form>
  </details>;
}
