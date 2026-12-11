'use strict';
const $ = id => document.getElementById(id);
const sending = new Set();
let state, active, generation = 0, timer, noticeTimer;
let selectionWrite = Promise.resolve();
let pendingSelection;
let navigationScope;
const textDrafts = new Map();
const draftPrefix = 'personalbot-text-draft:';
const recentFilePrefix='personalbot-recent-files:';
const recentActionsKey='personalbot-recent-actions';
const submissionPrefix='personalbot-submission:';
const revisionPrefix='personalbot-revision:';
const pendingSubmissions=new Map();
const takePrefix='personalbot-take:';
const pendingTakes=new Map();
const changedChats = typeof BroadcastChannel==='function' ? new BroadcastChannel('personalbot-chat-updates') : null;
const chatMutations = new Set(['new','quote_turn','branch_turn','chat','stop_wait','stop_turn','steer_wait','queue_followup','edit_followup','remove_followup','approval','answer_plan_question','reading_size','send_shortcut','mark_read',
  'set_queue_paused','restore_apply','revise_turn','rename_topic','pin_topic','rename_workspace','access','move','attach','archive','archive_workspace',
  'delete_topic','delete_workspace','settings','select_model','set_topic_effort','save_model_profile','delete_model_profile']);
let syncTimer;
function syncVisibleChat() {
  clearTimeout(syncTimer);
  if (document.hidden) {clearTimeout(timer);return;}
  if (!state) return;
  syncTimer=setTimeout(()=>{
    if (!pendingSelection && $('chat') && !$('browserLogin')?.open) refresh(active).catch(notice);
  },80);
}
changedChats?.addEventListener('message',syncVisibleChat);
document.addEventListener('visibilitychange',syncVisibleChat);
window.addEventListener('focus',syncVisibleChat);
function storeDraft(topic, text) {
  if (topic == null) return;
  if (text) textDrafts.set(topic, text);
  else textDrafts.delete(topic);
  try {
    if (text) sessionStorage.setItem(draftPrefix + topic, text);
    else sessionStorage.removeItem(draftPrefix + topic);
  } catch {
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
  history.replaceState(null,'',location.pathname + location.search);
  const response = await fetch('/api/session', {method:'POST',
    headers:{'Content-Type':'application/json','X-Personalbot':'1'},
    body:JSON.stringify({ticket})});
  const data = await response.json();
  if (!response.ok) throw lockBrowser(data.error || '请重新双击 Personalbot。');
  if (sessionStorage.getItem(key) !== data.result) {
    sessionStorage.removeItem('personalbot-navigation');
    sessionStorage.removeItem(recentActionsKey);
    for (const name of Object.keys(sessionStorage)) {
      if ([draftPrefix,submissionPrefix,revisionPrefix,takePrefix,recentFilePrefix,'personalbot-reading:','personalbot-viewed:','personalbot-review-notes:','personalbot-plan-answer:','personalbot-draft-copies:'].some(prefix=>name.startsWith(prefix))) sessionStorage.removeItem(name);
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
    const error = Error(data.error || '请求失败');
    error.status = resp.status;
    throw error;
  }
  if (chatMutations.has(name)) changedChats?.postMessage('refresh');
  return data.result;
}
async function select(id,{resumeReading=true,searchRoot,searchFamily,historyFrom}={}) {
  dismissSource();
  historyVersion++;
  const write=selectionWrite.catch(()=>{}).then(()=>api('select',{
    topic:id,search_root:searchRoot,search_family:searchFamily,history_from:historyFrom
  }));
  selectionWrite = write;
  pendingSelection = write;
  ++generation;
  try {
    await write;
    if (write !== pendingSelection) return;
    await refresh(id, write, false, resumeReading);
    if (write === pendingSelection && active === id) {
      window.closeTopicNavigation?.();
      return true;
    }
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
async function restoreNavigation() {
  if (!await browserSession) throw lockBrowser('请双击 Personalbot.exe，使用启动器打开的页面。');
  navigationScope=sessionStorage.getItem('personalbot-navigation');
  if (!navigationScope) {
    navigationScope=crypto.randomUUID();
    sessionStorage.setItem('personalbot-navigation',navigationScope);
  }
  const destination=history.state;
  const id=destination?.scope===navigationScope && Number.isSafeInteger(destination.topic) ? destination.topic : undefined;
  const request={restore:true};
  pendingSelection=request;
  try {
    await refresh(id,request);
  } finally {
    if (pendingSelection===request) pendingSelection=null;
  }
}
window.addEventListener('popstate',()=>{
  if (!state || $('browserLogin')?.open) return;
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  if (!$('settingsPage').hidden) closeSettings();
  dismissSource(); ++historyVersion;
  window.closeTopicNavigation?.();
  restoreNavigation().catch(notice);
});
let sourceRequest=0, sourceOpener;
const sourceDrawer=document.querySelector('aside'),sourceSheet=$('sourceSheet');
const sourceTabs=new Map();
let currentSource,pendingSourceTab;
const sourceBack=[],sourceForward=[];
function paintSourceHistory() {
  $('sourceHistory').hidden=!sourceBack.length && !sourceForward.length;
  function update(control,entry,key) {
    control.disabled=!entry;
    const where=entry?' · '+entry.path+':'+(entry.selection.edge ?? entry.start):'';
    control.title=control.getAttribute('aria-label')+where+' (Alt+'+key+')';
  }
  update($('sourceBack'),sourceBack.at(-1),'←');
  update($('sourceForward'),sourceForward.at(-1),'→');
}
function rememberSourcePosition(direction=0) {
  if (!currentSource) return;
  currentSource.top=sourceDrawer.scrollTop;
  currentSource.left=$('source').scrollLeft;
  const {files,selection,...position}=currentSource;
  position.selection={...selection};
  if (files) {
    position.files=detachedFileView(position.path,files);
    position.origin=new WeakRef(files);
  }
  if (direction<0) sourceBack.pop();
  else if (direction>0) sourceForward.pop();
  else {
    sourceForward.length=0;
    pendingSourceTab=null;
  }
  const stack=direction<0?sourceForward:sourceBack;
  stack.push(position);
  if (stack.length>40) stack.shift();
  paintSourceHistory();
}
function forgetSourcePositions(path,keepVersion) {
  for (const stack of [sourceBack,sourceForward]) {
    for (let i=stack.length-1;i>=0;i--) {
      if (stack[i].path===path && stack[i].version!==keepVersion) stack.splice(i,1);
    }
  }
  paintSourceHistory();
}
function navigateSource(direction) {
  const step=(direction<0?sourceBack:sourceForward).at(-1);
  if (!step || pendingSourceTab) return;
  switchSource(step,direction).catch(notice);
}
$('sourceBack').onclick=()=>navigateSource(-1);
$('sourceForward').onclick=()=>navigateSource(1);
const narrowSource=matchMedia('(max-width: 780px)');
function closeSourceMenu() {
  const menu=$('sourceMenu');
  if (!menu?.matches(':popover-open')) return;
  menu.hidePopover();
  $('moreSource').focus({preventScroll:true});
}
sourceDrawer.addEventListener('scroll',closeSourceMenu,{passive:true});
window.addEventListener('resize',closeSourceMenu);
function layoutSource() {
  const modal=narrowSource.matches && !sourceDrawer.hidden;
  if (modal===sourceSheet.open) return;
  if (document.querySelector('dialog[open]:not(#sourceSheet)')) return;
  const focused=sourceDrawer.contains(document.activeElement)?document.activeElement:$('closeSource');
  const top=sourceDrawer.scrollTop;
  if (modal) {
    sourceSheet.append(sourceDrawer);
    sourceSheet.showModal();
  } else {
    sourceSheet.close();sourceSheet.before(sourceDrawer);
  }
  if (!sourceDrawer.hidden) {
    sourceDrawer.scrollTop=top;
    focused.focus({preventScroll:true});
    revealActiveTab();
  }
}
narrowSource.addEventListener('change',layoutSource);
document.addEventListener('close',event=>{
  if (event.target instanceof HTMLDialogElement && !sourceDrawer.hidden) layoutSource();
},true);
sourceSheet.addEventListener('cancel',event=>{event.preventDefault();dismissSource(true);});
const stoppingTurns=new Set();
async function requestTurnStop(topic,turn,control) {
  if (topic!==active || stoppingTurns.has(turn.id)) return;
  stoppingTurns.add(turn.id);
  control.disabled=true;composerState();
  try {
    if (turn.model_wait) await api('stop_wait',{topic,turn:turn.id,token:turn.model_wait});
    else await api('stop_turn',{topic,turn:turn.id,attempt:turn.attempt});
  } finally {
    try {if (topic===active) await refresh(topic);}
    finally {
      stoppingTurns.delete(turn.id);
      if (control!==$('send')) control.disabled=false;
      composerState();
    }
  }
}
function dismissSource(restoreFocus=false) {
  if ($('markdownReader').open) $('markdownReader').close();
  if ($('sourceSymbols').open) $('sourceSymbols').close();
  resetSourceFind();
  ++sourceRequest;
  sourceTabs.clear();
  sourceBack.length=sourceForward.length=0;
  paintSourceHistory();
  currentSource=pendingSourceTab=null;
  $('sourceTabs').replaceChildren();
  $('sourceTabs').hidden=true;
  $('source').replaceChildren();
  $('sourceTools').replaceChildren();
  $('sourcePath').textContent=$('sourceComparison').textContent='';
  $('sourceQuery').oninput=$('sourceQuery').onkeydown=$('sourceFind').onsubmit=null;
  $('sourceFindPrev').onclick=$('openSourceFind').onclick=$('closeSourceFind').onclick=null;
  $('sourceCase').onclick=$('sourceWord').onclick=null;
  $('sourceMatches').hidden=true;
  $('previousSourceMatch').onclick=$('nextSourceMatch').onclick=null;
  sourceDrawer.hidden=true;
  window.syncSourceLayout?.();
  if (sourceSheet.contains(sourceDrawer)) {
    sourceSheet.close();sourceSheet.before(sourceDrawer);
  }
  if (restoreFocus && sourceOpener?.isConnected) sourceOpener.focus({preventScroll:true});
  sourceOpener=null;
}
function redrawSourceTabs(focus=false) {
  const strip=$('sourceTabs');
  strip.hidden=sourceTabs.size<2;
  strip.replaceChildren();
  if (strip.hidden) {
    if (focus) $('closeSource').focus({preventScroll:true});
    return;
  }
  const tabs=[...sourceTabs.values()];
  const names=tabs.map(tab=>tab.path.split('/').pop()),counts=new Map();
  for (const name of names) counts.set(name,1+(counts.get(name) || 0));
  for (const [index,tab] of tabs.entries()) {
    const item=element('div','','source-tab');
    const name=names[index],label=counts.get(name)>1 ? tab.path : name;
    const select=button(label,()=>switchSource(tab));
    select.title=tab.path;
    select.setAttribute('aria-label',tab.path);
    select.setAttribute('aria-pressed',String(tab===currentSource));
    select.tabIndex=tab===currentSource?0:-1;
    const close=button('×',async()=>{
      if (tab===currentSource) {
        await switchSource(tabs[index+1] || tabs[index-1]);
        if (tab===currentSource) return;
      }
      if (sourceTabs.get(tab.path)!==tab) return;
      sourceTabs.delete(tab.path);
      forgetSourcePositions(tab.path);
      redrawSourceTabs(true);
    },'close-tab');
    close.title='关闭 '+tab.path;
    close.setAttribute('aria-label',close.title);
    close.tabIndex=-1;
    select.onkeydown=event=>{
      if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key==='Delete') {event.preventDefault();close.click();return;}
      const next={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:tabs.length-1}[event.key];
      if (next===undefined) return;
      event.preventDefault();
      switchSource(tabs[(next+tabs.length)%tabs.length]).catch(notice);
    };
    item.append(select,close);
    strip.append(item);
  }
  const active=strip.querySelector('[aria-pressed=true]');
  if (focus) active.focus({preventScroll:true});
  revealActiveTab();
}
function revealActiveTab() {
  const strip=$('sourceTabs'),tab=strip.querySelector('[aria-pressed=true]')?.parentElement;
  if (!tab || !strip.clientWidth) return;
  const bounds=strip.getBoundingClientRect(),item=tab.getBoundingClientRect();
  if (item.left<bounds.left) strip.scrollLeft+=item.left-bounds.left;
  else if (item.right>bounds.right) strip.scrollLeft+=item.right-bounds.right;
}
new ResizeObserver(revealActiveTab).observe($('sourceTabs'));
async function switchSource(tab,direction=0) {
  const owner=sourceTabs.get(tab.path);
  if (!owner || !direction && owner!==tab) return;
  if (tab===currentSource) {
    pendingSourceTab=null;
    return;
  }
  const ticket={direction};
  pendingSourceTab=ticket;
  const opener=tab.opener?.deref();
  const origin=tab.origin?.deref();
  const files=origin?.valid()?origin:tab.files;
  const current=()=>pendingSourceTab===ticket && sourceTabs.get(tab.path)===owner;
  try {
    const opened=await preview(tab.turn,tab.path,tab.line,opener?.isConnected?opener:$('plus'),files,tab,current);
    if (direction && opened) {
      const control=$(direction<0?'sourceBack':'sourceForward');
      const fallback=$(direction<0?'sourceForward':'sourceBack');
      (control.disabled?fallback:control).focus({preventScroll:true});
    }
  } catch (error) {
    if (current()) throw error;
  } finally {
    if (pendingSourceTab===ticket) pendingSourceTab=null;
  }
}
function detachedFileView(path,{target,match}) {
  return {target,match,valid:()=>true,restore:()=>window.browseProjectFiles(path)};
}
$('openAnotherSource').onclick=()=>window.browseProjectFiles();
function setSourceWrap(enabled) {
  $('wrapSource').setAttribute('aria-pressed',String(enabled));
  $('source').classList.toggle('wrap-code',enabled);
}
$('wrapSource').onclick=()=>{
  if (!currentSource) return;
  currentSource.wrap=!currentSource.wrap;
  setSourceWrap(currentSource.wrap);
  revealSourceLine();
};
function lineJump(go,sideLabels) {
  const box=element('div','','line-jump'),form=element('form',''),field=element('input','');
  const trigger=button('跳到行',async()=>{form.hidden=false;trigger.hidden=true;field.focus();field.select();},'jump-toggle');
  trigger.title='跳到行 (Ctrl+G)';
  const submit=element('button','前往');submit.type='submit';
  field.setAttribute('aria-label','目标行号');field.placeholder='行号';field.inputMode='numeric';
  field.required=true;field.maxLength=8;field.pattern='[1-9][0-9]{0,7}';
  let side;
  if (sideLabels) {
    side=element('select','');
    side.setAttribute('aria-label','差异行号类型');
    for (const [value,label] of Object.entries(sideLabels)) side.add(new Option(label,value));
    side.onchange=()=>{field.setCustomValidity('');field.focus();field.select();};
    form.append(side);
  }
  function close() {form.hidden=true;trigger.hidden=false;trigger.focus();}
  form.onsubmit=async event=>{
    event.preventDefault();
    const line=Number(field.value);
    if (line>10000000) {field.setCustomValidity('最大行号为 10000000。');field.reportValidity();return;}
    submit.disabled=true;
    try {if (await go(line,side?.value) && form.isConnected) {form.hidden=true;trigger.hidden=false;}}
    catch(error){if (form.isConnected) {field.setCustomValidity(error.message);field.reportValidity();}}
    finally {submit.disabled=false;}
  };
  field.oninput=()=>field.setCustomValidity('');
  form.onkeydown=event=>{
    if (event.key==='Escape') {event.stopPropagation();event.preventDefault();close();}
  };
  form.hidden=true;form.append(field,submit);box.append(trigger,form);return box;
}
function focusLineJump(event,container) {
  if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase()==='g') {
    const jump=container.querySelector('.jump-toggle');
    if (!jump) return;
    event.preventDefault();
    if (jump?.hidden) {const field=jump.parentElement.querySelector('input');field.focus();field.select();}
    else jump?.click();
  }
}
function sourceRows(data,anchor,changed,selection,onRange,match,crossPage) {
  function mark(low,high,tabLine) {
    for (const [i,row] of rows.entries()) {
      const selected=data.start+i>=low && data.start+i<=high;
      row.classList.toggle('source-selected',selected);
      row.firstElementChild.setAttribute('aria-pressed',String(selected));
      row.firstElementChild.tabIndex=data.start+i===tabLine?0:-1;
    }
  }
  function selectLine(line,extend,origin) {
    selection.base=extend ? selection.base ?? anchor ?? origin : line;
    selection.edge=line;
    const low=Math.min(selection.base,line),high=Math.max(selection.base,line);
    mark(low,high,line);
    onRange(low,high);
  }
  const content=PersonalbotMarkdown.sourceLines(data.path,data.lines,anchor-data.start,match);
  const rows=content.map((text,i)=>{
    const line=data.start+i;
    const row=element('span','',line===anchor ? (changed?'line changed-line':'line') : '');
    const gutter=element('button',String(line).padStart(4),'source-gutter');
    gutter.type='button';
    gutter.setAttribute('aria-label','选择第 '+line+' 行');
    gutter.title='选择此行，按住 Shift 可选择连续多行';
    gutter.tabIndex=line===(anchor ?? data.start) ? 0 : -1;
    gutter.setAttribute('aria-pressed',String(line===anchor));
    gutter.onclick=event=>selectLine(line,event.shiftKey,line);
    gutter.onkeydown=event=>{
      const index={ArrowDown:i+1,ArrowUp:i-1,Home:0,End:data.lines.length-1}[event.key];
      if (index===undefined) return;
      event.preventDefault();
      if ((index<0 && data.start>1) || (index>=rows.length && data.has_more)) {
        crossPage(index<0,event.shiftKey ? selection.base ?? anchor ?? line : null).catch(notice);
        return;
      }
      const target=Math.min(rows.length-1,Math.max(0,index));
      rows[target].firstElementChild.focus();selectLine(data.start+target,event.shiftKey,line);
    };
    const body=element('span','','source-content');
    body.append(text);
    row.append(gutter,body);
    return row;
  });
  $('source').replaceChildren(...rows);
  if (selection.base!=null) {
    const tabLine=selection.edge>=data.start && selection.edge<data.start+rows.length ? selection.edge : data.start;
    const low=Math.min(selection.base,selection.edge),high=Math.max(selection.base,selection.edge);
    mark(low,high,tabLine);onRange(low,high);
  }
}
function sourceMatchControls(results) {
  const previous=$('previousSourceMatch'),next=$('nextSourceMatch');
  const visible=results && (results.total>1 || results.more);
  $('sourceMatches').hidden=!visible;
  previous.onclick=next.onclick=null;
  if (!visible) return;
  $('sourceMatchCount').textContent=(results.index+1)+' / '+results.total+(results.more?'+':'');
  previous.disabled=results.index===0;
  next.disabled=results.index+1===results.total && !results.more;
  let moving=false;
  async function step(direction) {
    if (moving) return;
    moving=true;
    try {await results.step(direction);}
    catch (error) {notice(error);}
    finally {moving=false;}
  }
  previous.onclick=()=>step(-1);
  next.onclick=()=>step(1);
}
let findTimer;
function findOptions(prefix) {
  const enabled=id=>$(prefix+id).getAttribute('aria-pressed')==='true';
  return {case_sensitive:enabled('Case'),whole_word:enabled('Word')};
}
function literalExpression(text,options) {
  let literal=text.replace(/[.*+?^$()|[\]\\{}]/g,'\\$&');
  if (!options.case_sensitive) literal=literal.replace(/[iİı]/gi,'[iİı]');
  const word='[\\p{L}\\p{N}_]';
  const expression=options.whole_word?'(?<!'+word+')'+literal+'(?!'+word+')':literal;
  return new RegExp(expression,options.case_sensitive?'gu':'giu');
}
function setFindOptions(prefix,options={}) {
  $(prefix+'Case').setAttribute('aria-pressed',String(!!options.case_sensitive));
  $(prefix+'Word').setAttribute('aria-pressed',String(!!options.whole_word));
}
function bindFindOptions(prefix,change) {
  for (const id of ['Case','Word']) {
    const control=$(prefix+id);
    control.onclick=()=>{
      control.setAttribute('aria-pressed',String(control.getAttribute('aria-pressed')!=='true'));
      change();
    };
  }
}
function bindFindKeys(input,previous,step) {
  input.onkeydown=event=>{
    if (event.key==='Enter' && !event.isComposing) {
      event.preventDefault();step(event.shiftKey?-1:1);
    }
  };
  input.form.onsubmit=event=>{event.preventDefault();step(1);};
  previous.onclick=()=>step(-1);
}
function resetSourceFind() {
  clearTimeout(findTimer);
  $('sourceFind').hidden=true;
  $('openSourceFind').setAttribute('aria-expanded','false');
  $('sourceQuery').value=$('sourceCount').textContent='';
}
function sourceFindControls(fetchPage,showHit,tab) {
  resetSourceFind();
  const panel=$('sourceFind'),input=$('sourceQuery'),counter=$('sourceCount');
  const previous=$('sourceFindPrev'),next=$('sourceFindNext');
  const workspaceResults=!$('sourceMatches').hidden;
  let results,index;
  function clear() {
    clearTimeout(findTimer);
    results=null;
    tab.find=null;
    tab.localMatch=null;
    counter.textContent=counter.title='';
    previous.disabled=next.disabled=!input.value.trim();
    const mark=$('source').querySelector('mark.file-hit');
    if (mark) mark.replaceWith(...mark.childNodes);
  }
  async function step(direction) {
    clearTimeout(findTimer);
    if (!input.value.trim() || panel.hidden) return;
    const token=++sourceRequest,query=input.value;
    const valid=()=>token===sourceRequest && input.value===query && !panel.hidden;
    try {
      if (!results) {
        counter.textContent='查找中';
        const data=await fetchPage(undefined,undefined,{find:query,...findOptions('source')});
        if (!valid()) return;
        results=data;
        index=tab.find?.query===query && tab.version===data.version ? tab.find.index : direction>0?-1:0;
      }
      const total=results.matches.length;
      if (!total) {
        counter.textContent='无匹配';
        results=null;
        return;
      }
      const target=(index+direction+total)%total;
      const [line,column]=results.matches[target];
      const data=await fetchPage(line);
      if (!valid()) return;
      if (data.version!==results.version || !data.lines.length) throw Error('文件已变化，请按回车重新查找。');
      index=target;
      if (!tab.find) rememberSourcePosition();
      counter.textContent=(index+1)+' / '+total+(results.truncated?'+':'');
      counter.title=results.truncated?'仅定位前 2000 处，请输入更具体的文字。':'';
      tab.find={query,index,count:counter.textContent,title:counter.title};
      showHit(data,line,{index:column,0:data.lines[0].slice(column,column+query.length)});
      revealSourceLine();
    } catch (error) {
      if (!valid()) return;
      clear();
      notice(error);
    }
  }
  $('openSourceFind').onclick=()=>{
    $('sourceMatches').hidden=true;
    $('openSourceFind').setAttribute('aria-expanded','true');
    panel.hidden=false;
    input.focus();input.select();
  };
  $('closeSourceFind').onclick=()=>{
    ++sourceRequest;
    clear();
    panel.hidden=true;
    $('sourceMatches').hidden=!workspaceResults;
    $('openSourceFind').setAttribute('aria-expanded','false');
    $('openSourceFind').focus();
  };
  input.oninput=event=>{
    const token=++sourceRequest;
    clear();
    if (!event.isComposing && input.value.trim()) {
      findTimer=setTimeout(()=>{if (token===sourceRequest) step(1);},240);
    }
  };
  bindFindKeys(input,previous,step);
  setFindOptions('source',tab.findOptions);
  bindFindOptions('source',()=>{
    tab.findOptions=findOptions('source');
    ++sourceRequest;
    clear();
    if (input.value.trim()) step(1);
  });
  previous.disabled=next.disabled=true;
  if (tab.find) {
    $('sourceMatches').hidden=true;
    $('openSourceFind').setAttribute('aria-expanded','true');
    panel.hidden=false;
    input.value=tab.find.query;
    counter.textContent=tab.find.count;
    counter.title=tab.find.title;
    previous.disabled=next.disabled=false;
  }
}
async function showSymbols(tab,fetchPage,page) {
  const dialog=$('sourceSymbols'),input=$('symbolQuery'),list=$('symbolList'),status=$('symbolStatus');
  if (dialog.open || tab!==currentSource) return;
  if (!$('sourceFind').hidden) $('closeSourceFind').click();
  const version=tab.version;
  const valid=()=>dialog.open && dialog.onclose===cleanup && currentSource===tab && tab.version===version;
  let outline,selected,busy=false;
  function cleanup() {
    if (dialog.open) return;
    list.replaceChildren();
    dialog.onclose=list.onclick=input.oninput=input.onkeydown=null;
    input.removeAttribute('aria-activedescendant');
  }
  function highlight(option) {
    selected?.setAttribute('aria-selected','false');
    selected=option;
    if (!option) {
      input.removeAttribute('aria-activedescendant');
      return;
    }
    option.setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant',option.id);
    option.scrollIntoView({block:'nearest'});
  }
  function render() {
    if (!outline) return;
    const terms=input.value.toLowerCase().trim().split(/\s+/);
    const fragment=document.createDocumentFragment();
    let nearest;
    for (const symbol of outline.symbols) {
      const {name,parent,kind,line}=symbol;
      const qualified=parent?parent+'.'+name:name;
      const text=(qualified+' '+kind).toLowerCase();
      if (!terms.every(term=>text.includes(term))) continue;
      const row=element('div','');
      row.id='symbol-'+line;
      row.dataset.line=line;
      row.setAttribute('role','option');
      row.setAttribute('aria-selected','false');
      row.title=qualified+' · L'+line;
      row.append(element('span',kind),element('strong',name));
      if (parent) row.append(element('small',parent));
      row.append(element('code','L'+line));
      if (!terms[0] && line<=(tab.selection.edge ?? tab.start)) nearest=row;
      fragment.append(row);
    }
    list.replaceChildren(fragment);
    list.scrollTop=0;
    $('symbolCount').textContent=list.childElementCount+' / '+outline.symbols.length+(outline.truncated?'+':'');
    status.textContent=outline.truncated?'仅列出部分符号。':!list.childElementCount?'没有匹配的符号。':'';
    highlight(nearest || list.firstElementChild);
  }
  async function choose(option) {
    if (!option || busy || !valid()) return;
    busy=true;
    input.readOnly=true;
    try {
      const line=Number(option.dataset.line);
      if (await page(line,line,undefined,{open:valid,version}) && valid()) {
        dialog.close();
        $('source').querySelector('.line button')?.focus();
      }
    } catch (error) {
      if (valid()) status.textContent=error.message;
    } finally {
      if (valid()) {busy=false;input.readOnly=false;}
    }
  }
  dialog.onclose=cleanup;
  $('symbolFile').textContent=tab.path.split('/').pop();
  $('symbolFile').title=tab.path;
  $('symbolCount').textContent=input.value='';
  list.replaceChildren();
  input.readOnly=false;
  status.textContent='正在查找符号…';
  input.oninput=render;
  input.onkeydown=event=>{
    if (event.isComposing || !selected || busy) return;
    if (event.key==='ArrowDown') highlight(selected.nextElementSibling || list.firstElementChild);
    else if (event.key==='ArrowUp') highlight(selected.previousElementSibling || list.lastElementChild);
    else if (event.key==='Enter') choose(selected);
    else return;
    event.preventDefault();
  };
  list.onclick=event=>choose(event.target.closest('[role=option]'));
  dialog.showModal();
  try {
    outline=await fetchPage(undefined,undefined,{symbols:version});
    if (valid()) render();
  } catch (error) {
    if (valid()) status.textContent=error.message;
  }
}
function revealSourceLine() {
  const code=$('source');
  code.scrollLeft=0;
  const target=code.querySelector('mark') || code.querySelector('.line');
  target?.scrollIntoView({block:'nearest',inline:'nearest'});
  if (code.classList.contains('wrap-code')) return;
  const hit=code.querySelector('mark')?.getBoundingClientRect();
  if (hit) {
    const area=code.getBoundingClientRect();
    const gutter=code.querySelector('.source-gutter')?.offsetWidth || 0;
    if (hit.right>area.right || hit.left<area.left+gutter)
      code.scrollLeft+=hit.left-area.left-Math.max(gutter+8,(area.width-hit.width)/2);
  }
}
let previousCodeWidth=0;
new ResizeObserver(()=>{
  const width=$('source').clientWidth;
  if (width && width!==previousCodeWidth && $('source').querySelector('mark')) revealSourceLine();
  previousCodeWidth=width;
}).observe($('source'));
document.addEventListener('keydown',event=>{
  if (event.key!=='F3' || event.isComposing || event.ctrlKey || event.metaKey || event.altKey ||
      sourceDrawer.hidden || document.querySelector('dialog[open]:not(#sourceSheet)')) return;
  if (!$('sourceFind').hidden) {
    event.preventDefault();
    $(event.shiftKey?'sourceFindPrev':'sourceFindNext').click();
    return;
  }
  if ($('sourceMatches').hidden) return;
  event.preventDefault();
  $(event.shiftKey?'previousSourceMatch':'nextSourceMatch').click();
});
function fileLocation(text) {
  const prefix=text.replaceAll('\\','/');
  if (!prefix.includes(':')) return {prefix,lines:''};
  const range=prefix.match(/^([^:]+):([1-9]\d{0,7})(?:[-–]([1-9]\d{0,7}))?$/);
  if (!range || range[1].endsWith('/')) return null;
  const first=Number(range[2]),last=Number(range[3] || first);
  if (last<first || last>10000000) return null;
  return {prefix:range[1],first,last,lines:'第 '+first+(last>first?'–'+last:'')+' 行'};
}
async function workspaceFileOptions(scope,folder,location,paged,after) {
  if (/[*?]/.test(location.prefix)) {
    const page=await api('workspace_find',{...scope,folder,pattern:location.prefix,after});
    return paged?page:page.entries;
  }
  return api('file_suggestions',{...scope,prefix:folder+location.prefix,paged,after,files_only:!!location.lines});
}
function folderLinks(container,folder,open,{current=false}={}) {
  container.replaceChildren();
  let prefix='';
  for (const part of folder.split('/').filter(Boolean)) {
    prefix+=part+'/';
    const path=prefix;
    if (current && path===folder) {
      container.append(element('span',part+'/'));
      continue;
    }
    const link=button(part+'/',async()=>open(path),'folder-link');
    link.title='打开目录 '+path;
    link.setAttribute('aria-label',link.title);
    container.append(link);
  }
}
function appendWorkspaceReference(location,finish) {
  const input=$('question');
  if (input.readOnly || $('composer').hidden) return;
  if (input.value.trimStart().startsWith('!')) return notice('请先处理输入框中的直接命令。');
  const draft=input.value+(input.value && !input.value.endsWith('\n')?'\n':'')+location+' ';
  if (messageBytes(draft)>messageLimit) return notice('引用后将超出消息长度，请先缩短草稿。');
  input.value=draft;
  input.dispatchEvent(new Event('input'));
  finish();
  input.focus();
  input.setSelectionRange(draft.length,draft.length);
}
async function preview(turn,path,line,opener,files,saved,stillOpen=()=>true) {
  const searchText=files?.match;
  let target=files?.target;
  const topic = active;
  const request = ++sourceRequest;
  const manual=turn==null;
  const epoch=state.topics.find(t=>t.id===topic)?.epoch;
  const selection={base:null,edge:null};
  const fetchPage=(start,before,range)=>manual ? api('workspace_preview',{topic,epoch,path,start,before,...range}) : api('preview',{topic,turn,path,line,start,before,...range});
  const current=()=>stillOpen() && active===topic && request===sourceRequest && $('settingsPage').hidden && (!files || files.valid()) &&
    state.topics.find(t=>t.id===topic)?.epoch===epoch;
  let r = await fetchPage(searchText?line:target?.first,undefined,searchText);
  if (!current()) return;
  const resume=saved && saved.version===r.version;
  let data=r;
  if (resume) {
    if (!saved.initial) data=await fetchPage(saved.start);
    if (!current()) return;
    if (data.version!==saved.version) throw Error('文件正在变化，请重新打开。');
    Object.assign(selection,saved.selection);
  } else if (saved) {
    if (target) {
      target=null;
      files=detachedFileView(path,{});
      r=data=await fetchPage();
      if (!current()) return;
    }
    notice('文件已变化，已重新读取并清除之前的选区。');
  } else if (target) {
    if (!r.lines.length) throw Error('当前文件没有第 '+target.first+' 行。');
    if (target.last>=r.start+r.lines.length) {
      await fetchPage(target.first,undefined,{range_end:target.last,version:r.version});
      if (!current()) return;
    }
    selection.base=target.first;
    selection.edge=target.last;
  }
  let version=r.version;
  rememberSourcePosition(saved?pendingSourceTab.direction:0);
  if (sourceTabs.has(r.path) && sourceTabs.get(r.path).version!==r.version) forgetSourcePositions(r.path,r.version);
  for (const tab of sourceTabs.values()) {
    if (tab.files && !tab.files.valid()) tab.files=detachedFileView(tab.path,tab.files);
  }
  const tab={turn,path:r.path,line,files,selection,opener:opener && new WeakRef(opener),find:resume?saved.find:null};
  tab.findOptions=resume?saved.findOptions:searchText;
  tab.wrap=sourceTabs.get(r.path)?.wrap ?? false;
  setSourceWrap(tab.wrap);
  currentSource=tab;
  sourceTabs.set(r.path,tab);
  $('openAnotherSource').hidden=!!state.topics.find(t=>t.id===topic)?.archived;
  sourceOpener=opener;
  sourceMatchControls(files?.results);
  sourceFindControls(fetchPage,(data,line,match)=>{
    if (version!==data.version) forgetSourcePositions(r.path,data.version);
    version=data.version;
    selection.base=selection.edge=line;
    display(data,line,match);
  },tab);
  const prefix=$('openAnotherSource').hidden?'':r.path.slice(0,r.path.lastIndexOf('/')+1);
  folderLinks($('sourcePath'),prefix,folder=>window.browseProjectFiles('',folder));
  $('sourcePath').append(r.path.slice(prefix.length)+(target?' · '+target.lines:manual && !searchText?'':' · L'+line));
  const labels={same:'当前磁盘内容与已读片段一致。',nearby:'原引用行已有变化，在附近第 '+r.anchor+' 行找到相同片段。',
    changed:'当前引用行与已读片段不同。',removed:'原引用行已超出当前文件范围。',unknown:'显示当前磁盘内容。'};
  async function page(start,focus,before,reader) {
    const token=++sourceRequest;
    let data;
    try { data=await fetchPage(start,before); }
    catch (error) { if (token===sourceRequest) throw error; return; }
    if (active!==topic || token!==sourceRequest || !$('settingsPage').hidden || reader && !reader.open()) return;
    if (reader && data.version!==reader.version) throw Error('文件已变化，请重新打开后定位。');
    if (typeof focus==='number' && !data.lines.length) throw new Error('当前文件没有第 '+focus+' 行。');
    if (typeof focus!=='object') rememberSourcePosition();
    const changed=data.version!==version;
    version=data.version;
    if (changed) forgetSourcePositions(r.path,version);
    if (changed && selection.base!=null) {
      selection.base=selection.edge=null;
      notice('文件已变化，已清除先前的选区。');
    }
    if (typeof focus==='object' && focus) {
      if (!data.lines.length) throw new Error('文件已变化，目标行超出范围。');
      const line=focus.previous ? data.start+data.lines.length-1 : data.start;
      selection.base=changed ? line : focus.base ?? line;selection.edge=line;
      display(data,line);return true;
    }
    if (typeof focus==='number') {selection.base=focus;selection.edge=focus;}
    display(data,focus);return true;
  }
  function display(data,focus,localMatch) {
    Object.assign(tab,{version:data.version,start:data.start,initial:data===r,focus,localMatch});
    const cited=!manual && data===r;
    const searchHit=searchText && data===r;
    const found=searchHit && data.hit && {index:data.hit.index,0:data.hit.text};
    let location='「'+r.path+'」';
    const insert=button('引用文件到输入框',async()=>{
      const current=state.topics.find(t=>t.id===active);
      if (topic!==active || current?.epoch!==epoch || current.archived || !insert.isConnected || sourceDrawer.hidden) return;
      appendWorkspaceReference(location,dismissSource);
    });
    insert.hidden=!!state.topics.find(t=>t.id===topic)?.archived;
    const copyRange=button('复制选中行',async()=>{
      const {base,edge}=selection,token=sourceRequest;
      const first=Math.min(base,edge),last=Math.max(base,edge);
      const local=first>=data.start && last<data.start+data.lines.length;
      copyRange.disabled=true;
      try {
        const lines=local ? data.lines.slice(first-data.start,last-data.start+1) :
          (await fetchPage(first,undefined,{range_end:last,version:data.version})).lines;
        if (token!==sourceRequest || !copyRange.isConnected || selection.base!==base || selection.edge!==edge) return;
        try {await navigator.clipboard.writeText(lines.join('\n'));}
        catch {throw Error('无法访问剪贴板，请选中内容后复制。');}
        if (copyRange.isConnected && selection.base===base && selection.edge===edge) copyRange.textContent='已复制选中行';
      } finally {copyRange.disabled=false;}
    });
    copyRange.hidden=true;
    function setRange(first,last) {
      const label='第 '+first+(first===last?'':'–'+last)+' 行';
      location='「'+r.path+'」'+label;
      insert.textContent='引用'+label+'到输入框';
      copyRange.hidden=selection.base==null;
      copyRange.textContent='复制选中行';
      copyRange.title='复制'+label;
    }
    const previous=button('上段',()=>page(undefined,'上段',data.start));
    const next=button('下段',()=>page(data.start+data.lines.length,'下段'));
    const back=button(target?'回到指定行':searchText?'回到查找行':manual?'回到文件开头':'回到引用行',()=>preview(turn,path,line,opener,tab.files));
    previous.disabled=data.start<=1; next.disabled=!data.has_more; back.hidden=manual && !searchText && !target ? previous.disabled : data===r;
    $('sourceComparison').textContent=cited ? labels[r.comparison] || labels.unknown :
      searchHit ? (found?'当前磁盘第 '+line+' 行匹配查找文字。':'文件已变化，当前行未找到查找文字。') :
      data.lines.length ? '当前磁盘第 '+data.start+'–'+(data.start+data.lines.length-1)+' 行。' : '当前文件的这一段为空。';
    const menu=element('div','');
    menu.id='sourceMenu';
    menu.popover='auto';
    menu.setAttribute('aria-label','更多源码操作');
    const more=element('button','⋯');
    more.type='button';
    more.id='moreSource';
    more.title='更多源码操作';
    more.setAttribute('aria-label',more.title);
    more.setAttribute('aria-haspopup','menu');
    more.popoverTargetElement=menu;
    menu.append(copyRange,PersonalbotMarkdown.copyButton('复制代码片段',data.lines.join('\n')),
      PersonalbotMarkdown.copyButton(manual?'复制文件路径':'复制引用位置',manual?r.path:r.path+':'+(r.anchor ?? line)),
      button('文件改动',async()=>{
        closeSourceMenu();
        await window.operations.browseChanges('"'+r.path+'"',true);
      },'source-changes'));
    menu.ontoggle=()=>{
      if (menu.matches(':popover-open')) positionActionMenu(menu,more);
    };
    insert.className='source-insert';
    $('sourceTools').replaceChildren(previous,next,back,lineJump(n=>page(n,n)),insert,more,menu);
    if (/\.(?:py[wi]?|[cm]?[jt]s|[jt]sx)$/i.test(r.path)) {
      const symbols=button('符号',()=>showSymbols(tab,fetchPage,page),'source-symbols');
      symbols.setAttribute('aria-haspopup','dialog');
      symbols.title='查找文件符号 (Ctrl+Shift+O)';
      $('sourceTools').insertBefore(symbols,previous);
    }
    if (/\.(?:md|markdown|mdown|mkd)$/i.test(r.path) && !$('openAnotherSource').hidden) {
      const valid=()=>currentSource===tab && tab.version===data.version && active===topic &&
        state.topics.find(t=>t.id===topic)?.epoch===epoch && !sourceDrawer.hidden && $('settingsPage').hidden;
      const openSource=(name,at,open)=>{
        if (name===r.path) return page(at,at,undefined,{open,version:data.version});
        if (AttachmentUI.supportsWorkspacePreview(name)) {
          return AttachmentUI.previewWorkspace({topic,epoch},name,[name],()=>open() && valid());
        }
        const target={first:at,last:at,lines:'第 '+at+' 行'};
        return preview(null,name,at,$('plus'),detachedFileView(name,{target}),null,open);
      };
      const read=button('预览文档',()=>PersonalbotMarkdown.openDocument({topic,epoch},r.path,data.version,
        selection.edge ?? data.start,valid,openSource),'preview-document');
      read.setAttribute('aria-haspopup','dialog');
      read.title='预览 Markdown (Ctrl+Shift+V)';
      $('sourceTools').prepend(read);
    }
    if (files) $('sourceTools').prepend(button('返回文件列表',async()=>{dismissSource();tab.files.restore();}));
    const jumped=typeof focus==='number',anchor=jumped?focus:cited?r.anchor:found?line:data===r?target?.first:null;
    const crossPage=(previous,base)=>page(previous?undefined:data.start+data.lines.length,{previous,base},previous?data.start:undefined);
    const recorded=cited && r.match && {index:r.match.index,0:r.match.text};
    sourceRows(data,anchor,cited && r.comparison==='changed',selection,setRange,localMatch || found || recorded,crossPage);
    if (anchor!=null && selection.base==null) setRange(anchor,anchor);
    if (localMatch) {
      $('source').querySelector('mark')?.classList.add('file-hit');
      sourceDrawer.scrollTop=0;
    }
    else if (jumped) $('source').querySelector('.line button')?.focus();
    else if (focus) {
      const control=focus==='上段' ? previous : next;
      const fallback=back.hidden ? (control===previous?next:previous) : back;
      (control.disabled ? fallback : control).focus({preventScroll:true});
      $('source').scrollLeft=0;
    }
  }
  display(data,resume?saved.focus:null,resume?saved.localMatch:null);
  sourceDrawer.hidden=false;layoutSource();
  window.syncSourceLayout?.();
  redrawSourceTabs(!!saved);
  if (!saved) {
    files?.opened?.(r.path);
    const stepButton=files?.direction && $(files.direction>0?'nextSourceMatch':'previousSourceMatch');
    (stepButton && !stepButton.disabled ? stepButton : $('closeSource')).focus({preventScroll:true});
  }
  sourceDrawer.scrollTop=resume?saved.top:0;
  if (resume) $('source').scrollLeft=saved.left;
  else revealSourceLine();
  return true;
}
function answer(turn) {
  const result = element('div', '', 'msg markdown-answer');
  result.id = 'answer-' + turn.id;
  result.tabIndex = -1;
  const valid = new Set(turn.evidence);
  const source = turn.source_root;
  const moved = source && source !== state.topics.find(t => t.id === active)?.root;
  result.append(PersonalbotMarkdown.render(turn.answer, (path, line, markdownLabel) => {
    if (markdownLabel) {
      try {path=decodeURIComponent(path).replaceAll('\\','/');} catch {return null;}
      const root=source?.replaceAll('\\','/').replace(/\/+$/,'')+'/';
      if (source && path.toLowerCase().startsWith(root.toLowerCase())) path=path.slice(root.length);
      else path=path.replace(/^\.\//,'');
      if (/^[/\\]|[:?#\x00-\x1f]/.test(path) || path.split('/').some(part=>!part || part==='.' || part==='..')) return null;
    }
    if (!valid.has(path + '#L' + line)) return null;
    const label = path + ':' + line + (moved ? ' · 来自 ' + source : '');
    const link = button(label, () => preview(turn.id, path, Number(line),link), 'cite');
    link.title = (source || '') + ' / ' + path;
    if (markdownLabel) {
      link.replaceChildren(markdownLabel);
      link.setAttribute('aria-label',link.textContent+'，查看 '+label);
      link.title=label;
    }
    return link;
  }));
  return result;
}
const quoteSelection = $('quoteSelection');
let quoteRange;
function updateQuoteSelection() {
  const selection=window.getSelection();
  const range=selection.rangeCount===1 && !selection.isCollapsed ? selection.getRangeAt(0) : null;
  const node=range?.commonAncestorContainer;
  const answer=(node?.nodeType===Node.ELEMENT_NODE ? node : node?.parentElement)?.closest('#chat .markdown-answer:not(.stream-preview)');
  if (!answer || !range.toString().trim() || $('composer').hidden || $('question').readOnly ||
      !$('settingsPage').hidden || document.querySelector('dialog[open]')) {
    quoteRange=null;
    quoteSelection.hidden=true;
    return;
  }
  const rect=range.getBoundingClientRect(), bounds=$('chat').getBoundingClientRect();
  quoteRange=range.cloneRange();
  quoteSelection.hidden=rect.bottom<bounds.top || rect.top>bounds.bottom;
  if (quoteSelection.hidden) return;
  quoteSelection.style.left=Math.max(6,Math.min(rect.left,innerWidth-quoteSelection.offsetWidth-6))+'px';
  quoteSelection.style.top=Math.max(bounds.top,Math.min(rect.top-quoteSelection.offsetHeight-4,bounds.bottom-quoteSelection.offsetHeight))+'px';
}
document.addEventListener('selectionchange',updateQuoteSelection);
$('chat').addEventListener('scroll',()=>{if(quoteRange) updateQuoteSelection();},{passive:true});
quoteSelection.onpointerdown=e=>e.preventDefault();
function selectedQuote(range) {
  const node=range.commonAncestorContainer;
  const pre=(node.nodeType===Node.ELEMENT_NODE?node:node.parentElement)?.closest('.md-code-block pre');
  const text=range.toString();
  if (!pre || !text.trim()) return text.trim();
  let length=3;
  for (const run of text.matchAll(/`+/g)) length=Math.max(length,run[0].length+1);
  const fence='`'.repeat(length);
  return fence+(pre.dataset.language || '')+'\n'+text+(text.endsWith('\n')?'':'\n')+fence;
}
quoteSelection.onclick=()=>{
  if (!quoteRange || !$('chat').contains(quoteRange.commonAncestorContainer) || $('composer').hidden || $('question').readOnly) return;
  const text=selectedQuote(quoteRange);
  if (!text) return;
  const input=$('question');
  if (input.value.trimStart().startsWith('!')) return notice('请先处理输入框中的直接命令。');
  const draft=(input.value ? input.value+'\n\n' : '')+text.split('\n').map(line=>'> '+line).join('\n')+'\n\n';
  if (new TextEncoder().encode(draft).length>16000) return notice('引用后将超出消息长度，请选择较短的片段。');
  window.getSelection().removeAllRanges();
  quoteRange=null; quoteSelection.hidden=true;
  input.value=draft;
  input.dispatchEvent(new Event('input'));
  input.focus();
  input.setSelectionRange(draft.length,draft.length);
};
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
  menu.replaceChildren(...actions.map(([label,fn])=>button(label,async()=>{menu.hidePopover();await fn();})));
  menu.showPopover();
  positionActionMenu(menu,ev.currentTarget,ev.type==='contextmenu'?ev:null);
}
function positionActionMenu(menu,opener,point) {
  menu.setAttribute('role','menu');
  const buttons=menu.querySelectorAll(':scope > button');
  for (const item of buttons) {
    item.setAttribute('role','menuitem');
    item.tabIndex=-1;
  }
  const enabled=()=>[...buttons].filter(item=>!item.hidden && !item.disabled);
  menu.onkeydown=event=>{
    const items=enabled(),index=items.indexOf(document.activeElement);
    if (event.key==='Escape' || event.key==='Tab') {
      event.stopPropagation();
      menu.hidePopover();
      opener.focus({preventScroll:true});
      if (event.key==='Escape') event.preventDefault();
      return;
    }
    const target={ArrowDown:(index+1)%items.length,ArrowUp:(index-1+items.length)%items.length,Home:0,End:items.length-1}[event.key];
    if (target!==undefined) {event.preventDefault(); items[target].focus();}
  };
  alignActionMenu(menu,opener,point);
  enabled()[0]?.focus({preventScroll:true});
}
function alignActionMenu(menu,opener,point) {
  const rect=opener.getBoundingClientRect();
  const x=point?.clientX || rect.left;
  let y=point?.clientY || rect.bottom;
  if (!point && y+menu.offsetHeight>innerHeight-4 && rect.top>=menu.offsetHeight+4) y=rect.top-menu.offsetHeight;
  menu.style.left = Math.max(4,Math.min(x,innerWidth-menu.offsetWidth-4))+'px';
  menu.style.top = Math.max(4,Math.min(y,innerHeight-menu.offsetHeight-4))+'px';
}
function headerMenu(opener,items) {
  const menu=opener.popoverTargetElement;
  function action(label,run) {
    return button(label,async()=>{
      menu.hidePopover();
      opener.focus({preventScroll:true});
      await run();
    });
  }
  menu.onbeforetoggle=event=>{
    if (event.newState!=='open') return;
    const entries=items(action);
    if (!entries.length) return event.preventDefault();
    menu.replaceChildren(...entries);
  };
  menu.ontoggle=event=>{
    if (event.newState==='open') positionActionMenu(menu,opener);
  };
  window.addEventListener('resize',()=>{
    if (!menu.matches(':popover-open')) return;
    if (opener.offsetWidth) alignActionMenu(menu,opener);
    else menu.hidePopover();
  });
}
headerMenu($('workspaceCrumb'),action=>{
  const topic=state.topics.find(t=>t.id===active);
  if (!topic?.root) return [];
  const entries=[$('root'),PersonalbotMarkdown.copyButton('复制路径',topic.root)];
  if (!topic.archived) entries.push(
    action('浏览项目文件',()=>window.browseProjectFiles()),
    action('工作区改动',()=>window.operations.browseChanges('',true)),
    action('在此工作区新建对话',()=>createConversation(topic))
  );
  return entries;
});
headerMenu($('moreChatActions'),action=>Array.from(
  $('threadActions').querySelectorAll('button:not([hidden])'),
  control=>action(control.textContent,()=>{if (!control.hidden) control.click();})
));
function topicMenu(t,ev) {
  const actions=[
    ['重命名',()=>openRename('对话',t.title,title=>api('rename_topic',{topic:t.id,title,previous_title:t.title}))],
    [t.archived?'恢复':'归档',()=>archive(t)],
    ['删除',()=>openDelete(t)]
  ];
  if (!t.archived) {
    actions.unshift([t.pinned?'取消固定':'固定到分组顶部',async()=>{
      await api('pin_topic',{topic:t.id,pinned:!t.pinned});
      await refresh(active);
      document.querySelector('.topic-row[data-topic="'+t.id+'"] .more')?.focus({preventScroll:true});
    }]);
    actions.push(['移至其他工作区',()=>chooseWorkspace(t,true)]);
  }
  if (t.id===active && (t.origin || relatedTopics.size)) actions.push(['查看对话分支',window.openTopicFamily]);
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
function updateTopicStatus(row,open,t) {
  open.querySelector('.topic-activity')?.remove();
  delete row.dataset.activity;
  row.toggleAttribute('data-unread',!!t.unread_turn && !t.archived);
  const qualifiers=[];
  if (t.pinned && !t.archived) {
    open.classList.add('pinned-topic');
    qualifiers.push('已固定');
  }
  if (t.activity) {
    const label=t.activity==='approval' ? '等待审批' : t.activity==='input'?'等待回答':'正在处理';
    row.dataset.activity=t.activity;
    qualifiers.push(label);
    const indicator=element('span',label,'topic-activity');
    indicator.setAttribute('aria-hidden','true');
    (open.querySelector('.recent-title') || open).prepend(indicator);
  }
  if (row.hasAttribute('data-unread')) qualifiers.push('有未读更新');
  if (open.classList.contains('recent-topic')) qualifiers.push(t.root || '独立对话');
  open.title=[t.title,...qualifiers].join(' · ');
  if (qualifiers.length) open.setAttribute('aria-label',open.title);
  else open.removeAttribute('aria-label');
}
function topicRow(t,recentNames) {
  const row=element('div','','topic-row');
  row.dataset.topic=t.id;
  const open=button(t.title,()=>select(t.id),t.id===active?'active':'');
  if (recentNames) {
    const name=t.root ? recentNames.get(t.root) : '独立对话';
    open.classList.add('recent-topic');
    open.replaceChildren(element('span',t.title,'recent-title'),element('small',name,name===t.root?'recent-path':''));
  }
  updateTopicStatus(row,open,t);
  if (t.id===active) open.setAttribute('aria-current','page');
  open.oncontextmenu=e=>topicMenu(t,e);
  open.onkeydown=e=>{if(e.key==='ContextMenu' || (e.shiftKey && e.key==='F10')) topicMenu(t,e)};
  const more=element('button','⋯','more');
  more.type='button';
  more.setAttribute('aria-haspopup','menu');
  more.setAttribute('aria-label','对话操作「'+t.title+'」');
  more.onclick=e=>topicMenu(t,e);
  row.append(open,more);
  return row;
}
const sidebarLimits=new Map();
function renderTopicRows(list,items,key,recentNames) {
  const limit=sidebarLimits.get(key) || 30;
  const shown=items.slice(0,limit);
  const selected=items.find(t=>t.id===active);
  if (selected && !shown.includes(selected)) shown.push(selected);
  list.replaceChildren(...shown.map(t=>topicRow(sidebarTopicById.get(t.id),recentNames)));
  if (shown.length<items.length) {
    const more=button('更多对话（'+(items.length-shown.length)+'）',async()=>{
      const next=items.slice(limit).find(t=>t.id!==active);
      sidebarLimits.set(key,limit+30);
      renderSidebar();
      if (next) $('topicNavigation').querySelector('[data-topic="'+next.id+'"] button')?.focus();
    },'more-topics');
    list.append(more);
  }
}
let creatingChat=false;
async function createConversation(source) {
  if (creatingChat || pendingSelection) return;
  const before=selectionWrite;
  creatingChat=true;
  try {
    const args={root:source?.root};
    if (source?.id) Object.assign(args,{from_topic:source.id,epoch:source.epoch});
    const id=await api('new',{...args,activate:false});
    if (before!==selectionWrite) {
      await refresh(active);
      return;
    }
    if (source?.root) collapsed.delete(source.root);
    if (await select(id)) $('question').focus();
  } finally {
    creatingChat=false;
  }
}
const topicView=$('topicView');
try {
  if (localStorage.getItem('personalbot-topic-view')==='recent') topicView.value='recent';
} catch {}
topicView.onchange=()=>{
  try { localStorage.setItem('personalbot-topic-view',topicView.value); } catch {}
  if (state) {
    renderSidebar();
    revealCurrentTopic();
  }
};
function revealCurrentTopic() {
  $('conversationList').querySelector('[aria-current="page"]')?.scrollIntoView({block:'nearest'});
}
let sidebarOrder=[];
async function stepConversation(direction) {
  if (pendingSelection || creatingChat) return;
  const current=sidebarOrder.indexOf(active);
  const next=current<0 ? sidebarOrder[0] : sidebarOrder[current+direction];
  if (!next) return;
  const target=sidebarTopicById.get(next);
  if (target.root) collapsed.delete(target.root);
  if (!await select(next)) return;
  ($('composer').hidden?$('title'):$('question')).focus({preventScroll:true});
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
  const recent=groups.size>0 && topicView.value==='recent';
  $('projectSection').hidden=!groups.size;
  $('independentSection').hidden=recent || !independent.length;
  $('archiveSection').hidden=!archived.length;
  if (archived.some(t=>t.id===active)) $('archiveSection').open=true;
  const pinnedFirst=(a,b)=>b.pinned-a.pinned;
  const archiveSection=$('archiveSection');
  function drawArchives() {
    if (archiveSection.open) renderTopicRows($('archives'),archived,'archived');
    else $('archives').replaceChildren();
  }
  archiveSection.ontoggle=drawArchives;
  drawArchives();
  const duplicates=new Map();
  for (const root of groups.keys()) {
    const label=workspaceName(root).toLowerCase();
    duplicates.set(label,(duplicates.get(label)||0)+1);
  }
  if (recent) {
    const items=state.topics.filter(t=>!t.archived).sort(pinnedFirst);
    const names=new Map();
    for (const root of groups.keys()) {
      const name=workspaceName(root);
      names.set(root,duplicates.get(name.toLowerCase())>1?root:name);
    }
    sidebarOrder=items.map(t=>t.id);
    $('topics').replaceChildren();
    renderTopicRows($('projects'),items,'recent',names);
    return;
  }
  renderTopicRows($('topics'),independent.sort(pinnedFirst),'independent');
  sidebarOrder=[];
  $('projects').replaceChildren(...Array.from(groups,([key,group])=>{
    const box=element('div','','workspace'), heading=element('div','','group-heading');
    const root=group[0].root, name=workspaceName(root);
    group.sort(pinnedFirst);
    for (const topic of group) sidebarOrder.push(topic.id);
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
      if (expanded) renderTopicRows(rows,group,key); else rows.replaceChildren();
    }
    renderFold();
    const add=button('＋',()=>createConversation(group[0]),'group-add');
    add.setAttribute('aria-label','在「'+name+'」中新建对话');
    heading.append(toggle,add);
    box.append(heading);
    if (duplicates.get(name.toLowerCase())>1) box.append(element('div',root,'group-path'));
    box.append(rows);
    return box;
  }));
  for (const topic of independent) sidebarOrder.push(topic.id);
}
let chatScope, completedCount = 0, completedId, lastTurnView, sidebarKey, activityKey, sidebarTopics;
let sidebarTopicById;
let topicLayoutKey, topicActivityKey, renderedTopicLayout;
function reusableQuestion(turn,topic) {
  return turn.origin==='local' && !topic.archived && turn.source_root===topic.root;
}
function reuseQuestion(turn,topic) {
  const input=$('question'),current=state.topics.find(t=>t.id===active);
  if (active!==topic.id || current?.epoch!==topic.epoch || !reusableQuestion(turn,current) ||
      input.readOnly || $('composer').hidden) return;
  if (input.value || AttachmentUI.hasFiles(active)) return notice('请先处理输入框中的草稿或附件。');
  if (historical) showLatest();
  if (turn.attachments?.length) AttachmentUI.reuse(topic.id,turn.attachments);
  input.value=turn.question;input.dispatchEvent(new Event('input'));input.focus();
  input.setSelectionRange(input.value.length,input.value.length);
}
function revisionAllowed(text) {
  return !text.startsWith('!') && (!text.startsWith('/') || /^\/plan(?:\s|$)/.test(text) && !/^\/plan\s+\/resume(?:\s|$)/.test(text));
}
function editRevision(turn) {
  const topic=state.topics.find(t=>t.id===active);
  if (!topic || active!==turn.topic || !reusableQuestion(turn,topic)) return;
  const dialog=$('revisionEditor'),form=$('revisionForm'),input=$('revisionText'),hint=$('revisionHint');
  const files=$('revisionFiles'),list=files.querySelector('div'),send=$('sendRevision'),cancel=$('cancelRevision');
  const key=revisionPrefix+topic.id+':'+turn.id;
  const model=state.connection.config.model,stamp=state.connection.stamp;
  const originals=(turn.attachments || []).filter(file=>!file.draft);
  let pending;
  try {pending=JSON.parse(sessionStorage.getItem(key));} catch {}
  function remember(item) {
    pending=item;
    try {
      if (item) sessionStorage.setItem(key,JSON.stringify(item));
      else sessionStorage.removeItem(key);
    } catch {}
  }
  const notes=turn.inputs?.filter(note=>note.status==='included').map(note=>'用户补充：'+note.text) || [];
  input.value=pending?.text ?? [turn.question,...notes].join('\n\n');
  list.replaceChildren();
  files.hidden=!originals.length;
  for (const file of originals) {
    const label=element('label',''),check=element('input','');
    check.type='checkbox';check.value=file.id;
    check.checked=pending?pending.attachments.includes(file.id):true;
    label.append(check,element('span',file.name));list.append(label);
  }
  $('revisionContext').textContent='新分支会保留这条提问之前已完成的问答。'+
    (topic.root?'使用「'+workspaceName(topic.root)+'」的当前文件，修改需重新批准。':'原对话和草稿会保留。');
  $('revisionModel').textContent=model || '未选择模型';
  $('revisionModel').title=state.connection.config.base || '';
  function validate() {
    const text=input.value.trim(),excess=messageBytes(text)-messageLimit;
    let error='';
    if (!model) error='请先选择模型。';
    else if (!text) error='请输入改写后的提问。';
    else if (!revisionAllowed(text)) error='改写支持普通提问和 /plan 规划。';
    else if (text==='/plan') error='请在 /plan 后写下要规划的任务。';
    else if (excess>0) error='超出 '+excess+' 字节，请缩短后发送。';
    send.disabled=!!error;
    hint.textContent=error || (pending?'上次发送待确认，再次发送前会先核对分支。':'');
  }
  function lock(busy) {
    input.readOnly=files.disabled=cancel.disabled=send.disabled=busy;
    if (!busy) validate();
  }
  input.oninput=validate;
  files.onchange=validate;
  dialog.oncancel=event=>{if (input.readOnly) event.preventDefault();};
  const received=()=>api('revision_received',{topic:topic.id,turn:turn.id,submission_id:pending.submission_id});
  form.onsubmit=async function submit(event) {
    event.preventDefault();
    if (send.disabled || input.readOnly || !dialog.open || active!==topic.id) return;
    const attachments=Array.from(list.querySelectorAll('input:checked'),check=>Number(check.value));
    const text=input.value.trim();
    lock(true);
    try {
      let child=pending && await received();
      if (form.onsubmit!==submit || !dialog.open || active!==topic.id || pendingSelection) return;
      if (child && (text!==pending.text || JSON.stringify(attachments)!==JSON.stringify(pending.attachments))) {
        remember(null);lock(false);
        hint.textContent='上一次改写已创建分支。要另发当前内容，请再次点击发送。';
        return;
      }
      if (!child) {
        const args={topic:topic.id,turn:turn.id,epoch:topic.epoch,text,attachments,model_stamp:stamp};
        const same=pending && pending.text===text && pending.epoch===topic.epoch && pending.model_stamp===stamp &&
          JSON.stringify(pending.attachments)===JSON.stringify(attachments);
        remember({...args,submission_id:same?pending.submission_id:crypto.randomUUID()});
        try {child=await api('revise_turn',pending);}
        catch (error) {
          if (error.status>=400 && error.status<500) {remember(null);throw error;}
          child=await received().catch(()=>null);
          if (!child) throw Error('暂时无法确认是否已发送。连接恢复后再点发送，会先核对记录。');
        }
      }
      if (form.onsubmit!==submit) return;
      remember(null);
      if (!dialog.open || active!==topic.id || pendingSelection) return;
      dialog.close();
      if (await select(child)) $('question').focus();
    } catch (error) {
      if (form.onsubmit!==submit || !dialog.open) {notice(error);return;}
      lock(false);
      hint.textContent=error.message;
    }
  };
  lock(false);
  dialog.showModal();
  input.focus();input.setSelectionRange(input.value.length,input.value.length);
}
const turnClock=new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const turnDate=new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
function elapsedTime(start,end) {
  const seconds=Math.max(0,Math.floor(end-start));
  if (!seconds) return '不足 1 秒';
  const hours=Math.floor(seconds/3600),minutes=Math.floor(seconds/60)%60;
  if (hours) return hours+' 小时 '+minutes+' 分';
  if (minutes) return minutes+' 分 '+seconds%60+' 秒';
  return seconds+' 秒';
}
function drawQuestion(turn,topic) {
  const entry=element('div','','question-entry');
  const message=element('div',turn.question,'msg user');
  message.id='question-'+turn.id;
  message.tabIndex=-1;
  if (turn.origin==='restore') {
    message.className='tool restore-result';
    entry.append(message);
    return entry;
  }
  if (turn.question.length>800 || turn.question.split('\n',9).length===9) {
    const details=element('details','','long-question'),summary=element('summary','');
    const first=Array.from(turn.question.trimStart()).slice(0,230).join('').split('\n').slice(0,3).join('\n');
    summary.append(element('span',first,'question-preview'),element('span','展开提问','expand-question'),
      element('span','收起提问','collapse-question'));
    details.append(summary,message);entry.append(details);
  } else entry.append(message);
  const actions=element('div','','answer-actions question-actions');
  actions.append(PersonalbotMarkdown.copyButton('复制提问',turn.question));
  if (reusableQuestion(turn,topic)) {
    const edit=button('放回输入框',async()=>reuseQuestion(turn,topic));
    edit.title='将提问与原始附件放入草稿，编辑后可再次发送';
    actions.append(edit);
  }
  entry.append(actions);
  return entry;
}
const relatedTopics=new Map();
function branchKind(origin) {
  return origin.revised?'改写':origin.branched?'分支':'续聊';
}
async function openRelatedTopic(topic,turn) {
  await select(topic,{resumeReading:false});
  if (active!==topic || pendingSelection) return;
  const current=state.topics.find(t=>t.id===topic);
  if (current) await focusQuestion({topic,epoch:current.epoch},turn);
}
function relatedButton(actions,turn) {
  const matches=relatedTopics.get(turn);
  let control=actions.querySelector('.related-topics');
  if (!matches) {
    control?.remove();
    return;
  }
  if (!control) {
    control=element('button','','related-topics');
    control.type='button';
    control.setAttribute('aria-haspopup','menu');
    control.onclick=event=>{
      const parent=active;
      const choices=relatedTopics.get(turn).map(child=>{
        const kind=branchKind(child.origin);
        const title=child.title.replace(/^(分支|续聊) · /,'');
        const text=kind+' #'+child.id+' · '+title+(child.archived?'（已归档）':'');
        return [text,async()=>{
          if (active===parent && !pendingSelection) await openRelatedTopic(child.id,child.origin.turn);
        }];
      });
      showActionMenu(event,'从这条回复继续的对话',choices);
    };
    actions.append(control);
  }
  control.textContent='相关对话 · '+matches.length;
}
function indexRelatedTopics() {
  const turns=new Set(relatedTopics.keys());
  relatedTopics.clear();
  for (const child of state.topics) {
    if (child.origin?.source_topic!==active) continue;
    const turn=child.origin.source_turn;
    if (!relatedTopics.has(turn)) relatedTopics.set(turn,[]);
    relatedTopics.get(turn).push(child);
    turns.add(turn);
  }
  for (const turn of turns) {
    const actions=$('answer-'+turn)?.nextElementSibling;
    if (actions?.classList.contains('answer-actions')) relatedButton(actions,turn);
  }
}
function retryControls(turn) {
  const row=element('div','','retry-actions');
  const retry=button('重试',async()=>{
    if (active!==turn.topic || state.turns.at(-1)?.id!==turn.id) return;
    retry.disabled=true;
    try {await send(true);}
    finally {retry.disabled=false;}
  });
  row.append(retry);
  if (!turn.retry_at) return row;
  const at=new Date(turn.retry_at*1000);
  const remaining=element('time','');
  remaining.dateTime=at.toISOString();
  remaining.title='建议重试时间 '+at.toLocaleString();
  function tick() {
    const seconds=Math.ceil((at.getTime()-Date.now())/1000);
    if (seconds<=0) {
      remaining.remove();
      return;
    }
    const hours=Math.floor(seconds/3600),minutes=Math.floor(seconds/60)%60;
    remaining.textContent=(hours?hours+' 小时 ':'')+(minutes?minutes+' 分 ':'')+seconds%60+' 秒';
    setTimeout(()=>{if (remaining.isConnected) tick();},1000);
  }
  const change=button('切换模型',()=>openModelPicker());
  change.setAttribute('aria-haspopup','dialog');
  row.append(change,remaining);
  tick();
  return row;
}
function choosePlan(topic,turn,keepDraft=false) {
  const input=$('question');
  if (active!==topic.id || topic.archived || input.readOnly || $('composer').hidden) return false;
  if (!keepDraft && (input.value || AttachmentUI.hasFiles(active))) {
    notice('请先处理输入框里的草稿或附件。');
    return false;
  }
  let draft=input.value;
  const prefix=/^\s*\/implement(?=\s|$)(?:\s+#[1-9][0-9]{0,18}(?=\s|$))?[ \t]?/.exec(draft);
  if (prefix) draft=draft.slice(prefix[0].length);
  else if (/^\s*[!/]/.test(draft)) {
    notice('请先处理输入框里的命令。');
    return false;
  }
  const next='/implement #'+turn+' '+draft;
  if (messageBytes(next)>messageLimit) {
    notice('加入计划后超过消息长度限制，请先缩短草稿。');
    return false;
  }
  input.value=next;
  input.dispatchEvent(new Event('input'));
  input.focus();
  return true;
}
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
  if (state.quote?.turn===turn.id) {
    const ref=state.quote, parent=state.topics.find(t=>t.id===ref.source_topic);
    part('origin',parent?.title,box=>{
      const label=(ref.revised?'改写自':ref.branched?'分支来自':'引用自')+'「'+(parent?.title || ref.source_title)+'」第 '+ref.source_turn+' 轮';
      if (!parent) { box.append(element('small',label+' · 原对话已删除','quote-origin')); return; }
      box.append(button(label,()=>openRelatedTopic(ref.source_topic,ref.source_turn),'quote-origin'));
    });
  }
  part('question',turn.question,box=>box.append(drawQuestion(turn,topic)));
  const questionActions=view.rows.get('question').nodes[0].querySelector('.question-actions');
  if (questionActions && (turn.started_at || turn.has_usage)) {
    const existing=questionActions.querySelector('.turn-status');
    if (turn.status==='running') existing?.remove();
    else if (!existing) {
      const when=turn.started_at*1000;
      const details=button(when?turnClock.format(when):'本轮用量',()=>openStatus(turn),'turn-status');
      details.title=(when?turnDate.format(when)+' · ':'')+'查看本轮详情';
      details.setAttribute('aria-label','查看第 '+turn.id+' 轮详情'+(when?'，'+turnDate.format(when):''));
      details.setAttribute('aria-haspopup','dialog');
      details.setAttribute('aria-controls','chatStatus');
      questionActions.prepend(details);
    }
  }
  if (turn.status==='done' && turn.answer && reusableQuestion(turn,topic) && revisionAllowed(turn.question.trim())) {
    const actions=questionActions;
    if (!actions.querySelector('.revise-question')) {
      const revise=button('改写并分支',async()=>editRevision(turn),'revise-question');
      revise.setAttribute('aria-haspopup','dialog');
      revise.setAttribute('aria-controls','revisionEditor');
      actions.append(revise);
    }
  }
  if (turn.inputs?.length) part('inputs',JSON.stringify(turn.inputs),box=>{
    const labels={pending:turn.tool_wait?'等待当前操作结束':'等待本次模型调用结束',ready:'准备加入下一次请求',included:'已加入模型请求',unused:'未采用'};
    for (const note of turn.inputs) {
      const row=element('div','','turn-input');
      row.id='input-'+note.id; row.tabIndex=-1;
      row.append(element('small','本轮补充 · '+labels[note.status]),element('span',note.text));
      if (note.status==='unused' && !topic.archived && topic.root===turn.source_root) {
        row.append(button('放回草稿',async()=>{
          const input=$('question');
          if (active!==turn.topic || input.readOnly) return;
          if (input.value) return notice('请先处理输入框中的草稿。');
          input.value=note.text; input.dispatchEvent(new Event('input')); input.focus();
        }));
      }
      box.append(row);
    }
  });
  if (turn.attachments?.length) {
    part('attachments', JSON.stringify(turn.attachments), box => AttachmentUI.links(box,turn,topic.id));
  }
  const plan = turn.events.findLast(ev=>ev.tool==='update_plan' && ev.status==='done' && ev.plan)?.plan;
  if (plan) {
    part('plan',JSON.stringify([plan,turn.status]),box=>window.operations.plan(plan,box,view,turn.status==='running'));
  }
  const activity = turn.events.filter(ev=>!ev.direct && (ev.tool==='run_terminal' || ev.tool.startsWith('cli_') ||
    ['edit_files','read_file','search_text','find_files','list_directory'].includes(ev.tool)));
  const activitySet=new Set(activity);
  if (activity.length) {
    part('activity',true,box=>{view.updateActivity=window.operations.activity(box);});
    view.updateActivity(activity,turn,topic.root);
  }
  turn.events.forEach((ev,index) => {
    if (ev.tool==='update_plan' && ev.status!=='error') return;
    const running = turn.status === 'running';
    const elapsed = running && ev.workspace && !ev.ended ? Math.round(Date.now()/1000 - ev.started) : null;
    if (activitySet.has(ev)) {
      const activeControls=running && ev.run_id && !ev.ended && ev.status==='running';
      const failed=window.operations.failed(ev);
      if (!failed && !(ev.card && running) && !activeControls && !(ev.artifact_id && (ev.deliverables?.length || !turn.source_root))) return;
      const recovered=failed && turn.events.slice(index+1).some(next=>next.tool===ev.tool &&
        (ev.path || ev.command) && (next.path || next.command)===(ev.path || ev.command) &&
        next.status==='done' && !next.exit_code);
      part(index,JSON.stringify([ev,running,elapsed,recovered]),box=>{
        if ((ev.card && running) || activeControls) window.operations.render(ev,turn,box,true);
        else if (failed && !recovered) box.append(element('p',window.operations.failure(ev),'tool'));
        if(ev.artifact_id && (ev.deliverables?.length || !turn.source_root)) window.terminalDownload(box,ev,turn);
      });
      return;
    }
    part(index, JSON.stringify([ev, (ev.card || ev.direct || ev.run_id || ev.tool==='request_user_input') ? running : null, elapsed]), box => {
      if (window.operations) {
        window.operations.render(ev,turn,box,!!ev.card && !ev.direct);
        window.renderWebSources?.(box,ev);
      } else {
        const label = {running:'执行中',done:'已完成',error:'失败'}[ev.status];
        box.append(element('div',label+' · '+ev.tool+' '+(ev.path || '')+' '+(ev.detail || ''),'tool'));
      }
    });
  });
  if (turn.preview_text) {
    part('stream',turn.model_wait,box=>{
      view.stream=element('div','','msg markdown-answer stream-preview');
      view.stream.setAttribute('aria-label','生成中的回复');
      view.stream.setAttribute('aria-busy','true');
      view.streamText=null;
      box.append(view.stream);
    });
    if (view.streamText!==turn.preview_text) {
      PersonalbotMarkdown.render(turn.preview_text,null,view.stream);
      view.streamText=turn.preview_text;
    }
  } else {
    view.stream=null;
    view.streamText=null;
  }
  const acting=turn.events.some(ev=>['running','approval','input'].includes(ev.status));
  if (turn.status==='running' && turn.attempt && !turn.model_wait && (acting || turn.stopping)) {
    part('stop-step',JSON.stringify([turn.attempt,turn.stopping]),box=>{
      if (turn.stopping) {box.append(element('p','已请求停止，正在结束当前操作。','tool'));return;}
      const stop=button('停止本轮',()=>requestTurnStop(topic.id,turn,stop));
      stop.title='停止后续步骤。已完成的操作会保留。';
      box.append(stop);
    });
  }
  if (turn.status==='running' && !acting && !turn.stopping && (turn.origin==='channel' || !turn.question.startsWith('!'))) {
    part('waiting', JSON.stringify([turn.model_wait,!!turn.preview_text,turn.call_progress]), box => {
      const progress=turn.call_progress;
      const count=turn.model_wait && progress ? ' · 第 '+(progress.completed+1)+' / '+progress.limit+' 次调用' : '';
      const row = element('p',(turn.preview_text ? '正在回复…' : '等待模型回复…')+count,'tool');
      if (turn.started_at) {
        view.elapsed=element('span','','turn-elapsed');
        row.append(view.elapsed);
      }
      if (turn.model_wait) {
        const stop=button('停止等待',()=>requestTurnStop(topic.id,turn,stop));
        row.append(' ', stop);
      }
      box.append(row);
    });
  }
  if (turn.answer) {
    part('answer', JSON.stringify([turn.answer, turn.evidence, turn.source_root]), box => {
      const copy = PersonalbotMarkdown.copyButton('复制回复', turn.answer);
      copy.className = 'copy-answer';
      const actions=element('div','','answer-actions');
      actions.append(copy);
      if (turn.status==='done' && turn.origin!=='quote' && /^\/plan(?:\s|$)/.test(turn.question)
          && !topic.archived && topic.root===turn.source_root) {
        actions.append(button('按此方案继续',async()=>{
          choosePlan(topic,turn.id);
        },'implement-plan'));
      }
      if (turn.status==='done' && (turn.origin!=='local' || !turn.question.startsWith('!'))) {
        function continueFromHere(branch) {
          let requestId;
          const control=button(branch?'从这里分支':'在新对话中继续',async()=>{
            const current=state.topics.find(t=>t.id===active);
            if (current?.id!==turn.topic || control.disabled) return;
            control.disabled=true;
            try {
              requestId ||= crypto.randomUUID();
              const child=await api(branch?'branch_turn':'quote_turn',{topic:current.id,turn:turn.id,epoch:current.epoch,request_id:requestId});
              requestId=null;
              if (active!==current.id || pendingSelection) return;
              await select(child);
              if (active===child) $('question').focus();
            } finally {control.disabled=false;}
          },branch?'branch-answer':'quote-answer');
          control.title=branch?'将截至这条回复的已完成问答带入新对话':'把这轮问题和回复带入新对话';
          return control;
        }
        actions.append(continueFromHere(false));
        if (state.has_earlier || historical || turn.id!==state.turns[0]?.id) actions.append(continueFromHere(true));
        if (relatedTopics.has(turn.id)) relatedButton(actions,turn.id);
      }
      box.append(answer(turn), actions);
    });
  }
  const edits = turn.events.filter(ev=>ev.changes?.length && ev.status==='done');
  if (edits.length) part('changes',JSON.stringify(edits.map(ev=>ev.changes)),box=>window.operations.review(edits,turn,box));
  if (turn.detail) part('detail', turn.detail, box => box.append(element('p',turn.detail)));
  if (turn.origin==='local' && !topic.archived && topic.root===turn.source_root &&
      ['stopped','error'].includes(turn.status) && !turn.question.trimStart().startsWith('!') &&
      (!turn.question.trimStart().startsWith('/') || /^\/(?:implement|continue)(?:\s|$)/.test(turn.question)) &&
      turn.events.some(ev=>ev.effect || ev.status==='done' && ev.tool!=='project_guidance')) {
    part('resume-task',true,box=>{
      const control=button('接着处理',async()=>{
        const input=$('question');
        if (active!==topic.id || input.readOnly || $('composer').hidden) return;
        if (input.value || AttachmentUI.hasFiles(active)) return notice('请先处理输入框里的草稿或附件。');
        input.value='/continue #'+turn.id+' ';
        input.dispatchEvent(new Event('input'));
        input.focus();
      },'resume-task');
      control.title='把接续命令放入草稿，发送时带入原要求、执行计划和写回记录';
      box.append(control);
    });
  }
  if (turn.status==='partial' && turn.answer && !topic.archived && topic.root===turn.source_root &&
      ['channel','local'].includes(turn.origin) && !/^(?:!|\/init(?:\s|$))/.test(turn.question)) {
    part('continue',true,box=>{
      const resume=button('续写回复',async()=>{
        const input=$('question');
        if (active!==topic.id || input.readOnly || $('composer').hidden) return;
        if (input.value || AttachmentUI.hasFiles(active)) return notice('请先处理输入框中的草稿或附件。');
        const mode=turn.question.match(/^\/(?:plan|review)(?=\s|$)/)?.[0];
        if (historical) showLatest();
        input.value=(mode ? mode+' ' : '')+'/resume #'+turn.id+' 请从中断处继续。';
        input.dispatchEvent(new Event('input'));
        input.focus();
      },'resume-reply');
      resume.setAttribute('aria-label','续写第 '+turn.id+' 轮回复');
      resume.title='将续写请求放入草稿，发送时带上原始要求和回复末段';
      box.append(resume);
    });
  }
  if (last && turn.origin!=='channel' && !topic.archived && turn.status==='error' && topic.root===turn.source_root
      && !turn.events.some(ev=>ev.effect)) {
    part('retry', turn.retry_at ?? 0, box => box.append(retryControls(turn)));
  }
  for (const block of old.values()) block.nodes.forEach(node => node.remove());
}
const loadedHistory=new Map();
let historical=null,historyVersion=0;
function showHistory(page) {
  historical=page;
  renderHistory(state.topics.find(t=>t.id===active),$('chat'));
  $('chat').scrollTop=page ? 0 : $('chat').scrollHeight;
  updateHistoryNavigation();
}
function showLatest() {
  historyVersion++;
  showHistory(null);
  $('chat').focus({preventScroll:true});
}
$('returnToLive').onclick=showLatest;
async function navigateHistory(direction) {
  if (!historical) return;
  if (direction==='after' && !historical.has_later) {
    showLatest();
    $('chat').scrollTop=0;
    return;
  }
  const topic=active, request=++historyVersion;
  const anchor=(direction==='before' ? historical.turns[0] : historical.turns.at(-1)).id;
  const page=await api('history_page',{topic,anchor,direction,before:state.turns[0].id,defer_diffs:true});
  if (topic===active && request===historyVersion && page.turns.length) showHistory(page);
}
$('previousHistory').onclick=()=>navigateHistory('before').catch(notice);
$('nextHistory').onclick=()=>navigateHistory('after').catch(notice);
function focusQuestion(scope,turn,attachment) {
  return focusTurnElement(scope,turn,attachment?'attachment-'+attachment:'question-'+turn);
}
async function focusTurnElement(scope,turn,id) {
  const valid=()=>scope.topic===active && state.topics.find(t=>t.id===active)?.epoch===scope.epoch &&
    $('settingsPage').hidden && !document.querySelector('dialog[open]');
  if (!valid()) return;
  if (!$(id) && historical) showLatest();
  if (!$(id)) await loadEarlier(turn);
  if (!valid()) return;
  const question=$(id);
  if (!question) return notice('此消息已变化，请重新打开记录。');
  const fold=question.closest('.long-question');
  if (fold) fold.open=true;
  question.focus({preventScroll:true});
  question.scrollIntoView({block:'start'});
}
async function loadEarlier(include) {
  const topic=active, before=state.turns[0]?.id;
  if (!state.has_earlier || !before) return;
  const request=++historyVersion;
  const page=await api('earlier_turns',{topic,before,include,defer_diffs:true});
  if (active!==topic || state.turns[0]?.id!==before || request!==historyVersion) return;
  if (page.historical) return showHistory(page);
  state.has_earlier=page.has_earlier;
  if (page.turns.length) {
    const chat=$('chat'), oldHeight=chat.scrollHeight, oldTop=chat.scrollTop;
    const fragment=document.createDocumentFragment(), current=state.topics.find(t=>t.id===topic);
    for (const turn of page.turns) {
      const start=document.createComment('turn '+turn.id);
      fragment.append(start);
      updateTurn({id:turn.id,start,rows:new Map()},turn,current,false);
    }
    state.turns=page.turns.concat(state.turns);
    completedCount+=page.turns.length;
    completedId=state.turns[completedCount-1].id;
    loadedHistory.set(topic,state.turns[0].id);
    $('olderMessages').after(fragment);
    $('olderMessages').hidden=!page.has_earlier;
    chat.scrollTop=oldTop+chat.scrollHeight-oldHeight;
  } else $('olderMessages').hidden=true;
}
function renderHistory(topic, chat) {
  const turns = historical?.turns || state.turns;
  $('startActions').hidden=!!turns.length || !!topic.archived;
  $('historyPageBar').hidden=!historical;
  if (historical) {
    $('previousHistory').disabled=!historical.has_earlier;
    $('nextHistory').textContent=historical.has_later ? '下一页' : '近期消息';
  }
  const sourceTitle=state.quote && state.topics.find(t=>t.id===state.quote.source_topic)?.title;
  const scope = JSON.stringify([topic.id,topic.root,topic.epoch,topic.archived,historical?.turns[0]?.id,sourceTitle]);
  if (scope !== chatScope || (completedCount && turns[completedCount-1]?.id !== completedId)
      || (lastTurnView && turns[completedCount]?.id !== lastTurnView.id)) {
    chat.replaceChildren();
    chatScope = scope;
    completedCount = 0;
    lastTurnView = null;
  }
  if (!turns.length) {
    if (!chat.firstChild) chat.append(element('p',topic.root?'想先了解项目的哪一部分？':'从一个问题开始','empty'));
    $('startWorkspace').textContent=topic.root?'浏览文件':'选择工作区';
    $('startWorkspace').setAttribute('aria-controls',topic.root?'workspaceFiles':'project');
    return;
  }
  if (!historical && state.has_earlier && !$('olderMessages')) {
    const earlier=button('加载更早消息',async()=>{
      earlier.disabled=true;
      try { await loadEarlier(); } finally {earlier.disabled=false;}
    });
    earlier.id='olderMessages';
    chat.prepend(earlier);
  }
  if (chat.firstElementChild?.classList.contains('empty')) chat.firstElementChild.remove();
  for (let i = completedCount; i < turns.length; i++) {
    const turn = turns[i], last = i === turns.length-1;
    if (!lastTurnView) {
      const start = document.createComment('turn ' + turn.id);
      chat.append(start);
      lastTurnView = {id:turn.id, start, rows:new Map()};
    }
    const isLast=last && !historical;
    const timed=turn.status==='running' && turn.events.some(event=>event.workspace && !event.ended);
    if (timed || lastTurnView.rendered!==turn || lastTurnView.isLast!==isLast) {
      updateTurn(lastTurnView, turn, topic, isLast);
      lastTurnView.rendered=turn;
      lastTurnView.isLast=isLast;
    }
    if (turn.status==='running' && turn.started_at && lastTurnView.elapsed?.isConnected) {
      const now=Date.now()/1000;
      const value=now-turn.started_at>=1?' · 已用 '+elapsedTime(turn.started_at,now):'';
      if (lastTurnView.elapsed.textContent!==value) lastTurnView.elapsed.textContent=value;
    }
    if (!last) {
      completedCount = i + 1;
      completedId = turn.id;
      lastTurnView = null;
    }
  }
}
const readingPositions = new Map();
function saveReading() {
  const chat=$('chat'), turns=historical?.turns || state?.turns;
  if (!turns?.length || !chat.clientHeight) return;
  let position=null;
  if (historical || !nearLatest(chat)) {
    const top=chat.getBoundingClientRect().top;
    const entry=i=>$('question-'+turns[i].id)?.closest('.question-entry');
    let low=0,high=turns.length;
    while (low+1<high) {
      const mid=Math.floor((low+high)/2),node=entry(mid);
      if (!node) return;
      if (node.getBoundingClientRect().top<=top) low=mid; else high=mid;
    }
    const node=entry(low);
    if (!node) return;
    position={turn:turns[low].id,epoch:state.topics.find(t=>t.id===active).epoch,
      offset:Math.round(top-node.getBoundingClientRect().top),expanded:!!node.querySelector('.long-question[open]')};
    $('answer-'+position.turn)?.querySelectorAll('.md-code-block pre').forEach((pre,i)=>{
      if (pre.hidden) (position.foldedCode ??=[]).push(i);
      if (pre.classList.contains('wrap-code')) (position.wrappedCode ??=[]).push(i);
    });
  }
  readingPositions.set(active,position);
  const key='personalbot-reading:'+active;
  try {
    if (position) sessionStorage.setItem(key,JSON.stringify(position)); else sessionStorage.removeItem(key);
  } catch {}
}
function readingFor(topic) {
  let p=readingPositions.get(topic.id);
  if (p===undefined) {
    try {p=JSON.parse(sessionStorage.getItem('personalbot-reading:'+topic.id));} catch {}
  }
  return p?.epoch===topic.epoch && Number.isSafeInteger(p.turn) && p.turn>0 && Number.isFinite(p.offset) ? p : null;
}
function resumePosition(p) {
  const chat=$('chat'),node=p && $('question-'+p.turn)?.closest('.question-entry');
  if (!node) {chat.scrollTop=chat.scrollHeight;return;}
  const folded=node.querySelector('.long-question');
  if (p.expanded && folded) folded.open=true;
  if (Array.isArray(p.foldedCode) || Array.isArray(p.wrappedCode)) {
    const blocks=$('answer-'+p.turn)?.querySelectorAll('.md-code-block');
    if (blocks && Array.isArray(p.foldedCode)) {
      for (const i of p.foldedCode) if (Number.isInteger(i) && blocks[i]) PersonalbotMarkdown.foldCode(blocks[i],true);
    }
    if (blocks && Array.isArray(p.wrappedCode)) {
      for (const i of p.wrappedCode) if (Number.isInteger(i)) blocks[i]?.querySelector('button[aria-pressed=false]')?.click();
    }
  }
  const turns=historical?.turns || state.turns,index=turns.findIndex(t=>t.id===p.turn);
  const next=turns[index+1] && $('question-'+turns[index+1].id)?.closest('.question-entry');
  const top=node.getBoundingClientRect().top;
  const offset=next ? Math.min(p.offset,next.getBoundingClientRect().top-top-1) : p.offset;
  chat.scrollTop+=top-chat.getBoundingClientRect().top+offset;
}
window.addEventListener('pagehide',saveReading);
$('chat').addEventListener('scrollend',saveReading);
function nearLatest(chat) {
  return chat.scrollHeight - chat.scrollTop - chat.clientHeight < 55;
}
function updateHistoryNavigation() {
  $('latestMessage').hidden = !!historical || nearLatest($('chat'));
}
const markingRead=new Set();
async function markVisibleTurn() {
  if (!state || document.hidden || historical || pendingSelection || !$('settingsPage').hidden ||
      document.querySelector('dialog[open]') || !nearLatest($('chat'))) return;
  const topic=active, turn=state.topics.find(t=>t.id===topic)?.unread_turn;
  if (!turn || turn!==state.turns.at(-1)?.id || markingRead.has(topic)) return;
  markingRead.add(topic);
  try {
    await api('mark_read',{topic,turn});
    if (active===topic) await refresh(active,undefined,true);
  } catch { }
  finally { markingRead.delete(topic); }
}
$('chat').addEventListener('scroll',()=>{updateHistoryNavigation(); void markVisibleTurn();}, {passive:true});
document.addEventListener('close',()=>requestAnimationFrame(markVisibleTurn),true);
new ResizeObserver(()=>{
  const chat=$('chat');
  if (!chat.clientHeight) return;
  if (!historical && $('latestMessage').hidden && $('matchNav').hidden && !chat.contains(document.activeElement)) {
    chat.scrollTop=chat.scrollHeight;
  }
  updateHistoryNavigation();
}).observe($('chat'));
$('latestMessage').onclick = () => {
  const chat = $('chat');
  chat.scrollTop = chat.scrollHeight;
  chat.focus({preventScroll:true});
  updateHistoryNavigation();
};
function render(previousTopic,position) {
  window.applyReadingSizes?.(state.reading_sizes,state.reading_width,state.reading_theme);
  $('sendShortcut').value=state.send_shortcut;
  $('sendShortcut').title=state.send_shortcut==='ctrl_enter' ? 'Enter 换行' : 'Shift + Enter 换行';
  const chat = $('chat');
  const following = nearLatest(chat);
  const switched = previousTopic !== active;
  if (switched) window.clearMessageMatches?.(active);
  const t = state.topics.find(v=>v.id===active);
  $('title').textContent=t.title;
  const model=state.connection.config;
  window.syncModelPicker?.();
  const meter=$('contextUsage'),usage=state.context_usage;
  meter.hidden=!usage;
  if (usage) {
    const percent=Math.floor(100*usage.used/usage.budget)+'%';
    meter.textContent='上下文 '+percent;
    meter.style.setProperty('--context-used',percent);
    meter.title='第 '+usage.turn+' 轮最近一次请求使用 '+usage.used.toLocaleString()+' / '+usage.budget.toLocaleString()+' 字节本机上下文预算';
    meter.setAttribute('aria-label',meter.title+'，查看会话状态');
  }
  $('topicModel').textContent=model.model || '选择模型';
  $('topicModel').title=(state.connection.profile===null?'跟随默认模型':'此对话的模型')+
    (model.model?' · '+model.model+' · '+model.base:'')+(model.reasoning_effort?' · 推理 '+model.reasoning_effort:'');
  $('topicModel').setAttribute('aria-label',$('topicModel').title+'，切换对话模型');
  const crumb=$('workspaceCrumb');
  crumb.hidden=!t.root;
  crumb.firstElementChild.textContent=t.root ? workspaceName(t.root) : '';
  crumb.title=t.root || '';
  crumb.setAttribute('aria-label','工作区 '+crumb.textContent);
  $('title').title=t.title;
  $('root').title=t.root || '';
  $('root').textContent=t.root || '独立对话';
  $('showChangeHistory').hidden=!t.root;
  $('showTopicFiles').hidden=!state.has_attachments;
  $('showQuestionIndex').hidden=!state.has_earlier && state.turns.length<2;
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
  renderQueued(t.archived);
  if (sidebarTopics!==state.topics) {
    sidebarTopics=state.topics;
    sidebarTopicById=new Map(sidebarTopics.map(t=>[t.id,t]));
    topicLayoutKey=JSON.stringify(sidebarTopics.map(({activity,unread_turn,...topic})=>topic));
    topicActivityKey=JSON.stringify(sidebarTopics.filter(t=>t.activity || t.unread_turn).map(t=>[t.id,t.activity,t.unread_turn]));
  }
  const nextSidebarKey = JSON.stringify([active,state.workspace_names]);
  const layoutChanged=renderedTopicLayout!==topicLayoutKey;
  if (layoutChanged || sidebarKey!==nextSidebarKey || activityKey!==topicActivityKey) {
    const unread=state.topics.filter(item=>!item.archived && item.unread_turn).length;
    $('unreadTopics').hidden=!unread;
    $('unreadTopics').textContent=unread+' 未读';
    window.syncTopicResults?.();
  }
  if (switched || layoutChanged) indexRelatedTopics();
  if (sidebarKey !== nextSidebarKey || layoutChanged) {
    if (switched && t.root) collapsed.delete(t.root);
    renderSidebar();
    if (switched) revealCurrentTopic();
    if (!$('archivedChats').hidden) renderArchivedChats();
    window.syncMatchTopics?.();
    sidebarKey = nextSidebarKey;
    renderedTopicLayout=topicLayoutKey;
  } else if (activityKey!==topicActivityKey) {
    for (const row of $('topicNavigation').querySelectorAll('.topic-row')) {
      const topic=sidebarTopicById.get(Number(row.dataset.topic));
      if (row.dataset.activity!==topic.activity || row.hasAttribute('data-unread')!==!!(topic.unread_turn && !topic.archived))
        updateTopicStatus(row,row.firstElementChild,topic);
    }
  }
  activityKey=topicActivityKey;
  window.updateApprovalTopics?.();
  const focusedControl = chat.contains(document.activeElement) ? document.activeElement : null;
  renderHistory(t, chat);
  AttachmentUI.render(active,state.connection.config);
  if (focusedControl?.isConnected && document.activeElement!==focusedControl) focusedControl.focus({preventScroll:true});
  composerState();
  if (switched) resumePosition(position);
  else if (following) chat.scrollTop = chat.scrollHeight;
  updateHistoryNavigation();
  if (t.unread_turn) requestAnimationFrame(markVisibleTurn);
}
let syncFailures = 0;
async function refresh(id, selection, poll=false, resumeReading=true) {
  if ((poll && document.hidden) || (pendingSelection && selection !== pendingSelection)) return;
  const version=++generation;
  clearTimeout(timer);
  let s;
  const previewBase=state && id===active ? state.turns.at(-1) : null;
  try {
    const from = poll && state && id === active ? state.turns.at(-1)?.id : undefined;
    const include=id===active ? state?.turns[0]?.id : loadedHistory.get(id);
    s = await api('state',{topic:id,from_turn:from,recent:true,include,recover_selection:!selection || selection.restore===true,
      defer_diffs:true,read_marks:true,usage_meter:true,known_catalog:state?.catalog_stamp,
      known_queue:id===active?state?.queue_stamp:undefined,known_tail:from?state?.tail_stamp:undefined,
      known_preview:previewBase?.preview_cursor || {}});
  } catch (error) {
    if (version !== generation) return;
    if (!selection && state && !document.hidden && id === active && (error instanceof TypeError || error.status >= 500)) {
      syncFailures++;
      $('syncStatus').hidden = false;
      $('syncStatus').textContent = '连接中断，正在重试…';
      const delay = Math.min(1000 * 2 ** Math.min(syncFailures - 1, 4), 15000);
      timer = setTimeout(() => refresh(id,undefined,poll).catch(notice), delay);
    }
    throw error;
  }
  if (version!==generation) return;
  if (!s.topics && s.catalog_stamp===state?.catalog_stamp) s.topics=state.topics;
  if (s.queue_stamp && s.active===active && s.queue_stamp===state?.queue_stamp) {
    s.followup=state.followup;
    if (state.remaining_followups) s.remaining_followups=state.remaining_followups;
  }
  const take=pendingTake(s.active);
  if (take && !sending.has(s.active) && !take.confirmed) {
    const received=await api('submission_received',{topic:s.active,submission_id:take.id}).catch(()=>null);
    if (version!==generation) return;
    if (received) finishTake(s.active,take);
    else if (received===false) {
      if ([s.followup,...(s.remaining_followups || [])].some(row=>row?.revision===take.revision)) take.retry=true;
      else saveTake(s.active,null);
    }
  }
  const tail=s.turns.at(-1);
  if (tail?.preview_append!==undefined && previewBase?.model_wait===tail.model_wait) {
    tail.preview_text=previewBase.preview_text+tail.preview_append;
    delete tail.preview_append;
  }
  syncFailures = 0;
  $('syncStatus').hidden = true;
  const oldTopic = state?.topics.find(t=>t.id===active);
  const newTopic = s.topics.find(t=>t.id===s.active);
  const switching=active!==s.active;
  let position=switching && resumeReading ? readingFor(newTopic) : null, savedPage;
  if (position && s.turns.length && position.turn<s.turns[0].id && s.has_earlier) {
    try {
      savedPage=await api('history_page',{topic:s.active,anchor:position.turn,direction:'around',before:s.turns[0].id,defer_diffs:true});
    } catch(error) {
      position=null;
      if (error.status!==400 && version===generation) notice(error);
    }
    if (version!==generation) return;
  }
  if (switching && oldTopic) saveReading();
  if (oldTopic && (oldTopic.id!==newTopic.id || oldTopic.epoch!==newTopic.epoch || oldTopic.archived!==newTopic.archived)) {
    closeSuggestions();
    $('workspaceAccess').hidePopover();
    $('chatTools').hidePopover();
    if ($('topicFinder').open && $('topicMatches').getAttribute('role')==='listbox') $('topicFinder').close();
    historyVersion++;
    historical=null;
    if ($('chatStatus').open) $('chatStatus').close();
    if ($('questionIndex').open) $('questionIndex').close();
    if ($('revisionEditor').open) $('revisionEditor').close();
    if ($('attachmentPreview').open) $('attachmentPreview').close();
    if ($('topicFiles').open) $('topicFiles').close();
    if ($('tableReader').open) $('tableReader').close();
    if ($('restoreReview').open) $('restoreReview').close();
    if ($('changeReview').open) $('changeReview').close();
    if ($('changeHistory').open) $('changeHistory').close();
    if ($('workspaceFiles').open) $('workspaceFiles').close();
    if ($('modelPicker').open) $('modelPicker').close();
    dismissSource();
  }
  if (s.active !== active) {
    $('question').value = readDraft(s.active);
    $('directNet').checked = false;
  } else if (state.topics.find(t=>t.id===active)?.root !== s.topics.find(t=>t.id===active)?.root) {
    $('directNet').checked = false;
  }
  let changed = true;
  if (s.from_turn != null && s.active === active && state.turns.at(-1)?.id === s.from_turn) {
    const {turns: previous, topics: previousTopics, followup: oldHead, remaining_followups: oldTail, ...oldMeta} = state;
    delete s.from_turn;
    s.has_earlier=state.has_earlier;
    const {turns: updated, topics: updatedTopics, followup: newHead, remaining_followups: newTail, ...newMeta} = s;
    let sameTail=false;
    if (updated.length===1 && s.tail_stamp===state.tail_stamp && !Object.hasOwn(tail,'events')) {
      const {question,answer,events,evidence,detail,preview_text,...oldLive}=previous.at(-1);
      const {preview_text:preview,...newLive}=tail;
      sameTail=preview===preview_text && JSON.stringify(oldLive)===JSON.stringify(newLive);
      Object.assign(tail,{question,answer,events,evidence,detail});
    }
    changed = !sameTail || JSON.stringify(oldMeta) !== JSON.stringify(newMeta);
    s.turns = sameTail ? previous : previous.slice(0,-1).concat(updated);
  } else if (s.active===active && s.has_earlier && state.turns[0]?.id<s.turns[0]?.id) {
    const prefix=state.turns.filter(turn=>turn.id<s.turns[0].id);
    s.turns=prefix.concat(s.turns);
    s.has_earlier=state.has_earlier;
  }
  const previousTopic = active;
  if (switching || (selection && !resumeReading)) historical=savedPage || null;
  if (navigationScope && (history.state?.scope!==navigationScope || history.state.topic!==s.active)) {
    const entry={scope:navigationScope,topic:s.active};
    if (selection && !selection.restore && s.topics.some(t=>t.id===previousTopic)) history.pushState(entry,'');
    else history.replaceState(entry,'');
  }
  state=s; active=s.active; if(changed || selection || !s.channels_active || s.turns.at(-1)?.status==="running") render(previousTopic,position);
  if (document.hidden) return;
  if (s.turns.at(-1)?.status==='running' || (s.followup && !s.followup.held)) {
    const last=s.turns.at(-1);
    const waiting=last?.status==='running' && !last.model_wait && !last.stopping &&
      last.events.some(e=>e.status==='approval' || (e.status==='input' && !e.response));
    timer=setTimeout(()=>refresh(active,undefined,true).catch(notice),waiting?2500:300);
  }
  else if(s.channels_active || s.topics.some(topic=>topic.activity)) timer=setTimeout(()=>refresh(active,undefined,true).catch(notice),2500);
}
function saveSubmission(topic,item) {
  if (item) pendingSubmissions.set(topic,item); else pendingSubmissions.delete(topic);
  try {
    if (item) sessionStorage.setItem(submissionPrefix+topic,JSON.stringify(item));
    else sessionStorage.removeItem(submissionPrefix+topic);
  } catch {}
}
async function submitMessage(topic,epoch,text,files,directNetwork,retry,last,queue,steer,modelStamp,paused) {
  const content=JSON.stringify([epoch,text,files,directNetwork,retry,retry?last?.id:null,steer?last?.id:null,modelStamp]);
  const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(content));
  const signature=Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('');
  let item=pendingSubmissions.get(topic);
  if (!item) {
    try { item=JSON.parse(sessionStorage.getItem(submissionPrefix+topic)); } catch {}
  }
  const received=()=>api('submission_received',{topic,submission_id:item.id});
  if (item && await received()) {
    saveSubmission(topic,null);
    if (signature!==item.signature) notice('上一次发送已确认。当前草稿已保留，可再次点击发送。');
    return signature===item.signature;
  }
  if (item?.signature!==signature) {
    item={id:crypto.randomUUID(),signature,action:steer?'steer_wait':queue?'queue_followup':'chat',
          turn:last?.id,token:steer?last.model_wait || last.tool_wait:undefined,paused};
    saveSubmission(topic,item);
  }
  const args={topic,epoch,text,submission_id:item.id};
  if (modelStamp) args.model_stamp=modelStamp;
  if (item.action!=='chat' || retry) args.turn=item.turn;
  if (item.action==='steer_wait') args.token=item.token;
  if (item.action==='queue_followup' && item.paused) args.paused=true;
  if (item.action==='chat') Object.assign(args,{files,retry,direct_network:directNetwork});
  try {
    await api(item.action,args);
  } catch (error) {
    if (error.status>=400 && error.status<500) {
      saveSubmission(topic,null);
      if (topic===active) await refresh(topic).catch(()=>{});
      throw error;
    }
    if (!await received().catch(()=>false)) throw Error('尚未确认消息是否送达。请在连接恢复后再点发送，工作台会先核对记录。');
  }
  saveSubmission(topic,null);
  return true;
}
async function send(retry=false, generatedText, steer=false) {
  const topic=active;
  if (!state || sending.has(topic)) return;
  const epoch=state.topics.find(t=>t.id===topic).epoch;
  const fromComposer=!retry && generatedText === undefined;
  const text=retry?'':generatedText ?? $('question').value;
  const local=localCommand(text);
  if (fromComposer && local) {
    if (local.workspace && !state.topics.find(t=>t.id===topic)?.root) return notice('请先选择工作区，再查看项目文件或对话改动。');
    const query=text.trim().slice(local.name.length+1).trim();
    if (query && !local.args) return notice('请单独输入 /'+local.name+' 打开'+local.action+'。');
    if (query && (/[\r\n]/.test(query) || Array.from(query).length>local.limit)) return notice('请输入不超过 '+local.limit+' 个字符的单行'+(local.name==='model'?'关键词':'路径')+'。');
    await local.open(query);
    if (active===topic && $('question').value===text && $(local.dialog).open) {
      $('question').value='';
      storeDraft(topic,'');
      composerState();
    }
    return;
  }
  if (fromComposer && !text.trim() && !AttachmentUI.hasFiles(topic)) return;
  if (fromComposer && /^\/init(?:\s|$)/.test(text.trimStart())) {
    if (!state.topics.find(t=>t.id===topic)?.root) return notice('请先选择工作区，再初始化项目约定。');
    if (AttachmentUI.hasFiles(topic)) return notice('请单独发送 /init 和文字要求，先移除附件。');
  }
  if (fromComposer && text.trim()==='/plan' && !AttachmentUI.hasFiles(topic)) return notice('请填写要规划的任务。');
  if (!retry && messageBytes(text)>messageLimit) {
    composerState();
    return notice('消息超过 16,000 字节，请缩短后再发送。');
  }
  const direct_network=fromComposer && text.trimStart().startsWith('!') && $('directNet').checked;
  const last = state.turns.at(-1);
  const paused=!!state.followup?.paused;
  const queue = last?.status === 'running' || paused;
  if (steer && !canSteer(last,text)) return;
  if (!steer && queue && (!fromComposer || !canQueue(text))) return;
  if (fromComposer) storeDraft(topic, text);
  sending.add(topic);
  composerState();
  setAddMenu(false);
  try {
    const connection=state.connection;
    const files=fromComposer && !queue ? await AttachmentUI.prepare(topic,connection.config) : [];
    const stamp=steer || (!queue && text.startsWith('!')) ? undefined : connection.stamp;
    const accepted=await submitMessage(topic,epoch,text,files,direct_network,retry,last,queue,steer,stamp,paused);
    if (accepted && fromComposer) {
      AttachmentUI.clear(topic);
      if (readDraft(topic) === text) {
        storeDraft(topic, '');
        if (active === topic && $('question').value === text) {
          $('question').value='';
          $('directNet').checked=false;
        }
      }
    }
    if (active===topic) {
      if (historical) showLatest();
      await refresh(topic);
    }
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
function canQueue(text) {
  return text.trim() && !text.trimStart().startsWith('!') && !state.turns.at(-1)?.stopping &&
    (!state.followup?.held || state.followup.paused) && !AttachmentUI.hasFiles(active);
}
function canRedirectWait(last) {
  const progress=last?.call_progress;
  return last?.origin==='local' && last.status==='running' && !last.stopping && !!(last.model_wait || last.tool_wait) &&
    (!progress || progress.completed+Number(!!last.model_wait)<progress.limit);
}
function canSteer(last,text) {
  return canRedirectWait(last) && text.trim() &&
    !/^[!/]/.test(text.trimStart()) && !AttachmentUI.hasFiles(active) && !last.inputs?.some(n=>n.status==='pending');
}
$('steerWait').onclick=()=>send(false,undefined,true).catch(notice);
let queueChoicesKey;
function selectedFollowup() {
  return state.remaining_followups?.find(item=>item.revision===$('queuedChoice').value) || state.followup;
}
function renderQueued(archived) {
  const first=state.followup,choice=$('queuedChoice'),rest=state.remaining_followups;
  $('queuedMessage').hidden=!first || !!archived;
  if (!first || archived) return;
  choice.hidden=!rest?.length;
  $('queuedText').hidden=!choice.hidden;
  if (!choice.hidden) {
    const items=[first,...rest],key=items.map(item=>item.revision).join(',');
    if (queueChoicesKey!==key) {
      const previous=choice.value;
      choice.replaceChildren(...items.map((item,i)=>new Option((i+1)+' · '+item.text.slice(0,64),item.revision)));
      if (items.some(item=>item.revision===previous)) choice.value=previous;
      queueChoicesKey=key;
    }
  }
  const item=selectedFollowup();
  $('queuedStatus').textContent=(item.paused?'已暂停':item.held?'已暂存':'待发送')+(rest?.length?' · '+(rest.length+1):'');
  const pause=$('pauseQueue');
  pause.hidden=!!first.held && !first.paused;
  pause.textContent=first.paused?'继续队列':'暂停队列';
  pause.title=first.paused?'依次发送所有待发消息':'当前回复会继续，后续消息等你恢复再发送';
  $('queuedText').textContent=item.text;
  $('queuedText').title=choice.title=item.text;
  $('queuedReason').hidden=!item.held || !item.reason;
  $('queuedReason').textContent=item.reason || '';
}
$('queuedChoice').onchange=()=>renderQueued(false);
$('pauseQueue').onclick=async()=>{
  const topic=active,epoch=state.topics.find(t=>t.id===topic)?.epoch;
  if (sending.has(topic) || !state.followup || $('pauseQueue').hidden) return;
  sending.add(topic);
  composerState();
  try {
    await api('set_queue_paused',{topic,epoch,queue_stamp:state.queue_stamp,paused:!state.followup.paused});
  } catch(error) {notice(error);}
  finally {
    sending.delete(topic);
    if (active===topic) await refresh(topic).catch(notice);
    composerState();
  }
};
$('editQueued').onclick=()=>{
  const item=selectedFollowup(),topic=active,epoch=state.topics.find(t=>t.id===topic)?.epoch;
  if (!item || sending.has(topic)) return;
  const dialog=$('queueEditor'),input=$('queueEditText'),save=$('saveQueueEdit'),hint=$('queueEditHint');
  const steer=$('steerQueued'),last=state.turns.at(-1);
  const order=$('queuePosition'),items=[state.followup,...(state.remaining_followups || [])];
  const initial=items.indexOf(item)+1,stamp=state.queue_stamp;
  const others=items.filter(entry=>entry!==item);
  $('queuePositionLabel').hidden=!others.length || items.some(entry=>entry.held && !entry.paused);
  order.replaceChildren(...items.map((entry,i)=>{
    const after=i ? '在「'+others[i-1].text.replace(/\s+/g,' ').slice(0,30)+'」之后' : '最先发送';
    return new Option('第 '+(i+1)+' 条 · '+after,String(i+1));
  }));
  order.value=String(initial);
  const moved=()=>Number(order.value)!==initial;
  steer.hidden=item.held || !canRedirectWait(last) || last.id!==item.after_turn ||
    last.model_stamp!==state.connection.stamp || last.inputs?.some(note=>note.status==='pending')===true;
  let receipt,submitted;
  input.value=item.text;
  function validate() {
    const text=input.value.trim(),excess=messageBytes(text)-messageLimit;
    let error='';
    if (!text) error='请填写消息。';
    else if (text.startsWith('!')) error='直接命令不能排队。';
    else if (localCommand(text)) error='请在主输入框直接使用本机命令。';
    else if (text==='/plan') error='请填写要规划的任务。';
    else if (excess>0) error='已超出 '+excess+' 字节。';
    save.disabled=!!error || (text===item.text && !moved());
    steer.disabled=!!error || text.startsWith('/') || moved();
    const placement=moved()?'保存后将排在第 '+order.value+' 位。':'保存后保留原顺序。';
    const status=item.paused?placement+'队列已暂停。':item.held?'保存后仍会暂存，取回后可自行发送。':placement+'编辑期间队列会继续发送。';
    hint.textContent=error || status;
  }
  input.oninput=validate;
  order.onchange=validate;
  dialog.oncancel=event=>{if (input.readOnly) event.preventDefault();};
  async function apply(promote) {
    if ((promote ? steer.hidden || steer.disabled : save.disabled) || input.readOnly) return;
    if (active!==topic) {hint.textContent='当前对话已变化，可以复制文字后关闭。';return;}
    input.readOnly=order.disabled=steer.disabled=save.disabled=$('closeQueueEdit').disabled=true;
    try {
      const args={topic,epoch,revision:item.revision,text:input.value};
      let revision;
      if (promote) {
        if (submitted!==input.value) {submitted=input.value;receipt=crypto.randomUUID();}
        try {
          await api('steer_wait',{...args,turn:last.id,token:last.model_wait || last.tool_wait,submission_id:receipt});
        } catch(error) {
          if (error.status>=400 && error.status<500) throw error;
          if (!await api('submission_received',{topic,submission_id:receipt}).catch(()=>false))
            throw Error('尚未确认本轮补充是否送达，可以保留文字并重试。');
        }
      } else {
        if (moved()) Object.assign(args,{position:Number(order.value),queue_stamp:stamp});
        revision=await api('edit_followup',args);
      }
      dialog.close();
      if (active===topic) {
        await refresh(topic).catch(notice);
        if (revision && active===topic && state.remaining_followups?.some(row=>row.revision===revision)) {
          $('queuedChoice').value=revision;renderQueued(false);
        }
      }
    } catch(error) {
      validate();hint.textContent=error.message;
    } finally {input.readOnly=order.disabled=$('closeQueueEdit').disabled=false;}
  }
  $('queueEditForm').onsubmit=event=>{event.preventDefault();apply(false);};
  steer.onclick=()=>apply(true);
  validate();dialog.showModal();input.focus();
};
function pendingTake(topic) {
  if (!pendingTakes.has(topic)) {
    let pending;
    try {pending=JSON.parse(sessionStorage.getItem(takePrefix+topic));} catch {}
    pendingTakes.set(topic,pending || null);
  }
  return pendingTakes.get(topic);
}
function saveTake(topic,take) {
  pendingTakes.set(topic,take);
  try {
    if (take) sessionStorage.setItem(takePrefix+topic,JSON.stringify(take));
    else sessionStorage.removeItem(takePrefix+topic);
  } catch {}
}
function finishTake(topic,take) {
  const draft=topic===active ? $('question').value : readDraft(topic);
  if (draft && draft!==take.text) {
    saveTake(topic,{...take,confirmed:true});
    return;
  }
  storeDraft(topic,take.text);
  if (active===topic) $('question').value=take.text;
  saveTake(topic,null);
}
$('recoverTaken').onclick=()=>{
  const take=pendingTake(active);
  if (!take || sending.has(active)) return;
  if ($('question').value) return notice('请先处理输入框里的草稿。');
  if (!take.confirmed) return take.retry ? removeQueued(true,take) : refresh(active).catch(notice);
  finishTake(active,take);
  composerState();
  $('question').focus();
};
async function removeQueued(restore,item=selectedFollowup()) {
  const topic=active;
  if (!item || sending.has(topic) || (restore && $('question').value)) return;
  const prior=pendingTake(topic);
  if (restore && prior && (prior.confirmed || prior.revision!==item.revision))
    return notice('请先核对上一次取回的消息。');
  const take=restore ? prior || {id:crypto.randomUUID(),revision:item.revision,text:item.text} : null;
  if (take) saveTake(topic,take);
  sending.add(topic);
  composerState();
  try {
    await api('remove_followup',{topic,revision:item.revision,submission_id:take?.id});
    if (take) {
      finishTake(topic,take);
      if (active===topic) $('question').focus();
    }
  } catch (error) {
    if (take && error.status>=400 && error.status<500) saveTake(topic,null);
    if (!take || !pendingTake(topic)) notice(error);
  }
  finally {
    sending.delete(topic);
    if (active===topic) await refresh(active).catch(notice);
    composerState();
  }
}
$('takeQueued').onclick=()=>removeQueued(true);
$('cancelQueued').onclick=()=>removeQueued(false);
const messageLimit=16000;
const messageEncoder=new TextEncoder();
function messageBytes(text) {
  return messageEncoder.encode(text.trim()).length;
}
function draftMode(text) {return /^(\s*)\/(plan|review)(?=$|\s)[ \t]?/u.exec(text);}
function changeDraftMode() {
  const input=$('question'),mode=draftMode(input.value);
  if ($('composer').hidden || input.readOnly || (!mode && /^[!/]/.test(input.value.trimStart()))) return;
  const prefix=mode ? mode[1] : '/plan ',skip=mode?.[0].length || 0;
  const value=prefix+input.value.slice(skip);
  if (!mode && messageBytes(value)>messageLimit) return notice('加入规划命令后超出消息长度，请先缩短草稿。');
  const shift=prefix.length-skip,start=Math.max(0,input.selectionStart+shift),end=Math.max(0,input.selectionEnd+shift);
  setAddMenu(false);
  input.value=value;input.focus();input.setSelectionRange(start,end);input.dispatchEvent(new Event('input'));
}
$('planDraftAction').onclick=changeDraftMode;
$('readOnlyMode').onclick=changeDraftMode;
$('startPlan').onclick=changeDraftMode;
$('startAttach').onclick=()=>AttachmentUI.choose();
$('startWorkspace').onclick=()=>{
  if (state.topics.find(t=>t.id===active)?.root) window.browseProjectFiles();
  else $('chooseWorkspace').click();
};
function focusPendingAction(kind) {
  if (historical) showLatest();
  const heading=$('chat').querySelector(kind==='input'?'.plan-question:has(textarea) h3':'.approval-card h3');
  if (!heading) {notice('这项请求已经处理。');$('title').focus();return;}
  heading.tabIndex=-1;
  heading.focus({preventScroll:true});
  heading.scrollIntoView({block:'center'});
}
$('pendingAction').onclick=()=>focusPendingAction($('pendingAction').dataset.kind);
function composerState() {
  const busy=sending.has(active);
  const text=$('question').value;
  const mode=draftMode(text),modeLabel=mode?.[2]==='plan'?'只读规划':'只读审阅';
  $('access').parentElement.hidden=!!mode;
  const modeButton=$('readOnlyMode');
  modeButton.hidden=!mode;
  if (mode) {
    modeButton.textContent=modeLabel+' ×';modeButton.disabled=busy;
    modeButton.title='退出'+modeLabel+'，保留草稿';modeButton.setAttribute('aria-label',modeButton.title);
  }
  $('planDraftAction').hidden=mode?.[2]==='review' || (!mode && /^[!/]/.test(text.trimStart()));
  $('planDraftAction').textContent=mode?'退出只读规划':'只读规划';
  const size=text.length>=4800 ? messageBytes(text) : 0;
  const tooLong=size>messageLimit, lengthHint=$('messageLength');
  lengthHint.hidden=size<14400;
  lengthHint.textContent=lengthHint.hidden ? '' : tooLong ? '已超出 '+(size-messageLimit)+' 字节，请缩短后发送。'
    : '还可输入 '+(messageLimit-size)+' 字节';
  $('question').setAttribute('aria-invalid',String(tooLong));
  const direct=$('question').value.trimStart().startsWith('!') && !$('composer').hidden;
  $('directNetOption').hidden=!direct;
  if (!direct) $('directNet').checked=false;
  $('question').readOnly=busy;
  $('plus').disabled=busy;
  $('startActions').inert=busy;
  $('startPlan').disabled=!!mode || /^[!/]/.test(text.trimStart());
  $('pendingFiles').inert=busy;
  const take=pendingTake(active),recover=$('recoverTaken');
  recover.hidden=!take || busy || $('composer').hidden;
  if (take) recover.textContent=take.confirmed?'放回已取回的文字':take.retry?'重试取回':'核对取回状态';
  $('takeQueued').disabled=busy || !!$('question').value || !!take?.confirmed;
  $('cancelQueued').disabled=busy;
  $('pauseQueue').disabled=busy;
  $('editQueued').disabled=busy;
  $('queuedChoice').disabled=busy;
  $('takeQueued').title=$('question').value ? '请先处理输入框里的草稿' : '移出队列并放回输入框';
  const last=state.turns.at(-1),running=last?.status==='running';
  const pending=running && !last.stopping && last.events.find(ev=>ev.card || ev.status==='input');
  const pendingButton=$('pendingAction');
  const steering=canSteer(last,text);
  pendingButton.hidden=!pending;
  if (pending) {
    pendingButton.dataset.kind=pending.status==='input'?'input':'approval';
    pendingButton.textContent=pending.status==='input'?'去回答':'查看审批';
  }
  const local=localCommand(text);
  const paused=!!state.followup?.paused;
  const queue=(running || paused) && !local && !!canQueue($('question').value);
  $('steerWait').hidden=!steering;
  $('steerWait').title=last?.tool_wait?'当前操作结束后跳过本批剩余操作，带上补充要求继续':'在下一次模型请求中采用这条补充，沿用本轮权限';
  $('steerWait').disabled=busy || tooLong;
  $('send').classList.toggle('queue-send',queue);
  const stop=running && last.origin==='local' && !text.trim() && !AttachmentUI.hasFiles(active) &&
    (last.model_wait || last.stopping || (last.attempt && last.events.some(ev=>['running','approval','input'].includes(ev.status))));
  const sendButton=$('send');
  sendButton.classList.toggle('stop-send',!!stop);
  sendButton.type=stop?'button':'submit';
  if (stop) {
    const label=last.stopping?'正在停止':last.model_wait?'停止生成':'停止本轮';
    sendButton.setAttribute('aria-label',label);sendButton.title=label;
    sendButton.disabled=busy || last.stopping || stoppingTurns.has(last.id);
    const topic=active;
    sendButton.onclick=()=>requestTurnStop(topic,last,sendButton).catch(notice);
    return;
  }
  sendButton.onclick=null;
  const action=local ? '查看'+local.action : paused?'加入队列':queue?'回复后发送':'发送';
  $('send').setAttribute('aria-label',action);
  const shortcut=state.send_shortcut==='ctrl_enter'?'Ctrl + Enter':'Enter';
  $('send').title=action+'（'+shortcut+'）';
  if (paused && !queue && !local && (text.trim() || AttachmentUI.hasFiles(active))) $('send').title='请先继续队列或取回待发消息。';
  $('send').disabled=busy || tooLong || (!local && AttachmentUI.hasMissing(active)) || ((running || paused) && !queue && !local) ||
    (text.trim()==='/plan' && !AttachmentUI.hasFiles(active)) ||
    (!$('question').value.trim() && !AttachmentUI.hasFiles(active));
}
function form(id,action) {
  $(id).onsubmit=e=>{e.preventDefault();action().catch(notice)};
}
form('composer',()=>send());
$('question').addEventListener('input',()=>{
  storeDraft(active, $('question').value);
  if (state) composerState();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Tab') $('question').classList.add('keyboard-focus');
}, true);
document.addEventListener('pointerdown', () => $('question').classList.remove('keyboard-focus'), true);
$('question').onkeydown=e=>{
  if (e.key!=='Enter' || e.shiftKey || e.altKey || e.isComposing || e.keyCode===229) return;
  if (state?.send_shortcut==='ctrl_enter' && !e.ctrlKey && !e.metaKey) return;
  e.preventDefault();
  if (!e.repeat) $('composer').requestSubmit();
};

const commands = [
    {name:'help',label:'查看快捷键与输入框命令',action:'快捷键与命令',dialog:'workbenchHelp',open:()=>openHelp($('question'))},
    {name:'status',label:'查看当前模型、工作区和用量',action:'会话状态',dialog:'chatStatus',open:openChatStatus},
    {name:'model',args:'[关键词]',label:'选择对话模型和推理强度',action:'对话模型',dialog:'modelPicker',limit:200,open:query=>openModelPicker(query)},
    {name:'files',args:'[路径]',label:'浏览项目文件，支持 路径:行号',workspace:true,limit:500,
      action:'项目文件',dialog:'workspaceFiles',open:query=>window.browseProjectFiles(query)},
    {name:'diff',args:'[路径]',label:'查找本对话写回的文件改动',workspace:true,limit:260,
      action:'对话改动',dialog:'changeHistory',open:query=>window.operations.browseChanges(query)},
    {name:'plan',args:'任务',label:'为任务制定只读实施计划'},
    {name:'init',args:'[要求]',label:'检查项目并新建 AGENTS.md，保留已有约定',workspace:true},
    {name:'implement',args:'[#轮次]',label:'实施当前工作区的已完成计划'},
    {name:'continue',args:'#轮次 [补充要求]',label:'接续中断的本机任务，先核对已有进度'},
    {name:'resume',args:'#轮次 [补充要求]',label:'从指定的未完成回复续写，规划和审阅请点原回复下方的续写按钮'},
    {name:'review',args:'[#轮次 或 #起点..#终点]',label:'只读审阅助手写回的文件改动'},
    {name:'compact', label:'压缩当前对话上下文'},
    {name:'dream', label:'整理当前范围的记忆'},
    {name:'dream-log',args:'[版本号]',label:'查看记忆版本差异'},
    {name:'dream-restore',args:'版本号',label:'按版本号预览恢复'},
    {name:'dream-prompt', label:'查看记忆整理提示词'},
];
function localCommand(text) {
  if (!text.trimStart().startsWith('/')) return null;
  const name=text.trimStart().split(/\s+/,1)[0].slice(1).toLowerCase();
  return commands.find(item=>item.open && item.name===name);
}
function openHelp(opener) {
  const dialog=$('workbenchHelp'),modified=state.send_shortcut==='ctrl_enter';
  if (dialog.open) return;
  setAddMenu(false);
  const keys=[['Ctrl + K','搜索对话'],['Ctrl + Shift + F','搜索当前对话正文或审阅列表内的文件差异'],['Ctrl + Shift + P','查找工作台操作'],
    ['Ctrl + Alt + N','在当前工作区新建对话，未关联项目时新建独立对话'],
    ['Alt + ↑ / ↓','按侧栏顺序切换到上一条或下一条对话'],
    ['Ctrl + P','快速打开项目文件，可输入 main.py:12-15'],
    ['Ctrl + Shift + V','在源码面板预览 Markdown'],
    ['Ctrl + Shift + O','在源码面板查找文件符号'],
    ['Alt + ← / →','在源码面板返回上一处或前进'],
    ['Alt + Z','在源码预览中切换自动换行'],['↑','空输入框中选取最近的提问'],
    ['F3 / Shift + F3','定位下一处或上一处查找结果'],['Ctrl + /','打开快捷键与命令'],['Ctrl + F','在源码预览或文件差异中查找'],['Ctrl + G','在源码预览或文件差异中跳到行'],[modified?'Ctrl + Enter':'Enter','发送或排队'],[modified?'Enter':'Shift + Enter','输入换行']];
  function describe(list,rows,tag) {
    list.replaceChildren(...rows.flatMap(([name,detail])=>{
      const term=element('dt','');term.append(element(tag,name));return [term,element('dd',detail)];
    }));
  }
  describe($('helpKeys'),keys,'kbd');
  const entries=commands.map(item=>['/'+item.name+(item.args?' '+item.args:''),item.label]);
  if (state.topics.find(t=>t.id===active)?.root) entries.push(['@/路径:行号','引用项目文件，例如 @/main.py:12-15']);
  describe($('helpCommands'),entries,'code');
  dialog.addEventListener('close',()=>{
    if (!dialog.open && opener?.getClientRects().length && !opener.closest('[inert]')) opener.focus({preventScroll:true});
  },{once:true});
  dialog.showModal();
}
$('showHelp').onclick=()=>openHelp($('plus'));
const closeSuggestions=(() => {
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
  let source, context, lookupTimer, pendingFile=false,tabPosition=null;
  function close() {
    version++;
    clearTimeout(lookupTimer);
    pendingFile=false;
    tabPosition=null;
    menu.hidden = true;
    menu.classList.remove('recent-questions');
    menu.replaceChildren();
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
  function showRecent() {
    const topic=state?.topics.find(t=>t.id===active);
    if (!topic || input.value || input.readOnly || AttachmentUI.hasFiles(active)) return false;
    const turns=state.turns.filter(turn=>reusableQuestion(turn,topic) && !turn.question.trimStart().startsWith('!')).slice(-20);
    if (!turns.length) return false;
    close();
    for (const turn of turns) {
      const option=button('',async()=>{
        close();
        reuseQuestion(turn,topic);
      });
      option.type='button';option.tabIndex=-1;option.id='recentQuestion'+turn.id;
      option.setAttribute('role','option');
      option.onpointerdown=event=>event.preventDefault();
      const files=turn.attachments?.filter(file=>!file.draft).length || 0;
      const text=turn.question.replace(/\s+/g,' ').trim();
      option.append(element('span',text || '附件提问'));
      if (files) option.append(element('small',files+' 个附件'));
      menu.append(option);
    }
    menu.classList.add('recent-questions');
    menu.setAttribute('aria-label','最近的提问，按回车放回输入框');
    selected=turns.length-1;
    menu.hidden=false;highlight();
    return true;
  }
  async function fileChoices(topic,text) {
    const location=fileLocation(text);
    if (!location) return [];
    const names=await workspaceFileOptions({topic:topic.id,epoch:topic.epoch},'',location,false);
    const items=names.map(name=>({name,lines:location.lines}));
    if (!location.lines && location.prefix.endsWith('/') && !/[*?]/.test(location.prefix)) {
      items.push({name:location.prefix,lines:'',citeFolder:true});
    }
    return items;
  }
  async function update(request) {
    const prefix = input.value.slice(0,input.selectionStart);
    const match = prefix.match(/(?:^|\s)(@\/)([^\n]*)$/) || prefix.match(/(?:^|\s)([@$])([\p{L}\p{N}_.-]*)$/u) ||
      (prefix === input.value && prefix.match(/^(\/)([a-z-]*)$/i));
    if (!match || !state || !active || !input.matches(':focus') || input.readOnly) return close();
    const topic = state.topics.find(t => t.id === active);
    if (!topic || topic.archived) return close();
    const marker = match[1];
    const isFile = marker==='@/';
    if (isFile && (!topic.root || input.value.trimStart().startsWith('!'))) return close();
    const key = JSON.stringify([topic.id,topic.epoch,marker]);
    if (!isFile && marker !== '/' && (context !== key || !source)) {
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
    const result = isFile ? await fileChoices(topic,match[2]) :
      marker === '/' ? commands.filter(item=>!item.workspace || topic.root) : await source;
    if (request !== version) return;
    if (topic.id !== active || topic.epoch !== state.topics.find(t => t.id === active)?.epoch) return close();
    pendingFile=false;
    const query = match[2].toLowerCase();
    const items = isFile ? result : result.filter(item => marker === '/' ? item.name.startsWith(query) : item.name.toLowerCase().includes(query));
    if (!items.length) return close();
    menu.replaceChildren(...items.map((item,i) => {
      const label = marker === '/' ? item.label : marker === '$' ? 'Skill' : 'MCP';
      const fileLabel=item.citeFolder?'引用目录 · '+item.name:item.name+(item.lines?' · '+item.lines:'');
      const option = element('button',isFile ? fileLabel : marker+item.name+' · '+label);
      if (item.citeFolder) {
        option.className='cite-directory';
        option.title=fileLabel;
      }
      option.type='button'; option.tabIndex=-1; option.id='appOption'+i;
      option.setAttribute('role','option');
      option.onpointerdown = e => e.preventDefault();
      option.onclick = () => {
        if (topic.id !== active || topic.epoch!==state.topics.find(t=>t.id===active)?.epoch ||
            input.value.slice(0,input.selectionStart) !== prefix) return close();
        const suffix=/\s/.test(input.value.charAt(prefix.length)) ? '' : ' ';
        const browse=isFile && !item.citeFolder && item.name.endsWith('/');
        const value=isFile ? (browse ? '@/'+item.name : '「'+item.name+'」'+item.lines+suffix) : marker+item.name+' ';
        const start=prefix.length-match[2].length-marker.length;
        if (isFile && messageBytes(input.value.slice(0,start)+value+input.value.slice(prefix.length))>messageLimit)
          return notice('引用后将超出消息长度，请先缩短草稿。');
        input.setRangeText(value,start,prefix.length,'end');
        close(); input.focus(); input.dispatchEvent(new Event('input'));
      };
      return option;
    }));
    menu.setAttribute('aria-label',isFile ? '工作区文件' : marker === '/' ? '对话命令' : marker === '$' ? '可用技能' : '可用应用');
    menu.hidden=false; selected=0; highlight();
    if (isFile && tabPosition===prefix.length && input.selectionStart===tabPosition) menu.firstElementChild.click();
  }
  input.addEventListener('input', () => {
    close();
    const request=version;
    const lookup=()=>update(request).catch(()=>{ if (version===request) close(); });
    if (/(?:^|\s)@\/[^\n]*$/.test(input.value.slice(0,input.selectionStart)) &&
        !input.value.trimStart().startsWith('!') && state?.topics.find(t=>t.id===active)?.root) {
      pendingFile=true;
      lookupTimer=setTimeout(lookup,100);
    } else lookup();
  });
  input.addEventListener('blur', close);
  input.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode===229) return;
    if (['Enter','Tab'].includes(e.key) && (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey)) {
      close();
      return;
    }
    if (pendingFile && ['Escape','Enter','Tab'].includes(e.key)) {
      e.preventDefault(); e.stopImmediatePropagation();
      if (e.key==='Escape') close();
      if (e.key==='Tab' && !e.repeat) tabPosition=input.selectionStart;
      return;
    }
    if (menu.hidden && e.key==='ArrowUp' && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.repeat && showRecent()) {
      e.preventDefault();e.stopImmediatePropagation();return;
    }
    if (menu.hidden) return;
    if (!['ArrowDown','ArrowUp','Enter','Tab','Escape'].includes(e.key)) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (e.key === 'Escape') close();
    else if (['Enter','Tab'].includes(e.key)) {
      if (!e.repeat) menu.children[selected]?.click();
    }
    else {
      const next=selected+(e.key==='ArrowUp'?-1:1);
      if (menu.classList.contains('recent-questions')) {
        if (next>=menu.children.length) return close();
        selected=Math.max(0,next);
      } else selected=(next+menu.children.length)%menu.children.length;
      highlight();
    }
  }, true);
  window.addEventListener('personalbot-extensions-changed', () => { source=null; close(); });
  return close;
})();
$('new').onclick=()=>createConversation().catch(notice);
$('newInWorkspace').onclick=()=>chooseWorkspace();
function setAddMenu(open) {
  $('browseFiles').hidden=!state?.topics.find(t=>t.id===active)?.root;
  $('mentionFile').hidden=!state?.topics.find(t=>t.id===active)?.root || $('question').value.trimStart().startsWith('!');
  $('addMenu').hidden=!open;
  $('plus').setAttribute('aria-expanded',String(open));
}
$('plus').onclick=()=>setAddMenu($('addMenu').hidden);
document.addEventListener('click',e=>{if(!e.target.closest('.add-control')) setAddMenu(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape') setAddMenu(false)});
$('addFile').onclick=()=>{setAddMenu(false);AttachmentUI.choose()};
let statusVersion=0;
$('chatStatus').addEventListener('close',()=>{ if (!$('chatStatus').open) statusVersion++; });
function usageSummary(summary) {
  const section=element('section','','usage-summary');
  section.append(element('h3','本对话用量汇总'));
  const coverage=record=>record.reported+'/'+record.calls+' 次调用已报告';
  const tokens=record=>'输入 '+record.input_tokens.toLocaleString()+'，输出 '+record.output_tokens.toLocaleString()+' token';
  section.append(element('p','按已保存的 '+summary.turns+' 轮统计 · '+coverage(summary)));
  if (summary.reported) section.append(element('strong',tokens(summary)));
  if (summary.reasoning_reported) {
    section.append(element('p','输出中含 '+summary.reasoning_tokens.toLocaleString()+' 个推理 token，来自 '+
      summary.reasoning_reported+' 次调用'));
  }
  if (summary.models.length>1) {
    const details=element('details','');
    details.append(element('summary','按模型查看（'+summary.models.length+'）'));
    const list=element('dl','');
    for (const model of summary.models) {
      const entry=element('dd',model.reported ? tokens(model) : '用量未知');
      entry.append(element('small',coverage(model)));
      list.append(element('dt',model.model),entry);
    }
    details.append(list);
    section.append(details);
  }
  return section;
}
function openChatStatus() {
  return openStatus();
}
async function openStatus(selected) {
  const topic=active, request=++statusVersion, dialog=$('chatStatus'), body=$('chatStatusBody');
  setAddMenu(false);
  $('chatStatusTitle').textContent=selected?'第 '+selected.id+' 轮详情':'会话状态';
  body.textContent='读取中…';
  if (!dialog.open) dialog.showModal();
  try {
    const info=selected ? await api('turn_status',{topic,turn:selected.id,started_at:selected.started_at})
      : await api('chat_status',{topic});
    if (topic!==active || request!==statusVersion || !dialog.open) return;
    const list=element('dl','');
    const row=(label,value)=>list.append(element('dt',label),element('dd',value));
    const usage=info.usage;
    if (selected) {
      const labels={done:'已完成',stopped:'已停止',partial:'回复中断',error:'失败',running:'执行中'};
      row('状态',labels[info.status] || info.status);
      if (info.started_at) row('开始时间',turnDate.format(info.started_at*1000));
      if (info.finished_at && info.started_at) row('总用时',elapsedTime(info.started_at,info.finished_at));
      row('工作区',info.source_root || '独立对话');
      if (usage?.reasoning_effort) row('推理强度',usage.reasoning_effort);
    } else {
      row('当前模型',info.model || '尚未配置');
      if (info.reasoning_effort) row('推理强度',info.reasoning_effort);
      row('当前对话预算',info.chat_budget.toLocaleString()+' 字节');
      row('本机每轮调用上限',info.call_limit+' 次');
      row('工作区',info.root || '独立对话');
      row('文件权限',info.access==='write' ? '帮我批准' : '请求批准');
      row('对话记录',info.count+' 轮');
    }
    if (usage) {
      const prefix=selected?'':'第 '+info.turn+' 轮 · ';
      row(selected?'模型调用':'最近模型调用',prefix+usage.model+' · 共 '+usage.calls+' 次'+
        (usage.call_limit?'（上限 '+usage.call_limit+' 次）':''));
      const percent=Math.floor(100*usage.last_bytes/usage.budget);
      row('末次上下文',usage.last_bytes.toLocaleString()+' / '+usage.budget.toLocaleString()+' 字节 · '+percent+'%');
      const meter=element('meter','');
      meter.max=usage.budget;meter.value=usage.last_bytes;
      meter.setAttribute('aria-label','末次请求的本机上下文预算占用');
      list.lastElementChild.append(meter);
      if (usage.omitted_batches) row('本轮进度','末次请求用进度摘要替代了较早的 '+usage.omitted_batches+' 批工具明细');
      row('接口用量',usage.reported ? '输入 '+usage.input_tokens.toLocaleString()+'，输出 '+usage.output_tokens.toLocaleString()+
        ' token（'+usage.reported+'/'+usage.calls+' 次调用已报告）' : '模型接口未返回 token 计数');
      if (usage.reasoning_reported) row('输出中用于推理',usage.reasoning_tokens.toLocaleString()+' token（'+
        usage.reasoning_reported+'/'+usage.calls+' 次调用已报告）');
    } else if (!selected) row('模型用量','当前话题还没有调用计数记录');
    body.replaceChildren(list);
    if (info.usage_summary?.turns>1) body.append(usageSummary(info.usage_summary));
    dialog.scrollTop=0;
  } catch (error) {
    if (request===statusVersion && dialog.open) body.textContent=error.message;
  }
}
$('showChatStatus').onclick=()=>openChatStatus();
$('contextUsage').onclick=openChatStatus;
$('showChangeHistory').onclick=()=>window.operations.browseChanges().catch(notice);
$('mentionFile').onclick=()=>{
  setAddMenu(false);
  const input=$('question');
  input.focus();
  const space=input.selectionStart && !/\s/.test(input.value[input.selectionStart-1]) ? ' ' : '';
  input.setRangeText(space+'@/',input.selectionStart,input.selectionEnd,'end');
  input.dispatchEvent(new Event('input'));
};
$('chooseWorkspace').onclick=()=>{setAddMenu(false);chooseWorkspace(state.topics.find(t=>t.id===active))};
function chooseWorkspace(t=null,transfer=false) {
  const dialog=$('project'),query=$('workspaceQuery'),list=$('recentWorkspaces'),browse=$('browse');
  const status=$('workspaceStatus');
  if (dialog.open || !state || pendingSelection) return;
  $('projectTitle').textContent=!t?'在工作区新建对话':transfer?'移至其他工作区':'选择工作区';
  const normalize=value=>value.toLowerCase().replaceAll('\\','/').replace(/\/+$/,'');
  const current=t?.root?normalize(t.root):null;
  const groups=new Map();
  for (const topic of state.topics) {
    if (!topic.root) continue;
    const path=normalize(topic.root);
    if (path===current) continue;
    if (!groups.has(path)) {
      const name=workspaceName(topic.root);
      groups.set(path,{name,root:topic.root,search:name.toLowerCase()+' '+path,count:0});
    }
    if (!topic.archived) {
      const group=groups.get(path);
      group.source??=topic;
      group.count++;
    }
  }
  let selected;
  const valid=()=>dialog.open && dialog.onclose===cleanup;
  function cleanup() {
    if (dialog.open) return;
    list.replaceChildren();
    query.removeAttribute('aria-activedescendant');
    query.oninput=query.onkeydown=browse.onclick=dialog.onclose=null;
  }
  async function apply(root,source) {
    if (!valid() || !root || normalize(root)===current) return;
    if (!t) {
      await createConversation(source || {root});
      if (valid()) {
        dialog.close();
        $('question').focus();
      }
      return;
    }
    async function change() {
      const id=await api(t.root || transfer?'move':'attach',{topic:t.id,root,epoch:t.epoch});
      collapsed.delete(root);
      dismissSource();
      if (active===t.id) await refresh(id);
      else await refresh(active);
    }
    if (!t.root && !transfer) {
      await change();
      if (valid()) dialog.close();
      return;
    }
    dialog.close();
    $('transferDetail').textContent='「'+t.title+'」的历史与附件将保留。后续文件操作使用 '+root+'，权限恢复为「请求批准」，原工作区的待审批操作失效。';
    $('transfer').showModal();
    $('confirmTransfer').onclick=()=>{ $('transfer').close(); change().catch(notice); };
  }
  async function choose(entry) {
    if (!valid() || browse.disabled) return;
    browse.disabled=query.readOnly=true;
    try {
      const root=entry?entry.root:await api('pick_workspace');
      if (valid()) await apply(root,entry?.source);
    } catch (error) {
      if (valid()) status.textContent=error.message;
      else notice(error);
    } finally {
      if (valid()) {
        browse.disabled=query.readOnly=false;
        query.focus();
      }
    }
  }
  function highlight(option) {
    selected?.setAttribute('aria-selected','false');
    selected=option;
    if (!option) return query.removeAttribute('aria-activedescendant');
    selected.setAttribute('aria-selected','true');
    query.setAttribute('aria-activedescendant',selected.id);
    selected.scrollIntoView({block:'nearest'});
  }
  function renderChoices() {
    const value=query.value.trim().replace(/^"(.+)"$/,'$1');
    const path=normalize(value),terms=path.split(/\s+/);
    const entries=[...groups.values()].filter(item=>terms.every(term=>item.search.includes(term)));
    if (path && groups.has(path)) {
      const match=groups.get(path);
      entries.splice(entries.indexOf(match),1);
      entries.unshift(match);
    } else if (/^[a-z]:[\\/]/i.test(value) && path!==current) {
      entries.unshift({name:'使用此目录',root:value});
    }
    const buttons=entries.map((entry,index)=>{
      const row=button('',()=>choose(entry));
      row.id='workspace-option-'+index;
      row.dataset.root=row.title=entry.root;
      row.tabIndex=-1;
      row.setAttribute('role','option');
      row.setAttribute('aria-selected','false');
      row.append(element('strong',entry.name));
      if (entry.count!==undefined) row.append(element('span',entry.count?entry.count+' 个对话':'已归档'));
      row.append(element('small',entry.root));
      return row;
    });
    list.replaceChildren(...buttons);
    list.scrollTop=0;
    status.textContent=buttons.length || !value?'':path===current?'已在此工作区。':'没有匹配的工作区。';
    highlight(buttons[0]);
  }
  browse.disabled=query.readOnly=false;
  query.value='';
  query.oninput=renderChoices;
  query.onkeydown=event=>{
    if (!selected || event.isComposing || query.readOnly) return;
    if (event.key==='ArrowDown') highlight(selected.nextElementSibling || list.firstElementChild);
    else if (event.key==='ArrowUp') highlight(selected.previousElementSibling || list.lastElementChild);
    else if (event.key==='Enter') {if (!event.repeat) selected.click();}
    else return;
    event.preventDefault();
  };
  browse.onclick=()=>choose();
  dialog.onclose=cleanup;
  dialog.showModal();
  renderChoices();
}
$('access').onchange=async()=>{
  const t=state.topics.find(v=>v.id===active);
  $('access').disabled=true;
  try {await api('access',{topic:t.id,access:$('access').value,epoch:t.epoch});await refresh(active)}
  catch(err){$('access').value=t.access;notice(err)}
  finally {$('access').disabled=false}
};
$('closeSource').onclick=()=>dismissSource(true);
document.querySelector('aside').addEventListener('keydown',event=>{
  if (event.isComposing) return;
  if ($('sourceMenu')?.matches(':popover-open')) {
    if (event.key==='Escape') {event.preventDefault();closeSourceMenu();return;}
    if (event.ctrlKey || event.metaKey || event.altKey || event.key==='F3') closeSourceMenu();
  }
  if (event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey &&
      (event.key==='ArrowLeft' || event.key==='ArrowRight') && !$('sourceHistory').hidden) {
    event.preventDefault();
    if (!event.repeat) navigateSource(event.key==='ArrowLeft'?-1:1);
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.shiftKey && event.key.toLowerCase()==='o') {
    const symbols=$('sourceTools').querySelector('.source-symbols');
    if (symbols) {event.preventDefault();symbols.click();}
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.shiftKey && event.key.toLowerCase()==='v') {
    const read=$('sourceTools').querySelector('.preview-document');
    if (read) {event.preventDefault();read.click();}
    return;
  }
  if (event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.key.toLowerCase()==='z') {
    event.preventDefault();$('wrapSource').click();return;
  }
  if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase()==='f') {
    event.preventDefault();$('openSourceFind').click();return;
  }
  if (event.key==='Escape' && !$('sourceFind').hidden) {
    event.preventDefault();$('closeSourceFind').click();return;
  }
  focusLineJump(event,event.currentTarget);
  if (event.key==='Escape') {event.preventDefault(); dismissSource(true);}
});
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
function renderPrefs() {
  const box=$('prefs');box.replaceChildren();
  if (!state.prefs.length) box.append(element('p','尚未保存偏好'));
  for (const pref of state.prefs) {
    const row=element('div','','pref'), field=element('input','');
    field.value=pref.text;field.setAttribute('aria-label','全局偏好');
    async function edit(remove) {
      await api('preference',{topic:active,id:pref.id,text:field.value,delete:remove});
      await refresh(active);renderPrefs();await loadMemory('USER.md');
    }
    row.append(field,button('保存',()=>edit(false)),button('删除',()=>edit(true)));box.append(row);
  }
}
let modelEditorRevision;
function loadModelSettings(cfg=state.settings,revision=state.model_editor_revision) {
  modelEditorRevision=revision;
  $('provider').replaceChildren(...Object.keys(state.presets).map(name=>new Option(name,name)));
  $('provider').value=cfg.provider || 'OpenAI';
  $('model').oninput=()=>{ $('vision').checked=AttachmentUI.vision({provider:$('provider').value,model:$('model').value}); };
  $('provider').onchange=()=>{
    [$('base').value,$('model').value]=state.presets[$('provider').value];
    $('key').value='';$('reasoningEffort').value='';$('model').oninput();
  };
  $('provider').onchange();
  if (cfg.base) {$('base').value=cfg.base;$('model').value=cfg.model}
  if (cfg.model) $('vision').checked=AttachmentUI.vision(cfg);
  $('streamReply').checked=!!cfg.stream;
  $('streamUsage').checked=!!cfg.stream_usage;
  $('streamReply').onchange=()=>{ $('streamUsageLabel').hidden=!$('streamReply').checked; };
  $('streamReply').onchange();
  $('chatBudget').value=String(cfg.chat_budget || 32000);
  $('callLimit').value=String(cfg.call_limit || 16);
  $('reasoningEffort').value=cfg.reasoning_effort || '';
  $('testResult').textContent='';
}
async function editModel(action) {
  const form = $('configForm');
  const reload=action==='reload',profile=action==='profile',testConnection=action==='test';
  if (form.ariaBusy==='true' || !reload && !form.reportValidity()) return;
  const controls = [...form.elements].filter(control => control.tagName !== 'OUTPUT');
  form.ariaBusy = 'true';
  controls.forEach(control => control.disabled = true);
  let saved = false;
  try {
    if (reload) {
      await listModelProfiles(true);
      return;
    }
    const result=await api(profile?'save_model_profile':'settings', {editor_revision:modelEditorRevision,
      provider:$('provider').value, base:$('base').value, model:$('model').value,
      vision:$('vision').checked, stream:$('streamReply').checked, chat_budget:Number($('chatBudget').value),call_limit:Number($('callLimit').value),
      reasoning_effort:$('reasoningEffort').value,stream_usage:$('streamUsage').checked && $('streamReply').checked,key:$('key').value});
    saved = true;
    modelEditorRevision=result.editor_revision;
    $('key').value = '';
    await refresh(active);
    $('testResult').textContent = profile ? '已保存到可选模型。' : testConnection ? '已保存，正在测试工具调用…' : '已保存，尚未测试。';
    await listModelProfiles();
    if (testConnection) $('testResult').textContent = await api('test',{editor_revision:result.editor_revision});
  } catch (error) {
    $('testResult').textContent = (saved ? '配置已保存。' : '') + error.message;
  } finally {
    form.ariaBusy = 'false';
    controls.forEach(control => control.disabled = false);
    if (reload && settingsSection==='config') $('model').focus();
  }
}
form('configForm', () => editModel('default'));
$('test').onclick = () => editModel('test');
$('saveProfile').onclick = () => editModel('profile');
$('reloadModel').onclick = () => editModel('reload');
$('configForm').addEventListener('input', () => { $('testResult').textContent = ''; });
$('quit').onclick=async()=>{try{await api('quit');clearTimeout(timer);++generation;document.body.replaceChildren(element('main','服务已退出。双击 Personalbot.exe 可继续使用。'))}catch(e){notice(e)}};
