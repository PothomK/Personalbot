'use strict';

const settingsButtons = [...document.querySelectorAll('.settings-nav [data-panel]')];
const chatSurfaces = document.querySelectorAll('body > nav, body > main, body > aside, #sidebarWidth, #sourceWidth');
let settingsSection = null;
let rememberedSection = null;
let rememberWrite = Promise.resolve();

let profileRequest=0;
const profileFilter=$('profileFilter');
function filterProfiles() {
  const terms=profileFilter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  let count=0;
  for (const row of $('profileList').children) {
    row.hidden=!terms.every(term=>row.dataset.search.includes(term));
    if (!row.hidden) count++;
  }
  $('profileStatus').textContent=count?'':'没有匹配的连接';
}
profileFilter.oninput=filterProfiles;
profileFilter.onkeydown=event=>{
  if (event.isComposing) return;
  if (event.key==='Escape' && profileFilter.value) {
    event.preventDefault();
    profileFilter.value='';
    filterProfiles();
  } else if (event.key==='ArrowDown' || event.key==='Enter') {
    event.preventDefault();
    $('profileList').querySelector('.model-entry:not([hidden]) .load-profile')?.focus();
  }
};
async function listModelProfiles(reload=false) {
  const request=++profileRequest;
  const list=$('profileList');
  const editor=await api('model_profiles',{editor:true});
  if (request!==profileRequest || settingsSection!=='config') return;
  const {profiles,editor_revision}=editor;
  if (reload) loadModelSettings(editor.config,editor_revision);
  const topicsById=new Map(state.topics.map(t=>[t.id,t]));
  $('profilePanel').hidden=!profiles.length;
  if (!profiles.length) profileFilter.value='';
  profileFilter.hidden=profiles.length<4 && !profileFilter.value;
  list.replaceChildren(...profiles.map(({id,config,topics,revision})=>{
    const row=element('div','','model-entry'),info=element('div','');
    const details=modelDetails(config);
    info.append(element('strong',config.model),element('small',details),element('small',config.base));
    row.dataset.search=[config.model,details,config.base].join(' ').toLowerCase();
    if (topics.length) {
      const usage=element('details','','profile-usage'),items=element('div','');
      usage.append(element('summary',topics.length+' 个对话使用此模型'),items);
      let start=0;
      function append(moveFocus) {
        const page=topics.slice(start,start+30);
        const buttons=page.map(tid=>{
          const t=topicsById.get(tid);
          return button((t?.archived?'已归档 · ':'')+(t?.title || '对话 #'+tid),async()=>{
            await select(tid);
            if (active===tid) {closeSettings();$('title').focus();}
          });
        });
        start+=page.length;items.append(...buttons);
        if (moveFocus) buttons[0]?.focus();
        if (start<topics.length) {
          const more=button('更多对话',async()=>{more.remove();append(true);});
          items.append(more);
        }
      }
      usage.ontoggle=()=>{if (usage.open && !start) append(false);};
      info.append(usage);
    }
    const result=element('output','');
    result.setAttribute('role','status');info.append(result);
    const test=button('测试连接',async()=>{
      test.disabled=true;result.textContent='正在测试工具调用…';
      try {result.textContent=await api('test',{profile:id,revision,editor_revision});}
      catch(error) {result.textContent=error.message;}
      finally {test.disabled=false;}
    });
    const load=button('载入表单',async()=>{
      if ($('configForm').ariaBusy==='true') return;
      loadModelSettings(config,editor_revision);$('model').focus();
    },'load-profile');
    const remove=button('移除',async()=>{
      if ($('configForm').ariaBusy==='true') return;
      remove.disabled=true;
      try {
        const deleted=await api('delete_model_profile',{profile:id,revision,editor_revision});
        if (modelEditorRevision===editor_revision) modelEditorRevision=deleted.editor_revision;
        await listModelProfiles();
        if (!$('profilePanel').hidden) (profileFilter.hidden?list.querySelector('.load-profile'):profileFilter)?.focus();
        else $('saveProfile').focus();
      } catch(error) {
        result.textContent=error.message;
      } finally {remove.disabled=false;}
    });
    row.append(info,load,test,remove);
    return row;
  }));
  filterProfiles();
}
let modelRequest=0;
const modelPicker=$('modelPicker'),modelFilter=$('modelFilter'),modelChoices=$('modelChoices');
modelPicker.addEventListener('close',()=>{
  if (modelPicker.open) return;
  ++modelRequest;
  window.syncModelPicker=null;
  $('topicEffort').onchange=modelFilter.oninput=null;
  modelChoices.replaceChildren();
  modelFilter.value='';
});
modelPicker.addEventListener('keydown',event=>{
  if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key==='Escape' && modelFilter.value) {
    event.preventDefault();
    modelFilter.value='';
    modelFilter.oninput();
    modelFilter.focus();
    return;
  }
  const filtering=event.target===modelFilter;
  if (!filtering && !modelChoices.contains(event.target)) return;
  const rows=[...modelChoices.querySelectorAll('button:not([hidden]):enabled')];
  if (filtering && event.key==='Enter') {
    event.preventDefault();
    if (rows.length===1) rows[0].click();
    else rows[0]?.focus();
    return;
  }
  if (!['ArrowDown','ArrowUp','Home','End'].includes(event.key) || filtering && ['Home','End'].includes(event.key)) return;
  event.preventDefault();
  if (!rows.length) return;
  const pos=rows.indexOf(event.target);
  if (event.key==='Home') rows[0].focus();
  else if (event.key==='End' || filtering && event.key==='ArrowUp') rows.at(-1).focus();
  else if (event.key==='ArrowUp' && !pos && !modelFilter.hidden) modelFilter.focus();
  else rows[(pos+(event.key==='ArrowDown'?1:-1)+rows.length)%rows.length].focus();
});
function modelDetails(config) {
  if (!config.model) return '请先在模型连接中保存默认配置。';
  const labels=[config.provider,'预算 '+(config.chat_budget || 32000).toLocaleString()+' 字节'];
  if (AttachmentUI.vision(config)) labels.push('图片');
  if (config.stream) labels.push('流式');
  if (config.reasoning_effort) labels.push('推理 '+config.reasoning_effort);
  if (config.call_limit) labels.push('每轮最多 '+config.call_limit+' 次');
  return labels.join(' · ');
}
async function openModelPicker(query='') {
  if (modelPicker.open) return;
  setAddMenu(false);
  const topic=active,epoch=state.topics.find(t=>t.id===topic).epoch;
  const {stamp:previous,profile:selected,effort_choice:prior}=state.connection;
  const request=++modelRequest;
  const effort=$('topicEffort'),label=$('topicEffortLabel'),status=$('modelStatus');
  const current=()=>modelPicker.open && active===topic && request===modelRequest;
  const changed=()=>state.connection.stamp!==previous || state.connection.profile!==selected || state.connection.effort_choice!==prior;
  label.hidden=modelFilter.hidden=true;
  modelFilter.value='';
  modelChoices.replaceChildren();
  status.textContent='读取中…';
  modelPicker.showModal();
  try {
    const picker=await api('model_profiles',{topic,epoch,picker:true});
    if (!current()) return;
    if (changed() || picker.profile!==selected || picker.stamp!==previous || picker.choice!==prior) {
      status.textContent='对话模型已变化，请重新打开选择器。';
      await refresh(topic);
      return;
    }
    const base=picker.entries.find(entry=>entry.id===selected)?.config;
    let saving=false,failure='';
    const rows=[];
    async function save(action,args) {
      if (!current() || saving || changed()) return;
      saving=true;
      failure='';
      update();
      try {
        await api(action,{topic,epoch,previous,picker_revision:picker.revision,...args});
        const restore=current();
        if (restore) modelPicker.close();
        if (active===topic) await refresh(topic);
        if (restore && active===topic && !document.querySelector('dialog[open]') && $('settingsPage').hidden) {
          (action==='set_topic_effort' && $('topicModel').getClientRects().length ? $('topicModel') : $('question')).focus();
        }
      } catch(error) {
        if (!current()) return;
        saving=false;
        failure=error.message;
        effort.value=prior ?? 'inherit';
        update();
        if (active===topic) await refresh(topic);
      }
    }
    if (base?.model) {
      effort.replaceChildren(new Option('沿用连接 · '+(base.reasoning_effort || '服务商默认'),'inherit'),
        ...Array.from($('reasoningEffort').options,o=>o.cloneNode(true)));
      effort.value=prior ?? 'inherit';
      effort.onchange=()=>save('set_topic_effort',{prior_choice:prior,choice:effort.value==='inherit'?null:effort.value}).catch(notice);
    }
    for (const {id,config,revision} of picker.entries) {
      const selectedHere=id===selected;
      const item=button('',async()=>{
        if (selectedHere) {modelPicker.close();$('question').focus();return;}
        await save('select_model',{profile:id,target_revision:revision});
      });
      const effective=selectedHere ? state.connection.config : config;
      item.append(element('strong',(id===null?'跟随默认模型 · ':'')+(config.model || '尚未配置')),
        element('small',modelDetails(effective)));
      if (config.base) item.append(element('small',config.base,'model-address'));
      item.setAttribute('aria-pressed',String(selectedHere));
      const text=[...item.children].map(node=>node.textContent).join(' ').toLowerCase();
      rows.push({item,text,configured:!!config.model});
      modelChoices.append(item);
    }
    function update() {
      if (!current()) return;
      const busy=state.turns.at(-1)?.status==='running';
      const stale=changed();
      const terms=modelFilter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      let count=0;
      for (const {item,text,configured} of rows) {
        item.hidden=!terms.every(term=>text.includes(term));
        item.disabled=!configured || busy || saving || stale;
        if (!item.hidden) count++;
      }
      label.hidden=!base?.model || !!terms.length;
      effort.disabled=busy || saving || stale;
      status.textContent=failure || (stale?'对话模型已变化，请重新打开选择器。':saving?'正在保存…':busy?'本轮结束后可以切换模型。':
        !count?'没有匹配的模型连接。':terms.length?'找到 '+count+' 个连接。':'');
    }
    window.syncModelPicker=update;
    modelFilter.hidden=rows.length<4 && !query;
    modelFilter.value=query;
    modelFilter.oninput=()=>{failure='';update();modelChoices.scrollTop=0;};
    update();
    if (!modelFilter.hidden) modelFilter.focus();
    else modelChoices.querySelector('[aria-pressed=true]:enabled')?.focus();
  } catch(error) {if (current()) status.textContent=error.message;}
}
$('chooseModel').onclick=() => openModelPicker();
$('manageModels').onclick=()=>{modelPicker.close();showSettings('config');};
$('topicModel').onclick=() => openModelPicker();

