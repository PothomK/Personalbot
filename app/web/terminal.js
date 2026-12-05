'use strict';
(() => {
  const inputs = new Map();
  const ctx = t => ({topic:t.id, epoch:t.epoch});
  let pending = false;
  let skipped = false;
  let attempts = 0;
  let lastResult = '';

  async function check() {
    if (pending) return;
    attempts++;
    lastResult = '';
    pending = true;
    paint();
    try {
      const result = await api('terminal_retry');
      state.sandbox = result;
      lastResult = result.state === 'passed' ? '已通过，可运行本地工具。' : '未通过。';
    } catch (error) {
      lastResult = '未取得检测结果。' + error.message;
    } finally {
      pending = false;
      paint();
    }
  }

  function renderChecks(sandbox, checking) {
    const box = $('sandboxChecks');
    const labels = {passed:'检查通过', failed:'检查未通过', unchecked:'尚未检查', checking:'正在检查…'};
    box.replaceChildren(element('h3', 'Windows 沙盒'),
      element('p', checking ? labels.checking : labels[sandbox.state]),
      element('p', '工具链 · ' + sandbox.tools));
    if (sandbox.reason) box.append(element('p', sandbox.reason));
    if (lastResult && !checking) box.append(element('p', lastResult));
      if (sandbox.setup_action === 'client') {
        box.append(button('打开 Windows 沙盒',async()=>{
          await api('terminal_open_client');
          notice('已请求打开 Windows 沙盒。请按系统提示操作，完成后关闭沙盒窗口并复检。');
        }));
      }
      if (sandbox.setup_action === 'client' || sandbox.setup_action === 'features') {
        box.append(button('打开 Windows 功能',()=>api('terminal_features')));
      }
    const retry = button(attempts || sandbox.state === 'failed' ? '复检' : '检查环境', check);
    retry.disabled = checking;
    box.append(retry);
  }

  function paint() {
    const status = $('terminalStatus');
    const sandbox = state.sandbox;
    const checking = pending || sandbox.state === 'checking';
    if (!$('localPanel').hidden) renderChecks(sandbox, checking);
    const failed = sandbox.state === 'failed';
    const offerSetup = sandbox.state === 'unchecked' && !sandbox.previously_verified && !skipped;
    status.hidden = state.topics.find(t=>t.id===active)?.archived || !(checking || failed || offerSetup || lastResult);
    status.replaceChildren();
    if (status.hidden) return;
    if (lastResult && !checking) status.append(element('strong','第 ' + attempts + ' 次检查' + lastResult + ' '));
    if (checking) {
      status.textContent='正在检查 Windows 沙盒，你可以继续聊天。';
    } else if (failed) {
      status.append(element('span',sandbox.reason), element('p','普通聊天仍可使用。'));
      status.append(button('检查沙盒设置', async () => showSettings('localPanel')));
    } else if (sandbox.state === 'passed') {
      status.append(button('关闭提示',async()=>{lastResult='';paint();}));
    } else {
      status.append(element('span','通过终端、CLI 或本地 MCP 修改文件需要 Windows 沙盒。普通聊天和工作区内已授权的文件编辑可直接使用。'),
        button('检查沙盒设置',async () => showSettings('localPanel')), button('先聊天',async()=>{skipped=true;paint();$('question').focus();}));
    }
  }

  window.renderTerminalStatus = paint;
  if (state) paint();
  window.terminalDownload = (row,ev,turn) => {
      const paths=ev.deliverables || [];
      const single=paths.length===1 ? paths[0] : null;
      row.append(button(single ? '下载 '+single : paths.length ? '下载 '+paths.length+' 个文件（ZIP）' : '下载本次产物 ZIP',async()=>{
        const bytes=Uint8Array.from(atob(await api('terminal_download',{topic:turn.topic,id:ev.artifact_id,path:single})),v=>v.charCodeAt(0));
        const url=URL.createObjectURL(new Blob([bytes],{type:single?'application/octet-stream':'application/zip'}));
        const link=element('a',''); link.download=single ? single.split('/').pop() : 'Personalbot-output-'+ev.artifact_id+'.zip';link.href=url;link.click();
        setTimeout(()=>URL.revokeObjectURL(url),30000);
      }));
  };
  window.terminalControls = (row,ev,turn,compact) => {
    const t=state.topics.find(v=>v.id===turn.topic);
    if (!t) return;
    if (ev.artifact_id) window.terminalDownload(row,ev,turn);
    if (!compact && ev.workspace) row.append(element('p',ev.workspace+' · '+(ev.network?'本次允许联网':'断网')+' · '+Math.max(0,Math.round((ev.ended || Date.now()/1000)-ev.started))+' 秒'));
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
      const port=element('input',''); port.type='number';port.min=1;port.max=65535;port.placeholder='服务端口';port.setAttribute('aria-label','沙盒服务端口');
      const preview=button('检测本机预览',async()=>{await api('terminal_preview',{...args,port:Number(port.value)}); await refresh(active);});
      controls.append(input,button('发送输入',write),button('停止任务',()=>api('terminal_stop',args)),port,preview);
      inputs.set(ev.run_id,controls);
      if (inputs.size>32) inputs.delete(inputs.keys().next().value);
    }
    if (compact && !ev.waiting) {
      const extra=element('details','');
      extra.append(element('summary','终端控制'),inputs.get(ev.run_id));
      row.append(extra);
    } else row.append(inputs.get(ev.run_id));
    if (ev.preview_url) {
      const a=element('a','打开本机静态预览（页面脚本已禁用）'); a.href=ev.preview_url; a.target='_blank';a.rel='noopener noreferrer';row.append(a);
    }
  };
})();
