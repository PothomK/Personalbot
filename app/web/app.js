'use strict';
const $ = id => document.getElementById(id);
const sending = new Set();
let state, active, generation = 0, timer, noticeTimer;
let selectionWrite = Promise.resolve();
let pendingSelection;
const textDrafts = new Map();
const draftPrefix = 'personalbot-text-draft:';
function storeDraft(topic, text) {
  if (topic == null) return;
  if (text) textDrafts.set(topic, text);
  else textDrafts.delete(topic);
  try {
    if (text) sessionStorage.setItem(draftPrefix + topic, text);
    else sessionStorage.removeItem(draftPrefix + topic);
  } catch {
    // In a full or restricted tab store the current page can still retain the draft.
  }
}
function readDraft(topic) {
  if (textDrafts.has(topic)) return textDrafts.get(topic);
  try { return sessionStorage.getItem(draftPrefix + topic) || ''; }
  catch { return ''; }
}
function element(tag, text, cls) {
  const e = document.createElement(tag);
  e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(label, action, cls) {
  const b = element('button', label, cls);
  b.type = 'button';
  b.onclick = () => action().catch(notice);
  return b;
}
function notice(err) {
  const n = $('notice');
  n.textContent = err.message || String(err);
  n.showPopover();
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => n.hidePopover(), 6000);
}
function lockBrowser(message) {
  let dialog = document.getElementById("browserLogin");
  if (!dialog) {
    dialog = document.createElement("dialog");
    dialog.id = "browserLogin";
    dialog.setAttribute("aria-labelledby","browserLoginTitle");
    const title = element("h2","打开 Personalbot 工作台");
    title.id = "browserLoginTitle";
    dialog.append(title,element("p",message));
    dialog.addEventListener("cancel",event=>event.preventDefault());
    document.body.append(dialog);
  }
  if (!dialog.open) dialog.showModal();
  return Error(message);
}
const browserSession = (async () => {
  const key = 'personalbot-ui-session';
  const ticket = new URLSearchParams(location.hash.slice(1)).get('open');
  if (!ticket) return sessionStorage.getItem(key) || '';
  // Remove the one-time launch fragment before navigation, errors, or page history updates.
  history.replaceState(null,'',location.pathname + location.search);
  const response = await fetch('/api/session', {method:'POST',
    headers:{'Content-Type':'application/json','X-Personalbot':'1'},
    body:JSON.stringify({ticket})});
  const data = await response.json();
  if (!response.ok) throw lockBrowser(data.error || '请重新双击 Personalbot。');
  // A new launcher session can belong to a different local profile.
  if (sessionStorage.getItem(key) !== data.result) {
    for (const name of Object.keys(sessionStorage)) {
      if (name.startsWith(draftPrefix)) sessionStorage.removeItem(name);
    }
  }
  sessionStorage.setItem(key, data.result);
  return data.result;
})();
async function api(name, args = {}) {
  const session = await browserSession;
  if (!session) throw lockBrowser('请双击 Personalbot.exe，使用启动器打开的页面。');
  const resp = await fetch('/api/'+name, {method:'POST', headers:{'Content-Type':'application/json','X-Personalbot':'1','X-Personalbot-Session':session}, body:JSON.stringify(args)});
  if (resp.status===403) {
    sessionStorage.removeItem('personalbot-ui-session');
    throw lockBrowser('本机会话已失效，请重新双击 Personalbot.exe。');
  }
  const data = await resp.json();
  if (!resp.ok) {
    if (name.startsWith('ext_') && state) void refresh(active).catch(notice);
    throw Error(data.error || '请求失败');
  }
  return data.result;
}
async function select(id) {
  // Persist fast successive clicks in order, then display the latest choice.
  const write = selectionWrite.catch(()=>{}).then(()=>api('select',{topic:id}));
  selectionWrite = write;
  pendingSelection = write;
  ++generation;
  try {
    await write;
    if (write !== pendingSelection) return;
    document.querySelector('aside').hidden = true;
    await refresh(id, write);
    if (write === pendingSelection && active === id) window.closeTopicNavigation?.();
  } catch (err) {
    if (write === pendingSelection) {
      pendingSelection = null;
      if (active != null) refresh(active).catch(notice);
    }
    throw err;
  } finally {
    if (write === pendingSelection) pendingSelection = null;
  }
}
async function preview(turn,path,line) {
  const topic = active;
  const r = await api('preview',{topic,turn,path,line});
  if (active !== topic) return;
  $('sourcePath').textContent = r.path+' · L'+line;
  $('source').replaceChildren(...r.lines.map((s,i) => element('span',String(r.start+i).padStart(4)+'  '+s,r.start+i===line?'line':'')));
  document.querySelector('aside').hidden = false;
  $('source').querySelector('.line')?.scrollIntoView({block:'nearest'});
}
function answer(turn) {
  const result = element('div', '', 'msg markdown-answer');
  const valid = new Set(turn.evidence);
  const source = turn.source_root;
  const moved = source && source !== state.topics.find(t => t.id === active)?.root;
  result.append(PersonalbotMarkdown.render(turn.answer, (path, line) => {
    if (!valid.has(path + '#L' + line)) return null;
    const label = path + ':' + line + (moved ? ' · 来自 ' + source : '');
    const link = button(label, () => preview(turn.id, path, Number(line)), 'cite');
    link.title = (source || '') + ' / ' + path;
    return link;
  }));
  return result;
}
const collapsed = new Set();
function workspaceName(path) { return state.workspace_names[path] || path.split(/[\\/]/).filter(Boolean).at(-1) || path; }
function openRename(kind, current, save) {
  const dialog=$('renameDialog'), input=$('renameInput');
  $('renameTitle').textContent='重命名'+kind;
  $('renameLabel').textContent=kind+'名称';
  input.value=current;
  input.setCustomValidity('');
  input.oninput=()=>input.setCustomValidity('');
  form('renameForm',async()=>{
    const title=input.value.trim();
    if (!title) {
      input.setCustomValidity('请输入'+kind+'名称。');
      input.reportValidity();
      return;
    }
    await save(title);
    dialog.close();
    await refresh(active);
  });
  dialog.showModal();
  input.select();
}
function confirmAction(label, detail, action) {
  const confirm=$('confirmDelete');
  $('deleteTitle').textContent=label+'？';
  $('deleteDetail').textContent=detail;
  confirm.textContent=label;
  confirm.disabled=false;
  $('deleteDialog').showModal();
  confirm.onclick=async()=>{
    confirm.disabled=true;
    try {
      await action();
      $('deleteDialog').close();
    } catch (err) { notice(err); }
    finally { confirm.disabled=false; }
  };
}
function openDelete(t) {
  confirmAction('删除话题','「' + t.title + '」及其聊天记录将被永久删除。',async()=>{
      const next = await api('delete_topic',{topic:t.id,epoch:t.epoch});
      storeDraft(t.id, '');
      if (active === t.id) $('question').value = '';
      if (active === t.id) await select(next);
      else await refresh(active);
      notice('话题已删除');
  });
}
async function archive(t) {
  const next = await api('archive',{topic:t.id,archived:!t.archived,epoch:t.epoch});
  if (active===t.id || t.archived) await select(next);
  else await refresh(active);
}
function showActionMenu(ev, label, actions) {
  ev.preventDefault();
  const menu=$('topicMenu');
  menu.setAttribute('aria-label',label);
  menu.replaceChildren(...actions.map(([label,fn])=>button(label,async()=>{ menu.hidePopover(); await fn(); })));
  menu.showPopover();
  const rect = ev.currentTarget.getBoundingClientRect();
  const x = ev.type==='contextmenu' && ev.clientX ? ev.clientX : rect.left;
  const y = ev.type==='contextmenu' && ev.clientY ? ev.clientY : rect.bottom;
  menu.style.left = Math.max(4,Math.min(x,innerWidth-menu.offsetWidth-4))+'px';
  menu.style.top = Math.max(4,Math.min(y,innerHeight-menu.offsetHeight-4))+'px';
  menu.firstChild.focus();
}
function topicMenu(t,ev) {
  const actions=[
    ['重命名',()=>openRename('对话',t.title,title=>api('rename_topic',{topic:t.id,title,previous_title:t.title}))],
    [t.archived?'恢复':'归档',()=>archive(t)],
    ['删除',()=>openDelete(t)]
  ];
  if (!t.archived) actions.push(['移至其他工作区',()=>chooseWorkspace(t,true)]);
  showActionMenu(ev,'对话操作',actions);
}
function workspaceMenu(root,ev) {
  const name=workspaceName(root);
  function confirmWorkspace(remove) {
    const topics=state.topics.filter(t=>t.root===root && (remove || !t.archived))
      .map(t=>t.id).sort((a,b)=>a-b);
    const detail=remove
      ? '将永久删除「'+name+'」下全部 '+topics.length+' 条对话（含已归档）及其聊天记录。磁盘上的项目文件会保留。'
      : '将归档「'+name+'」下的 '+topics.length+' 条对话。你可以在设置中逐条恢复。';
    confirmAction(remove?'删除工作区':'归档工作区',detail,async()=>{
      const next=await api(remove?'delete_workspace':'archive_workspace',{root,topics});
      if (remove) topics.forEach(id=>{storeDraft(id,''); AttachmentUI.clear(id);});
      collapsed.delete(root);
      if (topics.includes(active)) await select(next);
      else await refresh(active);
    });
  }
  showActionMenu(ev,'工作区操作',[
    ['重命名',()=>openRename('工作区',name,title=>api('rename_workspace',{root,title}))],
    ['归档',()=>confirmWorkspace(false)],
    ['删除',()=>confirmWorkspace(true)]
  ]);
}
function topicRow(t) {
  const row=element('div','','topic-row');
  row.dataset.topic=t.id;
  const open=button(t.title,()=>select(t.id),t.id===active?'active':'');
  open.title=t.title;
  if (t.id===active) open.setAttribute('aria-current','page');
  open.oncontextmenu=e=>topicMenu(t,e);
  open.onkeydown=e=>{if(e.key==='ContextMenu' || (e.shiftKey && e.key==='F10')) topicMenu(t,e)};
  const more=element('button','⋯','more');
  more.type='button';
  more.setAttribute('aria-label','对话操作「'+t.title+'」');
  more.onclick=e=>topicMenu(t,e);
  row.append(open,more);
  return row;
}
function renderSidebar() {
  const groups=new Map(), independent=[], archived=[];
  for (const t of state.topics) {
    if (t.archived) {archived.push(t);continue}
    if (!t.root) {independent.push(t);continue}
    const key=t.root;
    if (!groups.has(key)) groups.set(key,[]);
    groups.get(key).push(t);
  }
  $('projectSection').hidden=!groups.size;
  $('independentSection').hidden=!independent.length;
  $('archiveSection').hidden=!archived.length;
  if (archived.some(t=>t.id===active)) $('archiveSection').open=true;
  $('topics').replaceChildren(...independent.map(topicRow));
  $('archives').replaceChildren(...archived.map(topicRow));
  const duplicates=new Map();
  for (const group of groups.values()) {
    const label=workspaceName(group[0].root).toLowerCase();
    duplicates.set(label,(duplicates.get(label)||0)+1);
  }
  $('projects').replaceChildren(...Array.from(groups,([key,group])=>{
    const box=element('div','','workspace'), heading=element('div','','group-heading');
    const root=group[0].root, name=workspaceName(root);
    const rows=element('div','','workspace-topics');
    rows.id='workspace-topics-'+group[0].id;
    const icon=element('span','','fold-icon');
    icon.setAttribute('aria-hidden','true');
    const toggle=button('',async()=>{
      if(collapsed.has(key)) collapsed.delete(key); else collapsed.add(key);
      renderFold();
    },'group-toggle');
    toggle.title=root;
    toggle.oncontextmenu=e=>workspaceMenu(root,e);
    toggle.onkeydown=e=>{if(e.key==='ContextMenu' || (e.shiftKey && e.key==='F10')) workspaceMenu(root,e)};
    toggle.setAttribute('aria-controls',rows.id);
    toggle.append(icon,element('span',name,'group-name'));
    function renderFold() {
      const expanded=!collapsed.has(key);
      icon.textContent=expanded?'▾':'▸';
      toggle.setAttribute('aria-expanded',String(expanded));
      rows.replaceChildren(...(expanded?group.map(topicRow):[]));
    }
    renderFold();
    const add=button('＋',async()=>{
      collapsed.delete(key);
      await select(await api('new',{root}));
      $('question').focus();
    },'group-add');
    add.setAttribute('aria-label','在「'+name+'」中新建对话');
    heading.append(toggle,add);
    box.append(heading);
    if (duplicates.get(name.toLowerCase())>1) box.append(element('div',root,'group-path'));
    box.append(rows);
    return box;
  }));
}
// Only the final turn can be retried or gain output. Earlier turns stay in the DOM.
let chatScope, completedCount = 0, completedId, lastTurnView, sidebarKey;
function updateTurn(view, turn, topic, last) {
  const old = view.rows;
  view.rows = new Map();
  let anchor = view.start;
  function part(key, signature, draw) {
    let block = old.get(key);
    old.delete(key);
    if (!block || block.signature !== signature) {
      const fragment = document.createDocumentFragment();
      draw(fragment);
      const nodes = Array.from(fragment.childNodes);
      anchor.after(fragment);
      block?.nodes.forEach(node => node.remove());
      block = {signature, nodes};
    }
    if (block.nodes.length) anchor = block.nodes.at(-1);
    view.rows.set(key, block);
  }
  part('question', turn.question, box => box.append(element('div',turn.question,'msg user')));
  if (turn.attachments?.length) {
    part('attachments', JSON.stringify(turn.attachments), box => AttachmentUI.links(box,turn,topic.id));
  }
  const activity = turn.events.filter(ev=>!ev.direct && (ev.tool==='run_terminal' || ev.tool.startsWith('cli_') ||
    ['edit_files','read_file','search_text','list_directory'].includes(ev.tool)));
  if (activity.length) {
    part('activity',JSON.stringify([activity,turn.status]),box=>window.operations.activity(activity,turn,box,view));
  }
  turn.events.forEach((ev,index) => {
    const running = turn.status === 'running';
    const elapsed = running && ev.workspace && !ev.ended ? Math.round(Date.now()/1000 - ev.started) : null;
    const signature = JSON.stringify([ev, (ev.card || ev.direct || ev.run_id) ? running : null, elapsed]);
    if (activity.includes(ev)) {
      const activeControls=running && ev.run_id && !ev.ended && ev.status==='running';
      const failed=ev.status==='error' || (Number.isInteger(ev.exit_code) && ev.exit_code!==0);
      const recovered=failed && turn.events.slice(index+1).some(next=>next.tool===ev.tool &&
        (ev.path || ev.command) && (next.path || next.command)===(ev.path || ev.command) &&
        next.status==='done' && !next.exit_code);
      part(index,signature+recovered,box=>{
        if ((ev.card && running) || activeControls) window.operations.render(ev,turn,box,true);
        else if (failed && !recovered) box.append(element('p',window.operations.failure(ev),'tool'));
        window.operations.fileResult(ev,box);
        if(ev.artifact_id && (ev.deliverables?.length || !turn.source_root)) window.terminalDownload(box,ev,turn);
      });
      return;
    }
    part(index, signature, box => {
      if (window.operations) {
        window.operations.render(ev,turn,box,!!ev.card && !ev.direct);
        window.renderWebSources?.(box,ev);
      } else {
        const label = {running:'执行中',done:'已完成',error:'失败'}[ev.status];
        box.append(element('div',label+' · '+ev.tool+' '+(ev.path || '')+' '+(ev.detail || ''),'tool'));
      }
    });
  });
  if (turn.status==='running' && !turn.events.some(ev=>['running','approval'].includes(ev.status)) && (turn.origin==='channel' || !turn.question.startsWith('!'))) {
    part('waiting', true, box => box.append(element('p','等待模型回复…','tool')));
  }
  if (turn.answer) {
    part('answer', JSON.stringify([turn.answer, turn.evidence, turn.source_root]), box => box.append(answer(turn)));
  }
  if (turn.detail) part('detail', turn.detail, box => box.append(element('p',turn.detail)));
  if (last && turn.origin!=='channel' && !topic.archived && turn.status==='error' && topic.root===turn.source_root
      && !turn.events.some(ev=>ev.effect)) {
    part('retry', true, box => box.append(button('重试',()=>send(true))));
  }
  for (const block of old.values()) block.nodes.forEach(node => node.remove());
}
function renderHistory(topic, chat) {
  const turns = state.turns;
  const scope = JSON.stringify([topic.id,topic.root,topic.archived]);
  if (scope !== chatScope || (completedCount && turns[completedCount-1]?.id !== completedId)
      || (lastTurnView && turns[completedCount]?.id !== lastTurnView.id)) {
    chat.replaceChildren();
    chatScope = scope;
    completedCount = 0;
    lastTurnView = null;
  }
  if (!turns.length) {
    if (!chat.firstChild) chat.append(element('p',topic.root?'想先了解项目的哪一部分？':'从一个问题开始','empty'));
    return;
  }
  if (chat.firstElementChild?.classList.contains('empty')) chat.firstElementChild.remove();
  for (let i = completedCount; i < turns.length; i++) {
    const turn = turns[i], last = i === turns.length-1;
    if (!lastTurnView) {
      const start = document.createComment('turn ' + turn.id);
      chat.append(start);
      lastTurnView = {id:turn.id, start, rows:new Map()};
    }
    updateTurn(lastTurnView, turn, topic, last);
    if (!last) {
      completedCount = i + 1;
      completedId = turn.id;
      lastTurnView = null;
    }
  }
}
function render() {
  const t = state.topics.find(v=>v.id===active);
  $('title').textContent=t.title;
  $('workspaceCrumb').hidden=!t.root;
  $('workspaceCrumb').textContent=t.root ? workspaceName(t.root) : '';
  $('root').textContent=t.root || '独立对话';
  const access = $('access');
  access.hidden=!!t.archived;
  access.setAttribute('aria-label',t.root ? '当前对话工作区权限' : '独立对话文件权限');
  access.options[0].setAttribute('aria-description',t.root ? '修改工作区文件前逐次确认' : '保存到此话题前逐次确认');
  access.options[1].setAttribute('aria-description',t.root ? '普通文件改动自动应用，高风险操作单独确认' : '自动保存到此话题，文件可下载');
  window.renderTerminalStatus?.(t);
  $('access').value=t.access;
  $('restore').hidden=!t.archived;
  $('restore').onclick=()=>archive(t).catch(notice);
  $('composer').hidden=!!t.archived;
  $('pendingFiles').hidden=!!t.archived;
  const nextSidebarKey = JSON.stringify([active,state.topics,state.workspace_names]);
  if (sidebarKey !== nextSidebarKey) {
    renderSidebar();
    if (!$('archivedChats').hidden) renderArchivedChats();
    sidebarKey = nextSidebarKey;
  }
  const chat=$('chat'), bottom=chat.scrollHeight-chat.scrollTop-chat.clientHeight<55;
  const focusedControl = chat.contains(document.activeElement) ? document.activeElement : null;
  renderHistory(t, chat);
  AttachmentUI.render(active,state.settings);
  if (focusedControl?.isConnected && document.activeElement!==focusedControl) focusedControl.focus({preventScroll:true});
  composerState();
  if (bottom) chat.scrollTop=chat.scrollHeight;
}
async function refresh(id, selection) {
  if (pendingSelection && selection !== pendingSelection) return;
  const version=++generation;
  clearTimeout(timer);
  const s=await api('state',{topic:id});
  if (version!==generation) return;
  if (s.active !== active) {
    $('question').value = readDraft(s.active);
    $('directNet').checked = false;
  } else if (state.topics.find(t=>t.id===active)?.root !== s.topics.find(t=>t.id===active)?.root) {
    $('directNet').checked = false;
  }
  const changed = JSON.stringify(state)!==JSON.stringify(s);
  state=s; active=s.active; if(changed || selection || !s.channels_active || s.turns.at(-1)?.status==="running") render();
  if (s.turns.at(-1)?.status==='running') timer=setTimeout(()=>refresh(active).catch(notice),300);
  else if(s.channels_active) timer=setTimeout(()=>refresh(active).catch(notice),2500);
}
async function send(retry=false, generatedText) {
  const topic=active;
  if (!state || sending.has(topic) || state.turns.at(-1)?.status==='running') return;
  const epoch=state.topics.find(t=>t.id===topic).epoch;
  const fromComposer=!retry && generatedText === undefined;
  const text=generatedText ?? $('question').value;
  const direct_network=fromComposer && text.trimStart().startsWith('!') && $('directNet').checked;
  if (fromComposer) storeDraft(topic, text);
  sending.add(topic);
  composerState();
  setAddMenu(false);
  try {
    const files=fromComposer ? await AttachmentUI.prepare(topic,state.settings) : [];
    await api('chat',{topic,epoch,text,retry,files,direct_network});
    if (fromComposer) {
      AttachmentUI.clear(topic);
      if (readDraft(topic) === text) {
        storeDraft(topic, '');
        if (active === topic && $('question').value === text) {
          $('question').value='';
          $('directNet').checked=false;
        }
      }
    }
    if (active===topic) await refresh(topic);
  } finally {
    sending.delete(topic);
    composerState();
  }
}
window.analyzeTerminal = async function(turn) {
  if (turn.topic!==active) return;
  const run = turn.events.find(ev=>ev.tool==='run_terminal' && ev.direct);
  if (!run) return;
  const prompt = '请分析以下命令的结果。\n'+turn.question.slice(1)+'\n退出码 '+(run.exit_code??'未知')+'\n'+(run.output || run.detail || '').slice(-3000);
  await send(false, prompt);
};
function composerState() {
  const busy=sending.has(active);
  const direct=$('question').value.trimStart().startsWith('!') && !$('composer').hidden;
  $('directNetOption').hidden=!direct;
  if (!direct) $('directNet').checked=false;
  $('question').readOnly=busy;
  $('plus').disabled=busy;
  $('pendingFiles').inert=busy;
  $('send').disabled=busy || state.turns.at(-1)?.status==='running';
}
function form(id,action) {
  $(id).onsubmit=e=>{e.preventDefault();action().catch(notice)};
}
form('composer',()=>send());
$('question').addEventListener('input',()=>{
  storeDraft(active, $('question').value);
  if (state) composerState();
});
// Textareas match :focus-visible even after a click. Track Tab navigation so
// mouse/touch actions that focus the editor indirectly also keep it neutral.
document.addEventListener('keydown', event => {
  if (event.key === 'Tab') $('question').classList.add('keyboard-focus');
}, true);
document.addEventListener('pointerdown', () => $('question').classList.remove('keyboard-focus'), true);
$('question').onkeydown=e=>{if(e.key==='Enter' && !e.shiftKey && !e.isComposing){e.preventDefault();$('composer').requestSubmit()}};