const readingFields={prose:$('proseSize'),code:$('codeSize')};
for (const [field,options] of Object.entries({prose:[14,15,16,18,20,22],code:[12,13,14,16,18,20]})) {
  readingFields[field].replaceChildren(...options.map(n=>new Option(n+' px',n)));
  readingFields[field].onchange=()=>saveSize(field,Number(readingFields[field].value));
}
window.applyReadingSizes=(sizes,width,theme='dark')=>{
  if (document.documentElement.dataset.theme!==theme) document.documentElement.dataset.theme=theme;
  $('readingTheme').value=theme;
  document.body.classList.toggle('wide-reading',width==='wide');
  $('readingWidth').value=width || 'standard';
  for (const [field,control] of Object.entries(readingFields)) {
    const size=sizes?.[field] ?? (field==='prose'?15:14);
    const value=size+'px', property='--reading-'+field;
    if (document.documentElement.style.getPropertyValue(property)!==value)
      document.documentElement.style.setProperty(property,value);
    if (control.value!==String(size)) control.value=String(size);
  }
};
async function saveSize(field,size) {
  const controls=[...Object.values(readingFields),$('readingWidth'),$('readingTheme'),$('resetReading')];
  controls.forEach(control=>control.disabled=true);
  try {
    await api('reading_size',{field,size});
    await refresh(active);
    $('readingStatus').textContent=field==='reset'?'已恢复默认外观。':'阅读设置已保存。';
  } catch(error) {
    window.applyReadingSizes(state.reading_sizes,state.reading_width,state.reading_theme);
    $('readingStatus').textContent=error.message;
  } finally {
    controls.forEach(control=>control.disabled=false);
  }
}
$('resetReading').onclick=()=>saveSize('reset');
$('readingWidth').onchange=()=>saveSize('width',$('readingWidth').value);
$('readingTheme').onchange=()=>saveSize('theme',$('readingTheme').value);
$('sendShortcut').onchange=async()=>{
  const control=$('sendShortcut');
  control.disabled=true;
  try { await api('send_shortcut',{value:control.value}); await refresh(active); }
  catch(error) { control.value=state.send_shortcut; notice(error); }
  finally { control.disabled=false; }
};

