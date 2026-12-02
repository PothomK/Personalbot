'use strict';
(() => {
  const byRoot = new Map();
  const loading = new Set();
  const inputs = new Map();
  let settingsRoot;
  const ctx = t => ({topic:t.id, epoch:t.epoch});

  window.renderTerminalStatus = t => {
    const status = document.getElementById('terminalStatus');
    if (!status || !t?.root) return;
    const cfg = byRoot.get(t.root);
    status.textContent = cfg?.id ? '隔离终端 · '+(cfg.tools || cfg.image) : '终端待检测';
    status.title = cfg?.id ? cfg.image+' · 默认断网' : '在设置中检测此工作区的执行环境';
    if (!cfg && !loading.has(t.root)) {
      loading.add(t.root);
      api('terminal_state',ctx(t)).then(value=>{
        byRoot.set(t.root,value);
        if (active===t.id) window.renderTerminalStatus(t);
      }).catch(notice).finally(()=>loading.delete(t.root));
    }
  };

  async function settingsPanel() {
    const box = $('terminal-settings');
    const t = state?.topics.find(v=>v.id===active);
    if (!box || !t) return;
    settingsRoot=t.root;
    const heading = element('h3','隔离终端与工具链');
    if (!t.root) {
      box.replaceChildren(heading,element('p','选择工作区后可配置其工具链镜像。'));
      return;
    }
    const cfg = await api('terminal_state',ctx(t));
    if (active!==t.id || settingsRoot!==t.root) return;
    byRoot.set(t.root,cfg);
    const field = element('label','工作区工具链镜像');
    const image = element('input','');
    image.value=cfg.image;
    image.id='terminal-image';
    image.setAttribute('list','terminal-images');
    const choices=element('datalist','');choices.id='terminal-images';
    for(const tag of ['public.ecr.aws/docker/library/python:3.11-slim-bookworm','public.ecr.aws/docker/library/node:22-bookworm-slim']) {
      const choice=element('option','');choice.value=tag;choices.append(choice);
    }
    field.append(image,choices);
    const out=element('output',cfg.id ? cfg.tools+' · '+cfg.id : '等待检测。');
    out.id='terminal-result';
    async function detect(pull,start=false) {
      const buttons = box.querySelectorAll('button');
      buttons.forEach(b=>b.disabled=true);
      out.textContent = start ? '正在启动本机 Docker Desktop…' : pull ? '正在下载镜像并检测隔离环境…' : '正在检测离线父子进程和工具版本…';
      try {
        const result = await api(start?'terminal_start':'terminal_qualify',{...ctx(t),image:image.value.trim(),pull});
        byRoot.set(t.root,result);
        out.textContent='检测通过 · '+result.tools+' · '+result.id;
      } catch(e) {
        byRoot.delete(t.root);
        out.textContent = e.message;
      } finally {
        buttons.forEach(b=>b.disabled=false);
        if(active===t.id) window.renderTerminalStatus(t);
      }
    }
    const actions=element('div','','actions');
    const detectButton=button('检测本机镜像',()=>detect(false));
    detectButton.id='terminal-detect';
    actions.append(detectButton,button('启动 Docker 并复检',()=>detect(false,true)),button('联网下载并检测',()=>detect(true)),
      button('下载联网隔离组件',async()=>{
        out.textContent='正在下载固定版本的网络隔离组件…';
        try {await api('terminal_download_policy',ctx(t));out.textContent='联网隔离组件已就绪。';}
        catch(e){out.textContent=e.message;}
      }));
    const install=element('a','下载 Docker Desktop（官方）');
    install.href='https://www.docker.com/products/docker-desktop/';install.target='_blank';install.rel='noopener noreferrer';
    box.replaceChildren(heading,element('p',t.root),element('p','安装并启动 Docker Desktop，选择 Linux 容器。Windows 可能要求启用虚拟化或 WSL 2。'),install,
      field,element('p','可填写 Python 或 Node.js 镜像名。镜像与依赖可复用，依赖按工作区及镜像隔离。Python 使用 pip install --user，Node.js 使用 npm install -g。每个新任务使用当前项目的独立副本。'),
      actions,out);
  }
  document.addEventListener('DOMContentLoaded',()=>{
    const dialog=$('config');
    if(dialog) new MutationObserver(()=>{if(dialog.open) settingsPanel().catch(notice);}).observe(dialog,{attributes:true,attributeFilter:['open']});
    const box=$('terminal-settings');
    if(box) {
      const owner=box.closest('dialog');
      if(owner && owner!==dialog) new MutationObserver(()=>{if(owner.open) settingsPanel().catch(notice);}).observe(owner,{attributes:true,attributeFilter:['open']});
      box.addEventListener('toggle',()=>settingsPanel().catch(notice));
    }
  });

  window.terminalControls = (row,ev,turn) => {
    const t=state.topics.find(v=>v.id===turn.topic);
    if (!t) return;
    if (ev.artifact_id) {
      row.append(button('下载本次产物 ZIP',async()=>{
        const bytes=Uint8Array.from(atob(await api('terminal_download',{topic:t.id,id:ev.artifact_id})),v=>v.charCodeAt(0));
        const url=URL.createObjectURL(new Blob([bytes],{type:'application/zip'}));
        const link=element('a',''); link.download='Personalbot-output-'+ev.artifact_id+'.zip';link.href=url;link.click();
        setTimeout(()=>URL.revokeObjectURL(url),30000);
      }));
    }
    if (ev.workspace) row.append(element('p',ev.workspace+' · '+(ev.network?'本次允许联网':'断网')+' · '+Math.max(0,Math.round((ev.ended || Date.now()/1000)-ev.started))+' 秒'));
    if (ev.direct && ev.output!==undefined && turn.status!=='running' && turn.source_root===t.root && !t.archived) {
      row.append(button('让助手分析',()=>window.analyzeTerminal(turn)));
    }
    if (!ev.run_id || ev.ended || turn.status!=='running' || ev.status!=='running') return;
    const args={...ctx(t),id:ev.run_id};
    if (ev.waiting) row.append(element('p','等待输入'));
    // Polling re-renders cards. Keep the same control nodes and typed values.
    if (!inputs.has(ev.run_id)) {
      const controls=element('div','','terminal-controls');
      const input=element('input',''); input.placeholder='发送到此进程的标准输入'; input.setAttribute('aria-label','进程输入');
      const write=async()=>{await api('terminal_input',{...args,text:input.value}); input.value='';};
      input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();write().catch(notice);}});
      const port=element('input',''); port.type='number';port.min=1;port.max=65535;port.placeholder='服务端口';port.setAttribute('aria-label','容器服务端口');
      const preview=button('检测本机预览',async()=>{await api('terminal_preview',{...args,port:Number(port.value)}); await refresh(active);});
      controls.append(input,button('发送输入',write),button('停止任务',()=>api('terminal_stop',args)),port,preview);
      inputs.set(ev.run_id,controls);
      if (inputs.size>32) inputs.delete(inputs.keys().next().value);
    }
    row.append(inputs.get(ev.run_id));
    if (ev.preview_url) {
      const a=element('a','打开本机静态预览（页面脚本已禁用）'); a.href=ev.preview_url; a.target='_blank';a.rel='noopener noreferrer';row.append(a);
    }
  };
})();
