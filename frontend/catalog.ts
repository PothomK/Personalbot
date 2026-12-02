import type { CliAppInfo, McpPresetInfo } from "@/lib/types";
import type { Item } from "@/workspace-tools";

export interface CliEntry {
  name: string; title: string; description: string; source: string; command: string;
  requirements: string; supported: boolean; reason: string; installed: boolean;
  itemId?: string; example?: string; category?: string; logo_url?: string;
}
export const mcpName = (item: Item) => item.preset || "custom-" + item.id;
export function mergeMcpCatalog(presets: McpPresetInfo[], items: Item[], errors: Record<string, string>) {
  const custom: McpPresetInfo[] = items.filter(item => !item.preset && item.type !== "cli").map(item => ({
    name: mcpName(item), display_name: item.name, description: "已登记的 MCP 服务", docs_url: "",
    category: "自定义", source: "custom", requires: "", note: "", transport: item.type === "http" ? "streamableHttp" : item.type,
    auth: item.auth === "oauth" ? "oauth" : null, connection_summary: item.url || [item.command, ...(item.args || [])].join(" "),
    required_fields: item.url && item.auth !== "oauth" && item.auth !== "headers" ? [{name:"bearer", label:"Bearer 凭据（可选）", required:false,
      configured: Boolean(item.hasBearer ?? item.hasKey), secret:true, placeholder:"填写服务提供的访问令牌"}] : [],
    installed:true, configured:false, available:true, install_supported:true, status:"not_installed"
  }));
  return [...presets, ...custom].map(preset => {
    const item = items.find(value => value.type !== "cli" && mcpName(value) === preset.name);
    const required_fields = (preset.required_fields || []).map(field => ({
      ...field, configured: field.configured || Boolean(item?.field_names?.includes(field.name))
    }));
    const error = errors[preset.name] || item?.error || null;
    return {...preset, workspaceItem:item, required_fields, installed:Boolean(item), configured:Boolean(item?.checked),
      use_proxy:item?.use_proxy, connection_summary:item?.url || preset.connection_summary, error,
      runtime_status:error ? "failed" : item?.checked ? "connected" : undefined,
      status:item?.checked ? "configured" : required_fields.some(field => field.required && !field.configured) ? "missing_credentials" : "not_installed",
      tool_names:Object.keys(item?.tools || {}), tool_count:Object.keys(item?.tools || {}).length,
      enabled_tools:Object.keys(item?.policies || {}).filter(name => item?.enabled && item.policies[name] !== "off")};
  });
}

export function mergeCliCatalog(entries: CliEntry[], items: Item[]): CliAppInfo[] {
  const legacy = items.filter(item => item.type === "cli" && !item.catalogName);
  const catalog = entries.filter(entry => !legacy.some(item => item.name.toLowerCase() === entry.name.toLowerCase())).map(entry => {
    const item = items.find(value => value.id === entry.itemId || value.catalogName === entry.name);
    return {name:entry.name, display_name:entry.title || entry.name, category:entry.category || "CLI",
      description: [entry.description, !entry.supported ? entry.reason : ""].filter(Boolean).join(" · "),
      requires:entry.requirements || "", source:entry.source || "", entry_point:entry.command || entry.name,
      install_supported:entry.supported, installed:entry.installed, available:entry.installed,
      status:entry.installed ? "installed" : "not_installed", skill_installed:false,
      workspaceItem:item, example:entry.example, logo_url:entry.logo_url};
  });
  return [...legacy.map(item => ({name:item.name, display_name:item.name, category:"自定义 CLI", description:
    [item.command, ...(item.args || [])].join(" ") + (item.checked ? "" : " · 待检测"),
    entry_point:item.command || item.name, source:"自定义", requires:"隔离环境", installed:true, available:item.checked,
    install_supported:false, status:"installed", skill_installed:false, registeredOnly:true, workspaceItem:item})), ...catalog];
}