let archiveLimit=40;
function focusArchiveRow(index,action) {
  if (settingsSection!=='archivedChats') return;
  const rows=$('archiveRows').children;
  (rows[Math.min(index,rows.length-1)]?.querySelector('.'+action) || $('archiveQuery')).focus({preventScroll:true});
}
function renderArchivedChats() {
  const archived=state.topics.filter(t=>t.archived);
  const list=$('archiveRows'),query=$('archiveQuery').value.trim().toLocaleLowerCase();
  const matches=archived.filter(t=>!query || [t.title,t.root,t.root?workspaceName(t.root):'独立对话']
    .some(value=>value?.toLocaleLowerCase().includes(query)));
  const page=matches.slice(0,archiveLimit),focused=document.activeElement;
  const focusId=focused.closest('.archived-chat')?.dataset.topic,focusAction=focused.dataset.action;
  $('archiveCount').textContent=matches.length ? '显示 '+page.length+' / '+matches.length+' 个对话'
    : archived.length?'没有匹配的已归档对话。':'暂无已归档对话。';
  $('moreArchives').hidden=page.length===matches.length;
  list.replaceChildren(...page.map((t,index)=>{
    const row=element('div','','archived-chat'),info=element('div','');
    const open=button('',async()=>{
      await select(t.id);
      if (active===t.id) {closeSettings();$('title').focus();}
    },'archive-open');
    open.append(element('strong',t.title));open.dataset.action='archive-open';
    info.append(open,element('small',t.root ? workspaceName(t.root)+' · '+t.root : '独立对话'));
    const restore=button('恢复',async()=>{
      await archive(t);notice('对话已恢复');focusArchiveRow(index,'archive-restore');
    },'archive-restore');
    const remove=button('删除',async()=>{
      openDelete(t);
      $('deleteDialog').addEventListener('close',()=>focusArchiveRow(index,'archive-remove'),{once:true});
    },'archive-remove');
    restore.dataset.action='archive-restore';remove.dataset.action='archive-remove';
    row.dataset.topic=String(t.id);row.append(info,restore,remove);
    return row;
  }));
  if (focusId && focusAction) list.querySelector('[data-topic="'+focusId+'"] .'+focusAction)?.focus({preventScroll:true});
}
$('archiveQuery').oninput=()=>{archiveLimit=40;renderArchivedChats();};
$('moreArchives').onclick=()=>{
  const start=archiveLimit;archiveLimit+=40;renderArchivedChats();focusArchiveRow(start,'archive-open');
};

