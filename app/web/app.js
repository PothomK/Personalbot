'use strict';
const $ = id => document.getElementById(id);
let state, active, generation = 0, timer, noticeTimer;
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
async function api(name, args = {}) {
  const resp = await fetch('/api/'+name, {method:'POST', headers:{'Content-Type':'application/json','X-Personalbot':'1'}, body:JSON.stringify(args)});
  const data = await resp.json();
  if (!resp.ok) throw Error(data.error || '请求失败');
  return data.result;
}
async function select(id) {
  await api('select',{topic:id});
  document.querySelector('aside').hidden = true;
  $('question').value = '';
  await refresh(id);
}
async function preview(path,line) {
  const topic = active;
  const r = await api('preview',{topic,path,line});
  if (active !== topic) return;
  $('sourcePath').textContent = r.path+' · L'+line;
  $('source').replaceChildren(...r.lines.map((s,i) => element('span',String(r.start+i).padStart(4)+'  '+s,r.start+i===line?'line':'')));
  document.querySelector('aside').hidden = false;
  $('source').querySelector('.line')?.scrollIntoView({block:'nearest'});
}
function answer(turn) {
  const p = element('div','','msg');
  const valid = new Set(turn.evidence);
  for (const part of turn.answer.split(/(\[\[[^\]\n]+#L\d+\]\])/g)) {
    const m = /^\[\[(.+)#L(\d+)\]\]$/.exec(part);
    if (m && valid.has(m[1]+'#L'+m[2])) p.append(button(m[1]+':'+m[2],()=>preview(m[1],Number(m[2])),'cite'));
    else p.append(document.createTextNode(part));
  }
  return p;
}
function render() {
  const t = state.topics.find(v=>v.id===active);
  $('title').textContent=t.title;
  $('ordinary').hidden=!t.root;
  $('root').textContent=t.root || '普通话题 · 尚未关联项目';
  $('attach').textContent=t.root?'切换项目':'关联项目';
  const projects = new Map();
  for (const v of state.topics) if (v.root && !projects.has(v.root.toLowerCase())) projects.set(v.root.toLowerCase(),v);
  $('projects').replaceChildren(...Array.from(projects.values(),v=>{
    const b = button(v.root.split('\\').pop() || v.root,()=>select(v.id));
    b.title=v.root; return b;
  }));
  $('topics').replaceChildren(...state.topics.filter(v=>v.root?.toLowerCase()===t.root?.toLowerCase()).map(v=>button(v.title,()=>select(v.id),v.id===active?'active':'')));
  const chat=$('chat'), bottom=chat.scrollHeight-chat.scrollTop-chat.clientHeight<55;
  chat.replaceChildren();
  if (!state.turns.length) chat.append(element('p',t.root?'想先了解项目的哪一部分？':'从一个问题开始','empty'));
  for (const turn of state.turns) {
    chat.append(element('div',turn.question,'msg user'));
    for (const ev of turn.events) chat.append(element('div',({running:'执行中',done:'已完成',error:'失败'}[ev.status])+' · '+ev.tool+' '+(ev.path || '')+' '+(ev.detail || ''),'tool'));
    if (turn.status==='running') chat.append(element('p','等待模型回复…','tool'));
    if (turn.answer) chat.append(answer(turn));
    if (turn.detail) chat.append(element('p',turn.detail));
    if (turn.status==='error' && turn===state.turns.at(-1)) chat.append(button('重试',()=>send(true)));
  }
  $('composer').querySelector('button').disabled=state.turns.at(-1)?.status==='running';
  if (bottom) chat.scrollTop=chat.scrollHeight;
}
async function refresh(id) {
  const version=++generation;
  clearTimeout(timer);
  const s=await api('state',{topic:id});
  if (version!==generation) return;
  state=s; active=s.active; render();
  if (s.turns.at(-1)?.status==='running') timer=setTimeout(()=>refresh(active).catch(notice),300);
}
async function send(retry=false) {
  const topic=active;
  await api('chat',{topic,text:$('question').value,retry});
  if (active===topic) {
    $('question').value=''; await refresh(topic);
  }
}
function form(id,action) {
  $(id).onsubmit=e=>{e.preventDefault();action().catch(notice)};
}
form('composer',()=>send());
$('question').onkeydown=e=>{if(e.key==='Enter' && !e.shiftKey && !e.isComposing){e.preventDefault();$('composer').requestSubmit()}};
$('new').onclick=async()=>{try{await select(await api('new',{root:state.topics.find(v=>v.id===active).root}))}catch(e){notice(e)}};
$('ordinary').onclick=()=>api('new').then(select).catch(notice);
$('attach').onclick=()=>{$('path').value='';$('project').showModal()};
form('projectForm',async()=>{const id=await api('attach',{topic:active,root:$('path').value.trim()});$('project').close();await select(id)});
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
function openSettings() {
  const cfg=state.settings;
  $('provider').replaceChildren(...Object.keys(state.presets).map(name=>new Option(name,name)));
  $('provider').value=cfg.provider || 'OpenAI';
  $('provider').onchange=()=>{[$('base').value,$('model').value]=state.presets[$('provider').value];$('key').value=''};
  $('provider').onchange();
  if (cfg.base) {$('base').value=cfg.base;$('model').value=cfg.model}
  $('testResult').textContent='';renderPrefs();$('config').showModal();
}
$('settings').onclick=openSettings;
async function save(){
  await api('settings',{provider:$('provider').value,base:$('base').value,model:$('model').value,key:$('key').value});
  $('key').value='';await refresh(active);
}
form('configForm',async()=>{await save();$('config').close();notice('配置已保存')});
$('test').onclick=async()=>{
  if (!$('configForm').reportValidity()) return;
  $('test').disabled=true;
  try {await save();$('testResult').textContent='正在等待模型调用本机工具…';$('testResult').textContent=await api('test')}
  catch(e){$('testResult').textContent=e.message}
  finally{$('test').disabled=false}
};
$('quit').onclick=async()=>{try{await api('quit');document.body.replaceChildren(element('main','服务已退出。双击 Personalbot.exe 可继续使用。'))}catch(e){notice(e)}};
refresh().then(()=>{if (!state.settings.model) openSettings()}).catch(notice);

