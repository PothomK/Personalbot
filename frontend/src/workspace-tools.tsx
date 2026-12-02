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
  interface CliAppInfo {
    workspaceItem?: Item;
    registeredOnly?: boolean;
    example?: string;
  }
  interface McpPresetInfo { workspaceItem?: Item; dependency_package?: string; }
}

interface WorkspaceTools {
  root: string;
  busy: boolean;
  message: string;
  error: string;
  toggle: (item: Item) => void;
  selectCli: (name: string) => void;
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
    <span>{item.enabled ? `此工作区可用 ${allowed} / ${Object.keys(item.tools).length} 个工具` :
      workspace.root ? "此连接尚未在当前工作区启用" : "选择工作区后可以启用此连接"}</span>
    <Button type="button" variant="outline" size="sm" disabled={workspace.busy || Boolean(workspace.root && !item.checked)}
      onClick={() => workspace.root ? workspace.toggle(item) : workspace.chooseWorkspace()}>
      {workspace.root ? item.enabled ? "在此工作区停用" : "在此工作区启用" : "选择工作区"}
    </Button>
  </div>;
}