function leaveSettingsSection() {
  if (!settingsSection) return;
  $(settingsSection).hidden = true;
  if (settingsSection === 'preferences') {
    ++memoryLoad;
    ++memoryRead;
    memoryPage = null;
    $('memoryStatus').textContent = '';
    resetPreview();
  }
  if (settingsSection === 'channelPanel') closeChannelSettings();
  if (settingsSection === 'plugins') {
    personalbotApps.unmount();
    window.dispatchEvent(new Event('personalbot-extensions-changed'));
  }
  if (settingsSection === 'config') {
    ++profileRequest;
    $('key').value=profileFilter.value='';
    $('profilePanel').hidden=true;
    $('profileList').replaceChildren();
  }
  if (settingsSection === 'webToolsDialog') $('webBraveKey').value = '';
}

function showSettings(section) {
  if (!state) return;
  if (!sourceDrawer.hidden) dismissSource();
  if (!section) {
    section = rememberedSection || state.settings_section;
  }
  const selected = settingsButtons.find(button => button.dataset.panel === section) || settingsButtons[0];
  const panel = selected.dataset.panel;
  if (panel !== settingsSection) {
    leaveSettingsSection();
    settingsSection = panel;
    for (const button of settingsButtons) {
      if (button === selected) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
    $(panel).hidden = false;
    const label = selected.lastChild.textContent;
    $('settingsHeading').textContent = label;
    if (panel === 'config') {
      if ($('configForm').ariaBusy !== 'true') loadModelSettings();
      listModelProfiles().catch(notice);
    }
    if (panel === 'preferences') {renderPrefs(); loadMemory().catch(notice);}
    if (panel === 'archivedChats') renderArchivedChats();
    if (panel === 'webToolsDialog') loadWebSettings().catch(notice);
    if (panel === 'channelPanel') openChannelSettings();
    if (panel === 'plugins') openPluginSettings();
    if (panel === 'localPanel') renderTerminalStatus();
    if (rememberedSection !== panel) {
      rememberedSection = panel;
      rememberWrite = rememberWrite.then(() => api('settings_section', {section:panel})).catch(notice);
    }
  }
  chatSurfaces.forEach(node => node.inert = true);
  const page = $('settingsPage');
  page.hidden = false;
  page.classList.remove('show-categories');
  page.querySelector('.settings-content').scrollTop = 0;
  $('settingsHeading').focus({preventScroll:true});
}

function closeSettings() {
  leaveSettingsSection();
  settingsSection = null;
  $('settingsPage').hidden = true;
  chatSurfaces.forEach(node => node.inert = false);
  const gear = $('openSettingsMenu');
  (gear.getClientRects().length ? gear : $('openTopicNav')).focus({preventScroll:true});
  requestAnimationFrame(markVisibleTurn);
}

for (const button of settingsButtons) button.onclick = () => showSettings(button.dataset.panel);
$('openSettingsMenu').onclick = () => showSettings();
$('settingsBack').onclick = closeSettings;
$('leaveSettings').onclick = closeSettings;
$('settingsCategories').onclick = () => {
  $('settingsPage').classList.add('show-categories');
  document.querySelector('.settings-nav [aria-current]').focus();
};
$('settingsPage').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('[role="dialog"][data-state="open"]')) {
    event.preventDefault();
    closeSettings();
  }
});
document.addEventListener('DOMContentLoaded',()=>{
  if (document.body.inert) return;
  restoreNavigation().then(() => { if (state && !state.connection.config.model) showSettings('config'); }).catch(notice);
},{once:true});

