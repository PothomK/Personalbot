import { createContext, useContext } from "react";
import { Button } from "@/components/ui/button";

export type Policy = "off" | "ask" | "auto";
export interface Item {
  id: string;
  name: string;
  type: string;
  checked: boolean;
  enabled: boolean;
  policies: Record<string, Policy>;
  tools: Record<string, {name: string; description: string}>;
  revision: number;
  preset?: string;
  auth?: string;
  field_names?: string[];
  hasKey?: boolean;
  hasBearer?: boolean;
  error?: string;
  tool_timeout?: number;
  use_proxy?: boolean;
  url?: string;
  command?: string;
  args?: string[];
  catalogName?: string;
}

declare module "@/lib/types" {
  interface McpPresetInfo { workspaceItem?: Item; dependency_package?: string; }
}

interface WorkspaceTools {
  root: string;
  busy: boolean;
  message: string;
  error: string;
  toggle: (item: Item) => void;
  apply: (item: Item, policies: Record<string, Policy>) => void;
  removeKey: (item: Item) => void;
  prepareDependency: (name: string) => void;
  editConnection: (item: Item, config: Record<string, unknown>, keep: string[]) => void;
  chooseWorkspace: () => void;
}
export const WorkspaceContext = createContext<WorkspaceTools | null>(null);
export function useWorkspaceTools() {
  return useContext(WorkspaceContext)!;
}
export function WorkspaceGrant({item}: {item: Item}) {
  const workspace = useWorkspaceTools();
  const allowed = Object.values(item.policies).filter(mode => mode !== "off").length;
  return <div className="pb-grant">
    <span>{item.enabled ? `全局可用 ${allowed} / ${Object.keys(item.tools).length} 个工具` : "尚未启用此连接"}</span>
    <Button type="button" variant="outline" size="sm" disabled={workspace.busy || !item.checked}
      onClick={() => workspace.toggle(item)}>
      {item.enabled ? "全局停用" : "全局启用"}
    </Button>
  </div>;
}