// Filter the @ picker using the same workspace grants as the conversation.
(() => {
  const input = $('question');
  const menu = element('div', '', 'app-mentions');
  menu.id = 'appMentions';
  menu.hidden = true;
  menu.setAttribute('role', 'listbox');
  menu.setAttribute('aria-label', '当前工作区可用的应用');
  input.setAttribute('aria-controls', menu.id);
  input.setAttribute('aria-autocomplete', 'list');
  $('composer').append(menu);
  let selected = 0, version = 0;
  let source, context;
  function close() {
    version++;
    menu.hidden = true;
    input.removeAttribute('aria-activedescendant');
  }
  function highlight() {
    Array.from(menu.children).forEach((option,i) => option.setAttribute('aria-selected', String(i === selected)));
    const option = menu.children[selected];
    if (option) {
      input.setAttribute('aria-activedescendant', option.id);
      option.scrollIntoView({block:'nearest'});
    }
  }
  async function update() {
    const prefix = input.value.slice(0,input.selectionStart);
    const match = prefix.match(/(?:^|\s)([@$])([\p{L}\p{N}_.-]*)$/u);
    if (!match || !state || !active || !input.matches(':focus') || input.readOnly) return close();
    const topic = state.topics.find(t => t.id === active);
    if (!topic || topic.archived) return close();
    const request = ++version;
    const marker = match[1];
    const key = JSON.stringify([topic.id,topic.epoch,marker]);
    if (context !== key || !source) {
      context = key;
      const choices = marker === '$'
        ? api('skills_list',{topic:topic.id}).then(items => items.filter(item => item.enabled))
        : api('ext_state',{topic:topic.id}).then(state => state.items.filter(item => item.type !== 'cli' && item.enabled &&
          item.checked && Object.values(item.policies).some(mode => mode !== 'off')));
      source = choices.catch(error => {
        if (key === context) source = null;
        throw error;
      });
    }
    const result = await source;
    if (request !== version || topic.id !== active || topic.epoch !== state.topics.find(t => t.id === active)?.epoch) return;
    const items = result.filter(item => item.name.toLowerCase().includes(match[2].toLowerCase()));
    if (!items.length) return close();
    menu.replaceChildren(...items.map((item,i) => {
      const option = element('button',marker+item.name+' · '+(marker === '$' ? 'Skill' : 'MCP'));
      option.type='button'; option.tabIndex=-1; option.id='appOption'+i;
      option.setAttribute('role','option');
      option.onpointerdown = e => e.preventDefault();
      option.onclick = () => {
        input.setRangeText(marker+item.name+' ', prefix.length-match[2].length-1, prefix.length, 'end');
        close(); input.focus(); input.dispatchEvent(new Event('input'));
      };
      return option;
    }));
    menu.hidden=false; selected=0; highlight();
  }
  input.addEventListener('input', () => update().catch(() => close()));
  input.addEventListener('blur', close);
  input.addEventListener('keydown', e => {
    if (menu.hidden || e.isComposing) return;
    if (!['ArrowDown','ArrowUp','Enter','Tab','Escape'].includes(e.key)) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (e.key === 'Escape') close();
    else if (['Enter','Tab'].includes(e.key)) menu.children[selected]?.click();
    else {
      selected = (selected + (e.key === 'ArrowUp' ? -1 : 1) + menu.children.length) % menu.children.length;
      highlight();
    }
  }, true);
  window.addEventListener('personalbot-extensions-changed', () => { source=null; close(); });
})();
$('new').onclick=()=>api('new').then(select).then(()=>$('question').focus()).catch(notice);
function setAddMenu(open) {
  $('addMenu').hidden=!open;
  $('plus').setAttribute('aria-expanded',String(open));
}
$('plus').onclick=()=>setAddMenu($('addMenu').hidden);
document.addEventListener('click',e=>{if(!e.target.closest('.add-control')) setAddMenu(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape') setAddMenu(false)});
$('addFile').onclick=()=>{setAddMenu(false);AttachmentUI.choose()};
$('chooseWorkspace').onclick=()=>{setAddMenu(false);chooseWorkspace(state.topics.find(t=>t.id===active))};
function chooseWorkspace(t,transfer=false) {
  const dialog=$('project');
  $('projectTitle').textContent=transfer?'移至其他工作区':'选择工作区';
  async function apply(root) {
    if (!root || !dialog.open) return;
    dialog.close();
    if (root===t.root) return;
    async function change() {
      const id=await api(t.root || transfer?'move':'attach',{topic:t.id,root,epoch:t.epoch});
      collapsed.delete(root);
      document.querySelector('aside').hidden=true;
      if (active===t.id) await refresh(id);
      else await refresh(active);
    }
    if (!t.root && !transfer) return change();
    $('transferDetail').textContent='「'+t.title+'」的历史与附件将保留。后续文件操作使用 '+root+'，权限恢复为「请求批准」，原工作区的待审批操作失效。';
    $('transfer').showModal();
    $('confirmTransfer').onclick=()=>{ $('transfer').close(); change().catch(notice); };
  }
  const roots=new Set();
  for(const v of state.topics) if(v.root && v.root!==t.root) roots.add(v.root);
  $('recentWorkspaces').replaceChildren(...Array.from(roots.values(),root=>button(root,()=>apply(root))));
  $('browse').disabled=false;
  $('browse').onclick=async()=>{
    $('browse').disabled=true;
    try {await apply(await api('pick_workspace'))}
    catch(err){notice(err)}
    finally {$('browse').disabled=false}
  };
  dialog.showModal();
}
$('access').onchange=async()=>{
  const t=state.topics.find(v=>v.id===active);
  $('access').disabled=true;
  try {await api('access',{topic:t.id,access:$('access').value,epoch:t.epoch});await refresh(active)}
  catch(err){$('access').value=t.access;notice(err)}
  finally {$('access').disabled=false}
};
$('closeSource').onclick=()=>document.querySelector('aside').hidden=true;
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
function renderPrefs() {
  const box=$('prefs');box.replaceChildren();
  if (!state.prefs.length) box.append(element('p','尚未保存偏好。聊天时输入「请记住：……」即可添加。'));
  for (const pref of state.prefs) {
    const row=element('div','','pref'), field=element('input','');
    field.value=pref.text;field.setAttribute('aria-label','全局偏好');
    async function edit(remove) {
      await api('preference',{id:pref.id,text:field.value,delete:remove});
      await refresh(active);renderPrefs();
    }
    row.append(field,button('保存',()=>edit(false)),button('删除',()=>edit(true)));box.append(row);
  }
}
function loadModelSettings() {
  const cfg=state.settings;
  $('provider').replaceChildren(...Object.keys(state.presets).map(name=>new Option(name,name)));
  $('provider').value=cfg.provider || 'OpenAI';
  $('model').oninput=()=>{ $('vision').checked=AttachmentUI.vision({provider:$('provider').value,model:$('model').value}); };
  $('provider').onchange=()=>{[$('base').value,$('model').value]=state.presets[$('provider').value];$('key').value='';$('vision').checked=AttachmentUI.vision({provider:$('provider').value,model:$('model').value})};
  $('provider').onchange();
  if (cfg.base) {$('base').value=cfg.base;$('model').value=cfg.model}
  if (cfg.model) $('vision').checked=AttachmentUI.vision(cfg);
  $('testResult').textContent='';
}
async function saveModel(testConnection) {
  const form = $('configForm');
  if (!form.reportValidity() || form.ariaBusy === 'true') return;
  const controls = [...form.elements].filter(control => control.tagName !== 'OUTPUT');
  form.ariaBusy = 'true';
  controls.forEach(control => control.disabled = true);
  let saved = false;
  try {
    await api('settings', {provider:$('provider').value, base:$('base').value, model:$('model').value,
      vision:$('vision').checked, key:$('key').value});
    saved = true;
    $('key').value = '';
    await refresh(active);
    $('testResult').textContent = testConnection ? '已保存，正在测试工具调用…' : '已保存，尚未测试。';
    if (testConnection) $('testResult').textContent = await api('test');
  } catch (error) {
    $('testResult').textContent = (saved ? '配置已保存。' : '') + error.message;
  } finally {
    form.ariaBusy = 'false';
    controls.forEach(control => control.disabled = false);
  }
}
form('configForm', () => saveModel(false));
$('test').onclick = () => saveModel(true);
$('configForm').addEventListener('input', () => { $('testResult').textContent = ''; });
$('quit').onclick=async()=>{try{await api('quit');document.body.replaceChildren(element('main','服务已退出。双击 Personalbot.exe 可继续使用。'))}catch(e){notice(e)}};
