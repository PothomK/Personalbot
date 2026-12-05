import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

export interface Skill { name: string; source: string; enabled: boolean }
interface OnlineSkill { name: string; repo: string }
interface Preview {
  token: string; source: string;
  skills: {name: string; body: string; files: string[]}[];
  servers: Record<string, unknown>; service_files?: string[];
}

function encode(file: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(Error("无法读取所选文件。"));
    reader.readAsDataURL(file);
  });
}

export function SkillPanel({skills, query, ready, request, refresh}: {
  skills: Skill[]; query: string; ready: boolean;
  request<T>(action: string, data?: Record<string, unknown>): Promise<T>;
  refresh(): Promise<void>;
}) {
  const [results, setResults] = useState<OnlineSkill[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [importName, setImportName] = useState("");
  const lock = useRef(false);
  const rows = skills.filter(s => (!ready || s.enabled) && (s.name + " " + s.source).toLowerCase().includes(query.trim().toLowerCase()));

  async function run(work: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true); setStatus("");
    try { await work(); }
    catch (error) { setStatus(error instanceof Error ? error.message : String(error)); }
    finally { lock.current = false; setBusy(false); }
  }
  async function inspect(data: Record<string, unknown>, online = false) {
    setPreview(null);
    setPreview(await request<Preview>(online ? "skills_online_preview" : "skills_preview", data));
  }
  async function importFiles(files: File[], folder: boolean) {
    if (!files.length) return;
    if (files.length > 256 || files.reduce((size, f) => size + f.size, 0) > 8 * 1024 * 1024)
      throw Error("请选择 8 MiB、256 个文件以内的技能或插件。");
    const name = importName.trim();
    if (!folder && files[0].name.toLowerCase().endsWith(".zip")) {
      await inspect({name, archive:await encode(files[0])}); return;
    }
    await inspect({name, files:await Promise.all(files.map(async file => ({
      path:folder ? file.webkitRelativePath.split("/").slice(1).join("/") : "SKILL.md", data:await encode(file)
    })))});
  }
  return <div className="pb-skill-panel">
    <section id="skillLibrary" className="rounded-panel bg-settings-surface px-4 py-3">
      <h3 className="settings-section-heading">已安装 Skill · {rows.length}</h3>
      {rows.map(skill => <article key={skill.name} className="apps-catalog-row flex items-center justify-between gap-3 px-3 py-3">
        <div><strong>${skill.name}</strong><p className="text-muted-foreground">{skill.source}</p></div>
        <Button variant="outline" disabled={busy} onClick={() => run(async () => {
          await request("skills_enable", {name:skill.name, enabled:!skill.enabled}); await refresh();
        })}>{skill.enabled ? "全局停用" : "全局启用"}</Button>
      </article>)}
      {!rows.length && <p>{skills.length ? "没有匹配的技能。" : "尚未安装技能。"}</p>}
    </section>
    <fieldset disabled={busy} className="rounded-panel bg-settings-surface px-4 py-3">
      <form id="skillSearchForm" onSubmit={e => {e.preventDefault(); const term = new FormData(e.currentTarget).get("term");
        void run(async () => {
          setPreview(null); setResults([]);
          const found = await request<OnlineSkill[]>("skills_search", {query:term});
          setResults(found); if (!found.length) setStatus("没有找到匹配的技能。");
        });
      }}><label>在 skills.sh 搜索<Input required id="skillSearch" minLength={2} maxLength={100} name="term" /></label><Button>搜索技能</Button></form>
      <div id="skillResults">{results.map(item => <div key={item.repo + "/" + item.name} className="flex justify-between gap-3 py-2">
        <span>{item.name} · {item.repo}</span><Button variant="outline" onClick={() => run(() => inspect({...item}, true))}>预览安装</Button>
      </div>)}</div>
      <details><summary>创建本地技能</summary><form onSubmit={e => {
        e.preventDefault(); const values = new FormData(e.currentTarget);
        void run(async () => inspect({name:values.get("name"), files:[{path:"SKILL.md", data:await encode(new Blob([String(values.get("body"))]))}]}));
      }}><label>调用名称<Input required name="name" /></label><label>SKILL.md<Textarea required name="body" rows={5}/></label>
        <Button>预览技能</Button></form></details>
      <details><summary>导入技能或组合插件</summary>
        <label>技能调用名称（可选）<Input value={importName} onChange={e => setImportName(e.target.value)} /></label>
        {[false,true].map(folder => <label key={String(folder)}>{folder ? "技能或插件文件夹" : "SKILL.md 或 ZIP"}
          <Input id={folder ? "skillFolder" : "skillUpload"} type="file" multiple={folder} accept={folder ? undefined : ".md,.zip"} {...(folder ? {webkitdirectory:""} : {})}
            onChange={e => {const files = Array.from(e.target.files || []); e.target.value = ""; void run(() => importFiles(files, folder));}} />
        </label>)}
      </details>
    </fieldset>
    {preview && <section id="skillPreview" className="rounded-panel bg-settings-surface px-4 py-3"><h3>核对安装内容</h3><p>{preview.source}</p>
      {preview.skills.map(s => <div key={s.name}><h4>${s.name}</h4><pre>{s.body}</pre><pre>{s.files.join("\n")}</pre></div>)}
      {Object.keys(preview.servers).length > 0 && <><h4>随附 MCP 服务</h4><pre>{JSON.stringify(preview.servers,null,2)}</pre></>}
      {!!preview.service_files?.length && <><h4>本地 MCP 服务文件</h4><pre>{preview.service_files.join("\n")}</pre></>}
      <Button disabled={busy} onClick={() => run(async () => {
        await request("skills_install",{token:preview.token}); setPreview(null); await refresh(); setStatus("已安装。启用后可在任意工作区点名使用。");
      })}>确认安装</Button>
    </section>}
    <output aria-live="polite">{busy ? "正在处理…" : status}</output>
  </div>;
}