let memoryPage, restorePlan, memoryLoad=0, memoryRead=0, memoryChoice=0, memoryArea;
const memoryDrafts = new Map();
function sameMemoryView(topic, load) {
  return settingsSection === 'preferences' && active === topic && load === memoryLoad;
}
async function loadMemory(selected) {
  const topic=active, generation=++memoryLoad;
  memoryPage=null;
  $('memoryBody').readOnly=true;
  $('memoryBody').value='';
  $('memoryDraftInfo').hidden=true;
  $('memorySave').disabled=true;
  resetPreview();
  const info=await api('memory_list',{topic});
  if (!sameMemoryView(topic,generation)) return;
  $('memoryScope').textContent=(info.owner==='local'?'本机本人':info.owner)+' · '+(info.area || '独立对话');
  memoryArea=JSON.stringify([topic,info.owner,info.area]);
  const names = new Set(info.names);
  for (const draft of memoryDrafts.values()) {
    if (draft.area === memoryArea) names.add(draft.name);
  }
  $('memoryName').replaceChildren(...Array.from(names,n=>new Option(n,n)));
  $('memoryName').value=names.has(selected)?selected:'USER.md';
  $('memoryVersions').replaceChildren(...info.versions.map(v=>new Option('#'+v.id+' '+v.label,v.id)));
  resetPreview();
  $('summaryPanel').open=false; $('summaryList').replaceChildren();
  await readMemory();
}
function resetPreview() {
  restorePlan=null; $('memoryDiff').textContent=''; $('memoryRestore').hidden=true;
}
async function readMemory() {
  const topic=active,name=$('memoryName').value,load=memoryLoad,request=++memoryRead;
  memoryPage=null;
  $('memoryDraftInfo').hidden=true;
  $('memoryBody').readOnly=true; $('memoryBody').value='';
  $('memorySave').disabled=true;
  const page=await api('memory_read',{topic,name});
  if (sameMemoryView(topic,load) && request===memoryRead && name===$('memoryName').value) {
    const key=JSON.stringify([memoryArea,page.scope,name]);
    const draft=memoryDrafts.get(key);
    memoryPage={topic,name,key,rev:draft?.rev ?? page.rev,scope:page.scope,original:draft?.original ?? page.body,
      conflict:!!draft && draft.rev!==page.rev};
    $('memoryBody').value=draft?.body ?? page.body;
    $('memoryDraftInfo').hidden=!draft;
    $('memoryDraftLabel').textContent=draft && draft.rev!==page.rev ? '已保存的版本有更新，请先保留需要的文字。' : '此页有未保存的草稿。';
    $('memoryBody').readOnly=false;
    $('memorySave').disabled=memoryPage.conflict;
  }
}
$('memoryBody').addEventListener('input', () => {
  if (!memoryPage) return;
  const {key,rev,name,original}=memoryPage, body=$('memoryBody').value;
  if (body === original && !$('memorySave').disabled) memoryDrafts.delete(key);
  else memoryDrafts.set(key,{area:memoryArea,rev,name,original,body});
  $('memoryDraftInfo').hidden=!memoryDrafts.has(key);
});
$('discardMemoryDraft').onclick=() => {
  if (!memoryPage) return;
  memoryDrafts.delete(memoryPage.key);
  readMemory().catch(notice);
};
$('memoryName').onchange=()=>{ ++memoryChoice; readMemory().catch(notice); };
$('memoryVersions').onchange=resetPreview;
$('memoryNew').onclick=async()=>{
  const title=prompt('Wiki 页名（不含扩展名）');
  if (!title) return;
  const name='wiki/'+title+'.md';
  if (![...$('memoryName').options].some(o=>o.value===name)) $('memoryName').add(new Option(name,name));
  ++memoryChoice;
  $('memoryName').value=name; await readMemory().catch(notice);
};
async function memoryAction(button,action) {
  button.disabled=true;
  try {await action();} catch(e) {notice(e);} finally {
    button.disabled=button.id==='memorySave' && (!memoryPage || memoryPage.conflict);
  }
}
$('memorySave').onclick=e=>memoryAction(e.target,async()=>{
  if (!memoryPage || memoryPage.topic!==active) return;
  const load=memoryLoad, savedPage=memoryPage;
  const {topic,name,rev,scope}=memoryPage;
  const savedDraft=memoryDrafts.get(savedPage.key);
  $('memoryBody').readOnly=true;
  try {
    await api('memory_save',{topic,name,rev,scope,body:$('memoryBody').value});
    if (memoryDrafts.get(savedPage.key)===savedDraft) memoryDrafts.delete(savedPage.key);
  } finally {
    if (memoryPage===savedPage) $('memoryBody').readOnly=false;
  }
  if (!sameMemoryView(topic,load) || memoryPage!==savedPage) return;
  await refresh(topic);
  if (!sameMemoryView(topic,load) || memoryPage!==savedPage) return;
  renderPrefs(); await loadMemory(name);
  if (memoryPage?.topic!==topic || memoryPage.name!==name) return;
  $('memoryStatus').textContent='页面已保存。';
});
$('memoryDream').onclick=e=>memoryAction(e.target,async()=>{
  const topic=active,load=memoryLoad,choice=memoryChoice;
  const message=await api('memory_dream',{topic});
  if (!sameMemoryView(topic,load) || choice!==memoryChoice) return;
  $('memoryStatus').textContent=message;
  await loadMemory('MEMORY.md');
});
$('memoryCompact').onclick=e=>memoryAction(e.target,async()=>{
  const topic=active,load=memoryLoad;
  const message=await api('memory_compact',{topic});
  if (sameMemoryView(topic,load)) $('memoryStatus').textContent=message;
});
$('memoryPreview').onclick=e=>memoryAction(e.target,async()=>{
  const topic=active,load=memoryLoad,id=Number($('memoryVersions').value);
  const plan=await api('memory_preview',{topic,id});
  if (!sameMemoryView(topic,load) || id!==Number($('memoryVersions').value)) return;
  restorePlan={topic,id,token:plan.token};
  $('memoryDiff').textContent=Object.entries(plan.pages).map(([name,p])=>
    [name,p.change,'此后的编辑',p.later || '无','恢复时的变更',p.restore || '无'].join('\n')).join('\n\n');
  $('memoryRestore').hidden=false;
});
$('memoryRestore').onclick=e=>memoryAction(e.target,async()=>{
  if (!restorePlan || restorePlan.topic!==active) return;
  const topic=active,load=memoryLoad;
  const message=await api('memory_restore',restorePlan);
  if (!sameMemoryView(topic,load)) return;
  $('memoryStatus').textContent=message;
  await refresh(topic);
  if (sameMemoryView(topic,load)) { renderPrefs(); await loadMemory(); }
});

async function showSummaries(topic,before) {
  const items=await api('memory_summaries',{topic,before});
  if (active!==topic || !$('summaryPanel').open) return;
  const list=$('summaryList');
  if (!before) list.replaceChildren();
  if (!items.length) list.append(element('p',before?'已到最早摘要。':'暂无分段摘要。'));
  for (const s of items) {
    list.append(element('strong',(s.area || '独立对话')+' · 轮次 '+s.first_turn+'–'+s.last_turn),element('p',s.body));
  }
  if (items.length===20) {
    const more=button('更早的摘要',async()=>{more.remove(); await showSummaries(topic,items.at(-1).id);});
    list.append(more);
  }
}
$('summaryPanel').ontoggle=()=>{
  if ($('summaryPanel').open) showSummaries(active).catch(notice);
};
