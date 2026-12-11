'use strict';

(() => {
  const narrow = window.matchMedia('(max-width: 780px)');
  const splitWidth=window.matchMedia('(min-width: 781px) and (max-width: 1100px)');
  const navigation = document.getElementById('topicNavigation');
  const openButton = document.getElementById('openTopicNav');
  const closeButton = document.getElementById('closeTopicNav');
  const toggle = $('toggleSidebar');
  function installSplitter(handle,panel,name,minimum,maximum,fromRight=false) {
    const storageKey='personalbot-'+name+'-width';
    const property='--'+name+'-width';
    const owner=fromRight?document.body:panel;
    function sync() {
      if (!handle.offsetWidth) return;
      handle.setAttribute('aria-valuemax',String(maximum()));
      handle.setAttribute('aria-valuenow',String(panel.offsetWidth));
      handle.setAttribute('aria-valuetext',panel.offsetWidth+' 像素');
    }
    function apply(value) {
      const width=Math.min(maximum(),Math.max(minimum,Math.round(value)));
      owner.style.setProperty(property,width+'px');
    }
    function save() {
      if (!handle.offsetWidth) return;
      try {localStorage.setItem(storageKey,String(panel.offsetWidth));} catch {}
    }
    function reset() {
      owner.style.removeProperty(property);
      try {localStorage.removeItem(storageKey);} catch {}
    }
    try {
      const saved=Number(localStorage.getItem(storageKey));
      if (Number.isSafeInteger(saved) && saved>=minimum && (fromRight || saved<=560)) {
        owner.style.setProperty(property,saved+'px');
      }
    } catch {}
    handle.setAttribute('aria-valuemin',String(minimum));
    const observer=new ResizeObserver(sync);
    observer.observe(panel);
    observer.observe(document.querySelector('body > main'));
    observer.observe(document.body);
    let pointer,origin,start;
    handle.addEventListener('pointerdown',event=>{
      if (!event.isPrimary || event.button!==0 || pointer!==undefined && pointer!==event.pointerId) return;
      pointer=event.pointerId;
      origin=event.clientX;
      start=panel.offsetWidth;
      handle.setPointerCapture(pointer);
      handle.classList.add('resizing');
    });
    function drag(event) {
      if (event.pointerId!==pointer || !handle.offsetWidth) return;
      if (event.type==='pointermove' && !(event.buttons&1)) {
        finish(event);
        return;
      }
      const delta=event.clientX-origin;
      apply(start+(fromRight?-delta:delta));
    }
    function finish(event) {
      if (pointer===undefined || (event.pointerId!==undefined && event.pointerId!==pointer)) return;
      if (event.type==='pointerup') drag(event);
      pointer=undefined;
      handle.classList.remove('resizing');
      save();
    }
    document.addEventListener('pointermove',drag);
    document.addEventListener('pointerup',finish);
    document.addEventListener('pointercancel',finish);
    handle.addEventListener('lostpointercapture',event=>{
      if (!(event.buttons&1)) finish(event);
    });
    window.addEventListener('blur',finish);
    handle.addEventListener('dblclick',reset);
    handle.addEventListener('keydown',event=>{
      const width=panel.offsetWidth,step=fromRight?-16:16;
      const values={ArrowLeft:width-step,ArrowRight:width+step,Home:minimum,End:maximum()};
      if (event.key==='Enter') reset();
      else if (Object.hasOwn(values,event.key)) {apply(values[event.key]);save();}
      else return;
      event.preventDefault();
    });
    return sync;
  }
  const syncSidebar=installSplitter($('sidebarWidth'),navigation,'sidebar',240,()=>{
    const available=sourceDrawer.offsetWidth && !narrow.matches ? innerWidth-sourceDrawer.offsetWidth-400 : innerWidth;
    return Math.max(240,Math.min(560,Math.floor(innerWidth/2),available));
  });
  const syncSourceWidth=installSplitter($('sourceWidth'),sourceDrawer,'source',344,()=>
    innerWidth-(document.body.classList.contains('sidebar-collapsed')?400:640),true);
  function setSidebarCollapsed(collapsed) {
    document.body.classList.toggle('sidebar-collapsed', collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.title = collapsed ? '展开侧栏' : document.body.classList.contains('source-split')?'返回源码':'收起侧栏';
    toggle.setAttribute('aria-label', toggle.title);
  }
  let preferredCollapse=false;
  try { preferredCollapse=localStorage.getItem('personalbot-sidebar')==='collapsed'; } catch {}
  setSidebarCollapsed(preferredCollapse);
  window.syncSourceLayout=()=>{
    const split=splitWidth.matches && !sourceDrawer.hidden;
    document.body.classList.toggle('source-split',split);
    setSidebarCollapsed(split || preferredCollapse);
    syncSidebar();
    syncSourceWidth();
  };
  splitWidth.addEventListener('change',window.syncSourceLayout);
  toggle.addEventListener('click', () => {
    const collapsed = !document.body.classList.contains('sidebar-collapsed');
    setSidebarCollapsed(collapsed);
    if (!collapsed) revealCurrentTopic();
    if (document.body.classList.contains('source-split')) return;
    preferredCollapse=collapsed;
    try { localStorage.setItem('personalbot-sidebar', collapsed ? 'collapsed' : 'expanded'); } catch {}
  });

  const approvals=$('pendingApprovals'), showApprovals=$('showApprovals'), approvalTopics=$('approvalTopics');
  const filesDialog=$('workspaceFiles'),fileQuery=$('fileQuery'),fileList=$('workspaceFileList');
  let folder='',fileScope,fileVersion,fileTimer,pendingKey,resumeList;
  const folderTrail=[];
  let listing;
  function beginLookup() {
    fileVersion=Symbol();
    return fileVersion;
  }
  const contentMode=()=>$('fileLookupMode').value==='text';
  const validFileView=version=>version===fileVersion && filesDialog.open && active===fileScope.topic &&
    state.topics.find(t=>t.id===active)?.epoch===fileScope.epoch;
  const referenceMode=$('selectReferences'),referencePanel=$('fileReferences'),chosen=$('selectedReferences');
  const references=new Set();
  function markReference(row) {
    if (referencePanel.hidden) row.removeAttribute('aria-pressed');
    else row.setAttribute('aria-pressed',String(references.has(row.dataset.citation)));
  }
  function bindReference(row,path,lines='') {
    row.dataset.citation='「'+path+'」'+lines;
    markReference(row);
  }
  function refreshReferences() {
    for (const row of fileList.querySelectorAll('[data-citation]')) markReference(row);
    bindReference($('citeFolder'),folder);
    $('citeFolder').textContent=referencePanel.hidden?'引用目录':references.has('「'+folder+'」')?'取消选中':'选中目录';
    $('referenceCount').textContent='已选 '+references.size+' 项';
    $('citeSelection').disabled=!references.size;
  }
  function selectReferences(enabled) {
    references.clear();
    chosen.replaceChildren();
    referencePanel.querySelector('details').open=false;
    referencePanel.hidden=!enabled;
    referenceMode.textContent=enabled?'取消多选':'多选';
    referenceMode.setAttribute('aria-pressed',String(enabled));
    refreshReferences();
  }
  function toggleReference(citation) {
    if (referencePanel.hidden) selectReferences(true);
    if (references.delete(citation)) {
      const row=Array.from(chosen.children).find(item=>item.dataset.citation===citation);
      const neighbor=row.nextElementSibling || row.previousElementSibling || $('referenceCount');
      if (row===document.activeElement) neighbor.focus();
      row.remove();
    } else {
      references.add(citation);
      const remove=button('',async()=>toggleReference(citation));
      remove.dataset.citation=citation;
      remove.setAttribute('aria-label','移除 '+citation);
      remove.append(fileLabel(citation.slice(1).replace('」',' ').trimEnd()),element('span','×'));
      chosen.append(remove);
    }
    refreshReferences();
  }
  referenceMode.onclick=()=>selectReferences(referencePanel.hidden);
  fileList.addEventListener('click',event=>{
    const row=event.target.closest('[data-citation]');
    if (!row || referencePanel.hidden && !event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    event.stopPropagation();
    if (validFileView(fileVersion)) toggleReference(row.dataset.citation);
  },true);
  function citeReferences(text) {
    if (!validFileView(fileVersion) || state.topics.find(t=>t.id===active)?.archived) return;
    appendWorkspaceReference(text,()=>{
      filesDialog.close();
      if (!sourceDrawer.hidden) dismissSource();
    });
  }
  $('citeSelection').onclick=()=>{
    if (!referencePanel.hidden && references.size) citeReferences(Array.from(references).join('\n'));
  };
  function recentFiles(scope) {
    try {
      const saved=JSON.parse(sessionStorage.getItem(recentFilePrefix+scope.topic));
      if (saved?.epoch===scope.epoch && Array.isArray(saved.files))
        return saved.files.slice(0,5).filter(item=>typeof item==='string').map(fileLocation).filter(Boolean);
    } catch {}
    return [];
  }
  function rememberFile(scope,path,target) {
    const key=path.toLowerCase(),files=[{prefix:path,first:target?.first,last:target?.last}];
    for (const item of recentFiles(scope)) {
      if (item.prefix.toLowerCase()!==key && files.length<5) files.push(item);
    }
    const locations=files.map(({prefix,first,last})=>prefix+(first?':'+first+(first!==last?'-'+last:''):''));
    try {sessionStorage.setItem(recentFilePrefix+scope.topic,JSON.stringify({epoch:scope.epoch,files:locations}));} catch {}
  }
  function fileLabel(path) {
    const label=element('span',''),start=path.lastIndexOf('/')+1;
    if (start) label.append(element('span',path.slice(0,start),'parent-path'),element('wbr',''));
    label.append(path.slice(start));
    return label;
  }
  function recentGroup(version) {
    const recent=recentFiles(fileScope);
    if (!recent.length) return null;
    const group=element('section','','recent-files'),heading=element('h3','最近打开');
    const clear=button('清空',async()=>{
      if (!validFileView(version)) return;
      sessionStorage.removeItem(recentFilePrefix+fileScope.topic);
      group.remove();fileQuery.focus();
    });
    clear.setAttribute('aria-label','清空当前对话的最近文件');
    heading.append(clear);group.append(heading);
    for (const item of recent) {
      const row=button('',()=>inspectResult(row,version,item.prefix,{target:item.lines?item:null}),'recent-file');
      bindReference(row,item.prefix,item.lines);
      row.append(fileLabel(item.prefix));
      if (item.lines) row.append(element('small',item.lines));
      group.append(row);
    }
    group.append(element('h3','项目目录'));
    return group;
  }
  async function inspectResult(row,version,path,{search,index,target}={}) {
    if (!validFileView(version)) return;
    const scope=fileScope,scroll=fileList.scrollTop,top=filesDialog.scrollTop;
    const current=()=>scope===fileScope && version===fileVersion && scope.topic===active &&
      state.topics.find(t=>t.id===active)?.epoch===scope.epoch && $('settingsPage').hidden;
    if (!search && !target && AttachmentUI.supportsWorkspacePreview(path)) {
      const paths=row.classList.contains('recent-file') ? recentFiles(scope).map(item=>item.prefix) : listing.entries;
      return AttachmentUI.previewWorkspace(scope,path,paths,()=>current() && filesDialog.open,name=>rememberFile(scope,name));
    }
    function restore(target) {
      if (!current() || document.querySelector('dialog[open]:not(#sourceSheet)')) return;
      if (!target?.isConnected) target=fileQuery;
      filesDialog.showModal();fileList.scrollTop=scroll;filesDialog.scrollTop=top;
      target.focus({preventScroll:true});
      if (target!==row) target.scrollIntoView({block:'nearest'});
    }
    async function show(position,direction) {
      const item=search?.items[position];
      async function step(delta) {
        if (!current() || sourceDrawer.hidden || filesDialog.open) return;
        const target=position+delta;
        if (target===search.items.length && search.after) {
          const request=sourceRequest;
          const valid=()=>request===sourceRequest && current() && !sourceDrawer.hidden && !filesDialog.open;
          const page=await api('workspace_search',{...scope,folder,...search.filters,after:search.after});
          if (!valid()) return;
          appendMatches(search,version,page);
          if (!page.matches.length) {
            if (page.after) {
              dismissSource();restore(fileList.querySelector('.more-matches'));
            } else {
              results.more=false;
              sourceMatchControls(results);
              notice('已到最后一条查找结果。');
            }
            return;
          }
        }
        if (search.items[target]) await show(target,delta);
      }
      const results=search && {index:position,total:search.items.length,more:!!search.after,step};
      const match=item && {locate:search.filters.query,case_sensitive:search.filters.case_sensitive,whole_word:search.filters.whole_word};
      const files={match,restore:()=>restore(item?.row || row),results,direction,target,valid:current,
        opened:name=>rememberFile(scope,name,item?{first:item.line,last:item.line}:target)};
      await preview(null,item?.path || path,item?.line || target?.first,$('plus'),files);
    }
    const previous=resumeList;
    resumeList=null;
    filesDialog.close();
    try {await show(index);}
    catch(error) {
      if (current()) {
        restore(row);
        if (filesDialog.open) resumeList=previous;
      }
      throw error;
    }
  }
  function appendMatches(search,version,result) {
    fileList.querySelector('.more-matches')?.remove();
    for (const hit of result.matches) {
      const index=search.items.length;
      const row=button('',()=>inspectResult(row,version,hit.path,{search,index}),'file-match');
      bindReference(row,hit.path,'第 '+hit.line+' 行');
      const title=element('strong',''),snippet=element('small','');
      title.append(fileLabel(hit.path+':'+hit.line));
      let offset=0;
      for (const [start,end] of hit.spans) {
        snippet.append(hit.text.slice(offset,start),element('mark',hit.text.slice(start,end)));
        offset=end;
      }
      snippet.append(hit.text.slice(offset));
      row.append(title,snippet);
      search.items.push({...hit,row});
      fileList.append(row);
    }
    search.after=result.after;
    if (result.after) {
      const next=button(result.scan_limit?'继续查找剩余文件':'显示更多结果',
        ()=>searchContents(search,next),'more-matches');
      fileList.append(next);
    } else if (!fileList.childElementCount) fileList.append(element('p','未找到匹配内容。'));
  }
  async function searchContents(search,more) {
    const query=fileQuery.value.trim();
    if (!query || !contentMode() || $('searchFileText').disabled) return;
    const version=more ? fileVersion : beginLookup();
    search ||= {filters:{query,include:$('fileInclude').value.trim() || undefined,...findOptions('file')},items:[]};
    const first=search.items.length;
    $('searchFileText').disabled=true;
    if (more) more.disabled=true;
    else fileList.textContent='正在查找…';
    try {
      const result=await api('workspace_search',{...fileScope,folder,...search.filters,after:search.after});
      if (!validFileView(version)) return;
      if (!more) fileList.replaceChildren();
      appendMatches(search,version,result);
      if (more) (search.items[first]?.row || fileList.querySelector('.more-matches') || fileQuery).focus();
    } catch(error) {
      if (!validFileView(version)) return;
      if (more) {more.disabled=false;notice(error);}
      else fileList.textContent=error.message;
    } finally {
      if (version===fileVersion) {
        $('searchFileText').disabled=false;
        if (more) more.disabled=false;
      }
    }
  }
  $('searchFileText').onclick=()=>searchContents();
  function showFiles(version,page,moreButton) {
    const rows=page.entries.map(path=>{
      const directory=path.endsWith('/');
      const label=path.slice(folder.length);
      const row=button(directory?label:'',async()=>{
        if (!validFileView(version)) return;
        if (directory) {
          folderTrail.push({folder,query:fileQuery.value,listing,path,scroll:fileList.scrollTop,top:filesDialog.scrollTop});
          return listFolder(path);
        }
        await inspectResult(row,version,path,{target:page.target});
      });
      row.className=directory?'directory':'file';
      if (!directory) {
        bindReference(row,path,page.target?.lines);
        row.append(fileLabel(label));
      }
      if (page.target) row.append(element('small',page.target.lines));
      row.setAttribute('aria-label',(directory?'打开目录 ':'查看文件 ')+path+(page.target?' '+page.target.lines:''));
      return row;
    });
    if (moreButton) {
      listing.entries.push(...page.entries);
      listing.after=page.after;
      listing.limited=page.limited;
      moreButton.remove();fileList.append(...rows);(rows[0] || fileList.lastElementChild || fileQuery).focus();
    } else {
      listing=page;
      fileList.replaceChildren(...rows);
      if (page.approximate) {
        const hint=element('p','按文件名中的字符顺序匹配','approximate-files');
        hint.setAttribute('role','status');
        fileList.prepend(hint);
      }
      if (!folder && !fileQuery.value) {
        const group=recentGroup(version);
        if (group) fileList.prepend(group);
      }
    }
    if (page.after) {
      const more=button(page.scan_limit?'继续查找剩余文件':'显示更多文件',()=>lookupFiles(version,page.after,more),'more-files');
      fileList.append(more);
      if (moreButton && !rows.length) more.focus();
    }
    if (!page.after && page.limited) fileList.append(element('p','可进入子目录或输入更完整的文件名以缩小范围。'));
    else if (!fileList.childElementCount) fileList.append(element('p','没有匹配的文件或目录。'));
    return rows;
  }
  async function lookupFiles(version,after,moreButton) {
    try {
      if (moreButton) moreButton.disabled=true;
      const location=fileLocation(fileQuery.value);
      if (!location) throw Error('请输入文件名或相对路径，可加行号，例如 main.py:12-15。');
      const page=await workspaceFileOptions(fileScope,folder,location,true,after);
      if (!validFileView(version)) return;
      if (location.lines) page.target=location;
      showFiles(version,page,moreButton);
      if (pendingKey && document.activeElement===fileQuery) handleFileKey(pendingKey);
    } catch(error) {
      if (!validFileView(version)) return;
      if (moreButton) { moreButton.disabled=false;notice(error); }
      else fileList.replaceChildren(element('p',error.message));
    } finally {
      if (version===fileVersion) pendingKey=null;
      if (moreButton && version===fileVersion) moreButton.disabled=false;
    }
  }
  function lookupControls(mode) {
    $('fileLookupMode').value=mode;
    $('searchFileText').hidden=!contentMode();
    $('fileIncludeRow').hidden=!contentMode();
    $('fileOptions').hidden=!contentMode();
    $('searchFileText').disabled=!fileQuery.value.trim();
    $('refreshFolder').hidden=contentMode();
    fileQuery.placeholder=contentMode()?'查找文字':'文件名、*.py 或 路径:行号';
    const location=$('currentFolder');
    if (folder) folderLinks(location,folder,goUp,{current:true});
    else location.textContent=workspaceName(state.topics.find(t=>t.id===active).root);
    location.title=folder || location.textContent;
    $('citeFolder').hidden=!folder;
    $('parentFolder').disabled=!folder;
    refreshReferences();
  }
  function listFolder(path,query='',restore) {
    folder=path; fileQuery.value=query;
    lookupControls('name');
    fileList.replaceChildren(); fileQuery.focus();
    if (!restore) return fileQuery.oninput();
    clearTimeout(fileTimer);
    const rows=showFiles(beginLookup(),restore.listing);
    fileList.scrollTop=restore.scroll;filesDialog.scrollTop=restore.top;
    rows[listing.entries.indexOf(restore.path)]?.focus({preventScroll:true});
  }
  fileQuery.oninput=()=>{
    clearTimeout(fileTimer); fileList.replaceChildren();
    pendingKey=null;
    const version=beginLookup();
    $('searchFileText').disabled=!fileQuery.value.trim();
    if (!contentMode()) fileTimer=setTimeout(()=>lookupFiles(version),100);
  };
  $('fileInclude').oninput=fileQuery.oninput;
  bindFindOptions('file',()=>{
    const rerun=fileList.childNodes.length>0;
    fileQuery.oninput();
    if (rerun) searchContents();
  });
  $('fileInclude').onkeydown=event=>{
    if (event.isComposing || event.key!=='Enter') return;
    event.preventDefault();
    searchContents();
  };
  $('fileLookupMode').onchange=()=>{
    lookupControls($('fileLookupMode').value);
    fileQuery.oninput();fileQuery.focus();
  };
  const fileRows='.recent-file,.file,.directory,.file-match,.more-files,.more-matches';
  function handleFileKey(key) {
    const first=fileList.querySelector(fileRows);
    if (key==='Enter' && contentMode()) {if (!$('searchFileText').disabled) searchContents();}
    else if (!first && !contentMode() && !fileList.childNodes.length) pendingKey=key;
    else if (key==='Enter') first?.click(); else first?.focus();
  }
  fileQuery.onkeydown=e=>{
    if (e.isComposing || !['Enter','ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    handleFileKey(e.key);
  };
  fileList.onkeydown=e=>{
    if (!['ArrowUp','ArrowDown'].includes(e.key) || !e.target.matches(fileRows)) return;
    e.preventDefault();
    const rows=[...fileList.querySelectorAll(fileRows)];
    const index=rows.indexOf(e.target)+(e.key==='ArrowUp'?-1:1);
    (index<0?fileQuery:rows[index])?.focus();
  };
  function goUp(parent) {
    while (folderTrail.length && folderTrail.at(-1).folder.length>parent.length) folderTrail.pop();
    const previous=folderTrail.at(-1);
    if (previous?.folder===parent) listFolder(parent,previous.query,folderTrail.pop());
    else listFolder(parent);
  }
  $('parentFolder').onclick=()=>goUp(folder.replace(/[^/]+\/$/,''));
  $('citeFolder').onclick=()=>{
    if (!folder || !validFileView(fileVersion)) return;
    if (referencePanel.hidden) citeReferences($('citeFolder').dataset.citation);
    else toggleReference($('citeFolder').dataset.citation);
  };
  $('refreshFolder').onclick=()=>listFolder(folder,fileQuery.value);
  filesDialog.addEventListener('keydown',event=>{
    if (event.isComposing) return;
    if (!referencePanel.hidden && (event.ctrlKey || event.metaKey) && event.key==='Enter') {
      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat) $('citeSelection').click();
      return;
    }
    if (event.altKey && event.key==='ArrowUp' && folder) {
      event.preventDefault();$('parentFolder').click();
    }
  },true);
  function suspendList() {
    const prior={folder,fileScope,fileVersion,listing,trail:folderTrail.slice(),
      query:fileQuery.value,include:$('fileInclude').value,options:findOptions('file'),mode:$('fileLookupMode').value,rows:[...fileList.children]};
    return ()=>{
      if (sourceDrawer.hidden || active!==prior.fileScope.topic) return;
      ({folder,fileScope,fileVersion,listing}=prior);
      folderTrail.splice(0,folderTrail.length,...prior.trail);
      fileQuery.value=prior.query;
      $('fileInclude').value=prior.include;
      setFindOptions('file',prior.options);
      lookupControls(prior.mode);
      fileList.replaceChildren(...prior.rows);
      if (!recentFiles(fileScope).length) fileList.querySelector('.recent-files')?.remove();
    };
  }
  window.browseProjectFiles=(query='',directory='')=>{
    const topic=state?.topics.find(t=>t.id===active);
    if (!topic?.root || topic.archived || filesDialog.open) return;
    setAddMenu(false);
    if (!sourceDrawer.hidden && fileScope) resumeList??=suspendList();
    fileScope={topic:topic.id,epoch:topic.epoch};
    selectReferences(false);
    $('fileInclude').value='';
    setFindOptions('file');
    folderTrail.length=0;
    filesDialog.showModal(); listFolder(directory,query.replaceAll('\\','/'));
  };
  $('browseFiles').onclick=()=>window.browseProjectFiles();
  filesDialog.addEventListener('close',()=>{
    if (filesDialog.open) return;
    clearTimeout(fileTimer);
    pendingKey=null;
    selectReferences(false);
    resumeList?.();
    resumeList=null;
  });
  const questionIndex=$('questionIndex'),questionList=$('questionList'),moreQuestions=$('moreQuestions');
  const questionQuery=$('questionQuery'),questionKind=$('questionKind');
  let indexScope,indexVersion=0,indexCursor,indexTimer;
  function questionExcerpt(item,field) {
    let text=item[field]+(field==='excerpt' && item.clipped?'…':'');
    if (item.preview && field==='excerpt' && item.highlight?.field!==field) text=text.replace(/^\/plan\s+/,'');
    const line=element('span',text,field==='preview'?'plan-excerpt':'');
    const hit=item.highlight;
    if (hit?.field===field) {
      const chars=Array.from(text),end=hit.offset+hit.length;
      line.replaceChildren(chars.slice(0,hit.offset).join(''),element('mark',chars.slice(hit.offset,end).join('')),chars.slice(end).join(''));
    }
    return line;
  }
  function questionRow(item,scope) {
    const topic=state.topics.find(t=>t.id===scope.topic);
    const valid=()=>questionIndex.open && scope===indexScope && scope.topic===active &&
      state.topics.find(t=>t.id===active)?.epoch===scope.epoch && row.isConnected;
    const row=button('',async()=>{
      if (!valid()) return;
      questionIndex.close();
      if (item.preview) await focusTurnElement(scope,item.id,'answer-'+item.id);
      else await focusQuestion(scope,item.id);
    },'question-link');
    const body=element('span','','question-excerpt');
    body.append(questionExcerpt(item,'excerpt'));
    row.append(element('small','#'+item.id),body);
    if (!item.preview) return row;
    body.append(questionExcerpt(item,'preview'));
    if (topic.archived) return row;
    const group=element('div','','plan-choice');
    const use=button('选用',async()=>{
      if (!valid() || !choosePlan(topic,item.id,true)) return;
      questionIndex.close();
      $('question').focus();
    },'use-plan');
    use.setAttribute('aria-label','将第 '+item.id+' 轮计划加入草稿');
    group.append(row,use);
    return group;
  }
  async function loadQuestions(more=false) {
    if (!questionIndex.open) return;
    clearTimeout(indexTimer);
    const ticket=++indexVersion,scope=indexScope,order=$('questionOrder').value;
    const kind=questionKind.value,query=questionQuery.value.trim();
    moreQuestions.textContent=kind==='plans'?'加载更多计划':'加载更多提问';
    questionQuery.placeholder=kind==='plans'?'查找提问或方案':'查找提问';
    questionQuery.setAttribute('aria-label',questionQuery.placeholder);
    const current=()=>ticket===indexVersion && questionIndex.open && scope.topic===active &&
      scope.epoch===state.topics.find(t=>t.id===active)?.epoch;
    moreQuestions.disabled=true;
    if (!more) {questionList.textContent='正在读取…';moreQuestions.hidden=true;}
    try {
      const data=await api('question_index',{...scope,kind,query,order,cursor:more?indexCursor:undefined});
      if (!current()) return;
      const rows=data.items.map(item=>questionRow(item,scope));
      if (more) questionList.append(...rows);else questionList.replaceChildren(...rows);
      if (!questionList.childElementCount) questionList.textContent=kind==='plans'?'没有匹配的已完成计划。':'没有匹配的提问。';
      indexCursor=data.items.at(-1)?.id;
      moreQuestions.hidden=!data.more;
      if (more) (rows[0]?.querySelector('button') || rows[0])?.focus();
    } catch(error) {
      if (current()) {if (more) notice(error);else questionList.textContent=error.message;}
    } finally {if (current()) moreQuestions.disabled=false;}
  }
  function openQuestions(kind='all') {
    indexScope={topic:active,epoch:state.topics.find(t=>t.id===active).epoch};
    questionKind.value=kind;
    questionQuery.value='';
    $('questionOrder').value='newest';
    questionIndex.showModal();questionQuery.focus();loadQuestions();
  }
  $('showQuestionIndex').onclick=()=>openQuestions();
  moreQuestions.onclick=()=>loadQuestions(true);
  questionKind.onchange=$('questionOrder').onchange=()=>loadQuestions();
  questionQuery.oninput=()=>{
    clearTimeout(indexTimer);
    indexVersion++;
    questionList.replaceChildren();
    moreQuestions.hidden=true;
    indexTimer=setTimeout(()=>loadQuestions(),140);
  };
  questionQuery.onkeydown=async e=>{
    if (e.isComposing || !['ArrowDown','Enter'].includes(e.key)) return;
    e.preventDefault();
    if (!questionList.childElementCount) {
      const ticket=indexVersion+1;
      await loadQuestions();
      if (ticket!==indexVersion || document.activeElement!==questionQuery) return;
    }
    const first=questionList.querySelector('.question-link');
    if (e.key==='Enter') first?.click();else first?.focus();
  };
  questionList.onkeydown=e=>{
    if (!e.target.matches('button')) return;
    const row=e.target.closest('.plan-choice') || e.target;
    const peer=other=>other?.querySelector(e.target.matches('.use-plan')?'.use-plan':'.question-link') || other;
    const target={ArrowDown:peer(row.nextElementSibling),ArrowUp:peer(row.previousElementSibling) || questionQuery,
      Home:peer(questionList.firstElementChild),End:peer(questionList.lastElementChild),
      ArrowLeft:e.target.closest('.plan-choice')?.querySelector('.question-link'),
      ArrowRight:row.querySelector('.use-plan')}[e.key];
    if (target) {e.preventDefault();target.focus();}
  };
  let previousApprovals;
  window.updateApprovalTopics=()=>{
    const pending=state.topics.filter(t=>t.activity==='approval' || t.activity==='input');
    const label=pending.some(t=>t.activity==='input') ? pending.some(t=>t.activity==='approval')?'待处理':'待回答' : '待审批';
    showApprovals.hidden=!pending.length;
    showApprovals.textContent=label+' · '+pending.length;
    showApprovals.setAttribute('aria-label',pending.length+' 个对话'+({待处理:'等待处理',待回答:'等待回答',待审批:'等待审批'}[label]));
    $('approvalsTitle').textContent=label+'对话';
    const signature=JSON.stringify(pending.map(t=>[t.id,t.title,t.root,t.activity]));
    if (!approvals.open || previousApprovals===signature) return;
    previousApprovals=signature;
    const focused=approvalTopics.contains(document.activeElement) ? document.activeElement.dataset.topic : null;
    approvalTopics.replaceChildren(...pending.map(t=>{
      const row=button('',async()=>{
        approvals.close();
        await select(t.id);
        if (active!==t.id || pendingSelection) return;
        focusPendingAction(t.activity);
      });
      row.dataset.topic=t.id;
      row.append(element('strong',t.title),element('small',(t.activity==='input'?'等待回答 · ':'')+(t.root || '独立对话')));
      return row;
    }));
    if (!pending.length) approvalTopics.append(element('p','当前没有待处理的请求。'));
    if (focused) (approvalTopics.querySelector('[data-topic="'+focused+'"]') ||
      approvalTopics.querySelector('button') || approvals.querySelector('[data-close]')).focus();
  };
  showApprovals.onclick=()=>{
    previousApprovals=null;
    approvals.showModal(); window.updateApprovalTopics();
    approvalTopics.querySelector('button')?.focus();
  };
  const finder = $('topicFinder'), query = $('topicQuery'), matches = $('topicMatches');
  const topicFilter=$('topicFilter'),topicScope=$('topicScope');
  let searchTimer, searchVersion = 0;
  let actionMode=false,otherQuery='';
  function availableActions() {
    const topic=state.topics.find(t=>t.id===active);
    const writableChat=topic && !topic.archived;
    const project=writableChat && topic.root;
    const items=[];
    function add(id,label,run,aliases,hint='') {
      items.push({id,label,run,aliases,hint});
    }
    if (writableChat) add('focus','回到输入框',()=>$('question').focus(),'草稿 编辑 focus composer');
    if (project) add('workspace','在当前工作区新建对话',()=>createConversation(topic),
      '项目 新建对话 new chat workspace '+workspaceName(topic.root),'Ctrl Alt N');
    add('new','新建独立对话',()=>createConversation(),'新建对话 new chat independent',project?'':'Ctrl Alt N');
    add('workspace-picker','选择工作区新建对话',()=>chooseWorkspace(),'目录 项目 文件夹 folder workspace');
    add('messages','搜索当前对话',()=>openFinder({current:true}),'查找 消息 正文 find search','Ctrl Shift F');
    add('drafts','查找对话草稿',()=>openFinder({filter:'draft'}),'未发送 暂存 draft');
    add('unread','查看未读对话',()=>openFinder({filter:'unread'}),'未读 更新 unread');
    if (topic?.origin || relatedTopics.size) add('family','查看对话分支',window.openTopicFamily,'同源 续聊 改写 来源 branch fork');
    if (project) add('files','浏览项目文件',()=>window.browseProjectFiles(),'工作区 查找 打开 源码 /files open','Ctrl P');
    if (topic?.root) add('changes','对话改动',()=>window.operations.browseChanges(),'文件 变更 差异 审阅 补丁 review changes','/diff');
    if (project) add('project-changes','工作区改动',()=>window.operations.browseChanges('',true),'项目 跨对话 写回 文件变更 workspace changes');
    if (writableChat) add('model','对话模型',()=>$('chooseModel').click(),'切换 选择 推理 强度 effort','/model');
    if (writableChat && !$('planDraftAction').hidden && !$('question').readOnly)
      add('plan',$('planDraftAction').textContent,changeDraftMode,'制定 计划','/plan');
    if (!showApprovals.hidden) add('approvals',showApprovals.textContent,()=>showApprovals.click(),'批准 审批 回答 approval');
    if (!$('showQuestionIndex').hidden) add('questions','提问记录',()=>$('showQuestionIndex').click(),'历史 目录 questions history');
    if (state.turns.length) add('plans','查找已完成计划',()=>openQuestions('plans'),'选择 方案 实施 规划 plans /implement');
    if (!$('showTopicFiles').hidden) add('topic-files','对话文件',()=>$('showTopicFiles').click(),'附件 上传 修改稿 下载 生成文件 attachments');
    add('status','会话状态',openChatStatus,'上下文 用量 统计 token usage context','/status');
    add('help','快捷键与命令',()=>openHelp($('question').getClientRects().length?$('question'):$('title')),
      '帮助 /help keyboard shortcuts','Ctrl /');
    const settingsAliases={
      config:'服务商 地址 密钥 api provider',appearance:'外观 主题 深色 浅色 字号 快捷键 theme font',
      preferences:'记忆 偏好 wiki dream memory',archivedChats:'恢复 归档 archive',webToolsDialog:'联网 搜索 web',
      plugins:'应用 扩展 mcp skill cli',channelPanel:'微信 wechat',localPanel:'沙盒 终端 网络 sandbox terminal'
    };
    for (const control of settingsButtons) {
      const panel=control.dataset.panel;
      add(panel,control.lastChild.textContent,()=>showSettings(panel),'设置 settings '+(settingsAliases[panel] || ''));
    }
    return items;
  }
  function recentActions() {
    try {
      const ids=JSON.parse(sessionStorage.getItem(recentActionsKey));
      if (Array.isArray(ids)) return ids.slice(0,4);
    } catch {}
    return [];
  }
  function selectAction(row,scroll=true) {
    matches.querySelector('[aria-selected=true]')?.setAttribute('aria-selected','false');
    if (!row) return query.removeAttribute('aria-activedescendant');
    row.setAttribute('aria-selected','true');
    query.setAttribute('aria-activedescendant',row.id);
    if (scroll) row.scrollIntoView({block:'nearest'});
  }
  function matchingActions() {
    const text=query.value.trim().toLowerCase().replace(/\s*\+\s*/g,' '),terms=text.split(/\s+/);
    const recent=recentActions(),items=[];
    for (const action of availableActions()) {
      const {id,label,hint,aliases}=action;
      const haystack=[label,hint,aliases].join(' ').toLowerCase();
      if (!terms.every(term=>haystack.includes(term))) continue;
      const rank=!text || label===text || hint.toLowerCase()===text ? 0 : label.includes(text) ? 1 : 2;
      const index=recent.indexOf(id);
      items.push({...action,rank,order:index<0?recent.length:index});
    }
    items.sort((a,b)=>a.rank-b.rank || a.order-b.order);
    matches.replaceChildren();
    let section='';
    for (const {id,label,run,hint,order} of items) {
      const group=order<recent.length?'最近使用':settingsButtons.some(button=>button.dataset.panel===id)?'设置':'工作台';
      if (!text && group!==section) {
        section=group;
        if (group==='最近使用' || matches.childElementCount) matches.append(element('div',group,'action-heading'));
      }
      const row=button('',async()=>{
        if (!finder.open || !row.isConnected || pendingSelection) return;
        const updated=[id,...recent.filter(item=>item!==id)].slice(0,4);
        try {sessionStorage.setItem(recentActionsKey,JSON.stringify(updated));} catch {}
        finder.close();window.closeTopicNavigation?.();
        await run();
      },'workbench-action');
      row.id='action-'+id;
      row.tabIndex=-1;
      row.setAttribute('role','option');
      row.setAttribute('aria-selected','false');
      row.append(element('span',label));
      if (hint) row.append(element(hint.startsWith('/')?'code':'kbd',hint));
      matches.append(row);
    }
    if (!items.length) matches.append(element('p','没有匹配的操作。'));
    matches.scrollTop=0;
    selectAction(matches.querySelector('button'),false);
  }
  function messageMatches(hit,group) {
    const primary=$(hit.field+'-'+(hit.input_id ?? hit.id));
    const turn=(historical?.turns || state.turns).find(t=>t.id===hit.id);
    const messages=new Set([primary]);
    function add(field,id) {
      if (group.field==='all' || group.field===field) messages.add($(field+'-'+id));
    }
    if (turn) {
      add('question',turn.id);
      for (const note of turn.inputs || []) add('input',note.id);
      for (const file of turn.attachments || []) add('attachment',file.id);
      for (const event of turn.events) {
        if (event.tool==='request_user_input') add('clarification',event.prompt_id);
      }
      add('answer',turn.id);
    }
    const pattern=literalExpression(group.text,group.options);
    const blocks=[];
    let count=0;
    for (const message of messages) {
      if (!message) continue;
      const walker=document.createTreeWalker(message,NodeFilter.SHOW_TEXT);
      let container,nodes=[];
      function collect() {
        const body=nodes.map(node=>node.data).join('');
        const offsets=[];
        for (const match of body.matchAll(pattern)) offsets.push(match.index);
        if (offsets.length) {
          blocks.push({message,nodes,offsets,first:count});
          count+=offsets.length;
        }
      }
      while (walker.nextNode()) {
        const node=walker.currentNode;
        if (node.parentElement.closest('button:not(.cite,.attachment-open),.md-code-tools,.md-table-tools,.turn-input small,.plan-question label,.answer-prefix')) continue;
        const block=node.parentElement.closest('p,pre,li,h1,h2,h3,h4,h5,h6,td,th') || message;
        if (container!==block) {
          if (nodes.length) collect();
          container=block;nodes=[];
        }
        nodes.push(node);
      }
      if (nodes.length) collect();
    }
    return {primary,blocks,count,length:group.text.length};
  }
  function revealOccurrence(current,index) {
    const block=current.blocks.findLast(part=>part.first<=index);
    const message=block?.message || current.primary;
    if (!message?.isConnected || (block && !block.nodes[0].isConnected)) return false;
    const folded=message.closest('.long-question');
    if (folded) folded.open=true;
    const code=block?.nodes[0].parentElement.closest('.md-code-block');
    if (code?.querySelector('pre[hidden]')) PersonalbotMarkdown.foldCode(code,false);
    message.focus({preventScroll:true});
    CSS.highlights?.delete('message-match');
    if (!block) {
      message.scrollIntoView({block:'start'});
      return true;
    }
    const start=block.offsets[index-block.first],end=start+current.length,range=new Range();
    let offset=0;
    for (const node of block.nodes) {
      const next=offset+node.length;
      if (offset<=start && start<next) range.setStart(node,start-offset);
      if (offset<end && end<=next) {range.setEnd(node,end-offset);break;}
      offset=next;
    }
    if (window.Highlight) CSS.highlights.set('message-match',new Highlight(range));
    const rect=range.getBoundingClientRect(),chat=$('chat');
    const scroll=range.startContainer.parentElement.closest('pre,.md-table');
    if (scroll) {
      const area=scroll.getBoundingClientRect();
      if (rect.left<area.left || rect.right>area.right) {
        scroll.scrollLeft+=rect.left-area.left-Math.max(12,(area.width-rect.width)/2);
      }
    }
    chat.scrollTop+=rect.top-chat.getBoundingClientRect().top-chat.clientHeight/3;
    return true;
  }
  let activeMatches,listedMatches;
  window.clearMessageMatches=nextTopic=>{
    if (nextTopic && activeMatches?.destination===nextTopic) return;
    activeMatches=null;$('matchNav').hidden=true;CSS.highlights?.delete('message-match');
    $('matchPosition').textContent=$('matchPosition').title='';
  };
  function renderMatchNav(group) {
    const count=group.current?.count || 0;
    $('matchNav').hidden=false;
    $('showMatches').disabled=group.busy;
    const part=count>1?' · 本轮 '+(group.position+1)+'/'+count:'';
    const workspace=group.root?'当前工作区 · ':'独立对话 · ';
    const scope={all:'全部对话 · ',workspace,family:'同源对话 · ',topic:''}[group.scope];
    $('matchPosition').textContent=(group.index+1)+' / '+group.hits.length+(group.more?'+':'')+part+' · '+scope+group.text;
    $('matchPosition').title=$('matchPosition').textContent;
    $('previousMatch').disabled=group.busy || (group.index===0 && !group.position);
    $('nextMatch').disabled=group.busy || (!group.more && group.index===group.hits.length-1 && group.position+1>=count);
  }
  async function showHit(hit,group,position,index) {
    const id=hit.field+'-'+(hit.input_id ?? hit.id);
    if (!$(id) && historical) showLatest();
    if (!$(id) && state.has_earlier) await loadEarlier(hit.id);
    if (active!==hit.topic || group!==activeMatches) return;
    if (!$(id)) throw Error('消息已变化，请重新搜索。');
    const current=messageMatches(hit,group);
    const last=Math.max(0,current.count-1);
    position=position<0 ? last : Math.min(position,last);
    Object.assign(group,{current,position,index});
    renderMatchNav(group);
    revealOccurrence(current,position);
  }
  function matchesScope(group,topic) {
    if (!topic) return false;
    if (group.scope==='family') {
      if (group.catalog!==sidebarTopicById) {
        group.catalog=sidebarTopicById;
        group.family=sidebarTopicById.has(group.anchor)?topicFamily(group.anchor):new Map();
      }
      return group.family.has(sidebarTopicById.get(topic.id));
    }
    if (group.scope==='workspace') return topic.root===group.root;
    return group.scope==='all' || topic.id===group.topic;
  }
  function pruneMatches(group) {
    const topics=sidebarTopicById;
    const selected=group.hits[group.index];
    group.hits=group.hits.filter(hit=>matchesScope(group,topics.get(hit.topic)));
    if (selected) group.index=group.hits.indexOf(selected);
    return topics;
  }
  window.syncMatchTopics=()=>{
    if (finder.open && listedMatches) {
      const selected=document.activeElement.dataset.hit;
      const top=matches.scrollTop;
      displayResults(listedMatches,searchVersion);
      matches.scrollTop=top;
      if (selected) (matches.querySelector('[data-hit="'+selected+'"]') || query).focus({preventScroll:true});
    }
    if (!activeMatches || activeMatches.destination) return;
    pruneMatches(activeMatches);
    if (activeMatches.index<0) window.clearMessageMatches();
    else renderMatchNav(activeMatches);
  };
  async function nextMatches(group) {
    return api('search_messages',{query:group.text,topic:group.anchor ?? group.topic,scope:group.scope,field:group.field,...group.options,
      before:group.before,search_root:group.root});
  }
  function appendMatchesPage(group,result) {
    group.hits.push(...result.matches);
    group.more=result.more;
    group.before=result.matches.at(-1)?.id;
  }
  async function visitMatch(group,index,position,fromList=false) {
    const hit=group.hits[index];
    if (!hit) return;
    if (fromList || active!==hit.topic) {
      group.destination=hit.topic;
      try {
        if (!await select(hit.topic,{resumeReading:false,searchRoot:group.root,searchFamily:group.anchor})) return;
      } finally {group.destination=null;}
      if ((!fromList && activeMatches!==group) || active!==hit.topic) return;
      if (!matchesScope(group,state.topics.find(t=>t.id===active))) {
        window.clearMessageMatches();
        throw Error('对话已变化，请重新搜索。');
      }
      group.topic=active;
      activeMatches=group;
      Object.assign(group,{index,position:0,current:null});
      renderMatchNav(group);
    }
    await showHit(hit,group,position,index);
  }
  async function stepMatch(delta) {
    const group=activeMatches;
    if (!group || active!==group.topic || group.busy) return;
    const position=group.position+delta;
    const within=position>=0 && position<group.current?.count;
    const index=within?group.index:group.index+delta;
    if (index<0 || (index>=group.hits.length && !group.more)) return;
    if (within && revealOccurrence(group.current,position)) {
      group.position=position;
      renderMatchNav(group);
      return;
    }
    group.busy=true;renderMatchNav(group);
    try {
      if (index===group.hits.length) {
        const result=await nextMatches(group);
        if (activeMatches!==group || active!==group.topic) return;
        appendMatchesPage(group,result);
      }
      await visitMatch(group,index,within?position:delta<0?-1:0);
    } finally {group.busy=false;if (activeMatches===group) renderMatchNav(group);}
  }
  $('previousMatch').onclick=()=>stepMatch(-1).catch(notice);
  $('nextMatch').onclick=()=>stepMatch(1).catch(notice);
  $('closeMatches').onclick=()=>{window.clearMessageMatches();$('chat').focus({preventScroll:true});};
  $('showMatches').onclick=()=>{
    if (activeMatches && !activeMatches.busy) openFinder({current:true,results:activeMatches});
  };
  function displayResults(group,version,more=false) {
    listedMatches=group;
    const prior=group.hits.length;
    const topics=pruneMatches(group);
    const first=more && prior===group.hits.length ? matches.querySelectorAll('[data-hit]').length : 0;
    if (first) matches.querySelector('.more-matches')?.remove();
    else matches.replaceChildren();
    for (let i=first;i<group.hits.length;i++) {
      const hit=group.hits[i],topic=topics.get(hit.topic);
      const row=button('',async()=>{
        if (!finder.open || version!==searchVersion || group.busy) return;
        const index=group.hits.indexOf(hit);
        if (index<0 || !matchesScope(group,state.topics.find(t=>t.id===hit.topic))) {
          displayResults(group,version);
          return;
        }
        group.scroll=matches.scrollTop;
        finder.close();
        group.busy=true;
        try {await visitMatch(group,index,index===group.index?group.position:0,true);}
        finally {
          group.busy=false;
          if (activeMatches===group) renderMatchNav(group);
        }
      });
      row.dataset.hit=hit.id;
      if (i===group.index) row.setAttribute('aria-current','true');
      const matched=hit.matched || group.text;
      const snippet=element('small',hit.snippet);
      const index=hit.match_offset==null?hit.snippet.indexOf(matched):Array.from(hit.snippet).slice(0,hit.match_offset).join('').length;
      if (index>=0) snippet.replaceChildren(hit.snippet.slice(0,index),element('mark',matched),hit.snippet.slice(index+matched.length));
      const heading=element('span','','result-heading');
      const prefix=group.scope==='family'?'#'+topic.id+' ':'';
      heading.append(element('strong',(topic.archived?'已归档 · ':'')+prefix+topic.title));
      const kind={question:'提问',answer:'回复',input:'补充',clarification:'规划问答',attachment:'附件'}[hit.field];
      const workspace=topic.root?workspaceName(topic.root):'独立对话';
      const detail=element('span',group.scope==='all'?kind+' · '+workspace:kind);
      detail.title=topic.root || workspace;
      heading.append(detail);
      snippet.title=hit.snippet;
      row.append(heading,snippet);
      matches.append(row);
    }
    if (group.more) {
      const buttonMore=button('更多匹配消息',async()=>{
        buttonMore.disabled=true;
        group.loading=true;
        await searchMessages(group,version,buttonMore);
      },'more-matches');
      buttonMore.disabled=!!group.loading;
      matches.append(buttonMore);
    }
    if (!matches.childElementCount) matches.append(element('p','没有找到匹配的消息。'));
    if (more) matches.children[first]?.focus();
  }
  async function searchMessages(group,version,moreButton) {
    try {
      const result=await nextMatches(group);
      if (!finder.open || version!==searchVersion) return;
      group.loading=false;
      appendMatchesPage(group,result);
      displayResults(group,version,!!moreButton);
    } catch (error) {
      if (finder.open && version===searchVersion) {
        if (moreButton) {
          group.loading=false;
          const more=matches.querySelector('.more-matches');
          if (more) more.disabled=false;
          notice(error);
        }
        else matches.replaceChildren(element('p',error.message));
      }
    }
  }
  function topicFamily(start=active) {
    const children=new Map(),route=new Map(),family=new Map();
    for (const topic of state.topics) {
      if (!topic.origin) continue;
      const parent=topic.origin.source_topic;
      if (!children.has(parent)) children.set(parent,[]);
      children.get(parent).push(topic);
    }
    let root=start;
    while (sidebarTopicById.get(root)?.origin) {
      const origin=sidebarTopicById.get(root).origin;
      if (route.has(origin.source_topic)) break;
      root=origin.source_topic;
      route.set(root,origin.source_turn);
    }
    const stack=[{id:root,depth:0}];
    while (stack.length) {
      const {id,depth}=stack.pop();
      const topic=sidebarTopicById.get(id);
      if (family.has(topic)) continue;
      if (topic) {
        const ref=topic.origin;
        let label='原对话';
        if (ref) {
          const parent=sidebarTopicById.has(ref.source_topic)?'来自 #'+ref.source_topic+' 第 '+ref.source_turn+' 轮':'来源已删除';
          label=branchKind(ref)+' · '+parent;
        }
        family.set(topic,{label,depth,turn:route.get(id) || ref?.turn});
      }
      const next=children.get(id);
      if (!next) continue;
      next.sort((a,b)=>b.origin.source_turn-a.origin.source_turn || b.id-a.id);
      for (const child of next) stack.push({id:child.id,depth:topic?depth+1:depth});
    }
    return family;
  }
  function matchesStatus(topic,mode) {
    if (mode==='all' || mode==='draft') return true;
    if (mode==='archived') return topic.archived;
    if (topic.archived) return false;
    if (mode==='unread') return topic.unread_turn;
    if (mode==='active') return topic.activity;
    if (mode==='pending') return ['approval','input'].includes(topic.activity);
    return topic.pinned;
  }
  function filterTopics(preserve=false) {
    clearTimeout(searchTimer);
    listedMatches=null;
    const version = ++searchVersion;
    if (actionMode) return matchingActions();
    if ($('searchMessages').checked) {
      const text = query.value.trim();
      matches.replaceChildren();
      if (text) matches.append(element('p','正在搜索…'));
      const scope=$('searchScope').value;
      const root=scope==='workspace'?state.topics.find(t=>t.id===active)?.root:undefined;
      const group={topic:active,scope,root,text,field:$('searchField').value,options:findOptions('message'),hits:[],busy:false};
      if (scope==='family') group.anchor=active;
      if (text) searchTimer = setTimeout(() => searchMessages(group,version), 180);
      return;
    }
    const selected=preserve && document.activeElement.dataset.resultTopic;
    const focusedMore=preserve && document.activeElement.matches('#topicMatches .more-matches');
    const top=preserve?matches.scrollTop:0;
    const limit=preserve?Math.max(60,matches.querySelectorAll('[data-result-topic]').length):60;
    const mode=topicFilter.value,root=state.topics.find(t=>t.id===active)?.root;
    const terms = query.value.trim().toLocaleLowerCase().split(/\s+/);
    const found=[];
    const family=topicScope.value==='family'?topicFamily():null;
    for (const topic of family?family.keys():state.topics) {
      if (topicScope.value==='workspace' && topic.root!==root) continue;
      if (!matchesStatus(topic,mode)) continue;
      let draft='';
      if (mode==='draft') {
        const text=readDraft(topic.id).trim();
        draft=[text,...AttachmentUI.draftNames(topic.id)].filter(Boolean).join(' · ');
        if (!draft) continue;
      }
      const group = topic.root ? workspaceName(topic.root) : '独立对话';
      const branch=family?.get(topic);
      const detail=[topic.archived?'已归档':'',branch?.label,group,branch?'':topic.root].filter(Boolean).join(' · ');
      const title=branch?'#'+topic.id+' '+topic.title:topic.title;
      const searchable=[topic.title,group,topic.root,topic.archived?'已归档':'',draft].join(' ').toLocaleLowerCase();
      if (!terms.every(term=>branch && /^#\d+$/.test(term)?term==='#'+topic.id:searchable.includes(term))) continue;
      found.push({topic,title,detail,draft,branch});
    }
    matches.replaceChildren();
    let offset=0;
    function appendPage(moveFocus) {
      const page=found.slice(offset,offset+(moveFocus?60:limit));
      offset+=page.length;
      const rows=page.map(({topic,title,detail,draft,branch})=>{
        const row = button('', async () => {
          finder.close();
          if (topic.root) collapsed.delete(topic.root);
          const latest=['pending','active','unread'].includes(mode);
          if (branch?.turn && !latest && mode!=='draft') return openRelatedTopic(topic.id,branch.turn);
          if (!await select(topic.id,{resumeReading:!latest})) return;
          const current=state.topics.find(t=>t.id===topic.id);
          if (latest && !nearLatest($('chat'))) $('latestMessage').click();
          if (mode==='draft' && !current.archived) $('question').focus();
          else if (mode==='pending' && ['approval','input'].includes(current.activity)) focusPendingAction(current.activity);
          else $('title').focus({preventScroll: true});
        });
        row.dataset.resultTopic=topic.id;
        const heading=element('div','','result-heading');
        const activity={approval:'等待审批',input:'等待回答',running:'正在处理'}[topic.activity];
        const label=activity || (!topic.archived && (topic.unread_turn?'未读':topic.pinned?'已固定':''));
        if (branch) {
          row.className='family-topic';
          row.style.setProperty('--depth',Math.min(branch.depth,4));
          row.title=[title,detail,topic.root].filter(Boolean).join(' · ');
        }
        heading.append(element('strong',title));
        if (label) heading.append(element('span',label));
        row.append(heading,element('small',detail));
        if (draft) row.append(element('small',draft.replace(/\s+/g,' ').slice(0,160)));
        if (topic.id === active) row.setAttribute('aria-current', 'page');
        return row;
      });
      matches.append(...rows);
      if (moveFocus) rows[0]?.focus();
      if (offset<found.length) {
        const more=button('更多匹配对话',async()=>{more.remove();appendPage(true);},'more-matches');
        matches.append(more);
      }
    }
    appendPage(false);
    if (!found.length) matches.append(element('p','没有匹配的对话。'));
    matches.scrollTop=top;
    if (selected || focusedMore) {
      const target=matches.querySelector(selected?'[data-result-topic="'+selected+'"]':'.more-matches');
      (target || query).focus({preventScroll:true});
    }
  }
  window.syncTopicResults=()=>{
    if (finder.open && !actionMode && !$('searchMessages').checked) filterTopics(true);
  };
  function openFinder({current=false,actions=false,results=null,filter='all',scope='all'}={}) {
    if (!state || !$('settingsPage').hidden || document.querySelector('dialog[open]')) return;
    query.value = results?.text || ''; actionMode=actions;
    otherQuery='';
    $('searchMessages').checked = current;
    topicFilter.value=filter;
    const hideFamily=!sidebarTopicById.get(active)?.origin && !relatedTopics.size;
    topicScope.options[2].hidden=$('searchScope').options[3].hidden=hideFamily;
    topicScope.value=results?.scope==='family'?'family':scope;
    setFindOptions('message',results?.options);
    $('searchScope').value=results?.scope || (current ? 'topic' : 'all');
    $('searchField').value=results?.field || 'all';
    topicScope.options[1].textContent=$('searchScope').options[2].textContent=state.topics.find(t=>t.id===active)?.root ? '当前工作区' : '独立对话分组';
    updateSearchMode(results);
    finder.showModal();
    if (results) {
      matches.scrollTop=results.scroll || 0;
      const row=matches.querySelector('[aria-current=true]');
      if (row) {
        row.focus({preventScroll:true});
        row.scrollIntoView({block:'nearest'});
        return;
      }
    }
    query.focus();
  }
  $('findTopic').addEventListener('click', ()=>openFinder());
  $('unreadTopics').onclick=()=>openFinder({filter:'unread'});
  window.openTopicFamily=()=>openFinder({scope:'family'});
  function updateSearchMode(results) {
    const content = $('searchMessages').checked;
    $('finderTitle').textContent=actionMode?'工作台操作':'搜索对话';
    $('finderMode').textContent=actionMode?'搜索对话':'查找操作';
    $('searchFilters').hidden=actionMode;
    $('messageOptions').hidden=actionMode || !content;
    matches.setAttribute('aria-label',actionMode?'匹配的操作':'匹配的对话');
    matches.setAttribute('role',actionMode?'listbox':'group');
    if (actionMode) {
      query.setAttribute('role','combobox');
      query.setAttribute('aria-controls',matches.id);
      query.setAttribute('aria-autocomplete','list');
      query.setAttribute('aria-expanded','true');
    } else {
      for (const attribute of ['role','aria-controls','aria-autocomplete','aria-expanded','aria-activedescendant'])
        query.removeAttribute(attribute);
    }
    $('searchScope').hidden=$('searchField').hidden=!content;
    topicScope.hidden=topicFilter.hidden=content;
    query.placeholder = actionMode ? '输入操作名称或命令' : content ? '搜索消息或附件名' :
      topicFilter.value==='draft'?'搜索草稿、附件名或对话':topicScope.value==='family'?'输入对话名称或 #编号':'输入对话名称、工作区或路径';
    query.setAttribute('aria-label', query.placeholder);
    query.maxLength = content ? 200 : 2048;
    if (results) {
      clearTimeout(searchTimer);
      displayResults({...results,current:null,hits:results.hits.slice()},++searchVersion);
    } else filterTopics();
  }
  $('finderMode').onclick=()=>{
    actionMode=!actionMode;
    [query.value,otherQuery]=[otherQuery,query.value];
    updateSearchMode();
    query.focus();
  };
  $('searchMessages').addEventListener('change', () => {
    const messages=$('searchScope');
    if ($('searchMessages').checked) {
      if (messages.value!=='topic' || topicScope.value!=='all') messages.value=topicScope.value;
    } else topicScope.value=messages.value==='topic'?'all':messages.value;
    updateSearchMode();
    query.focus();
  });
  topicFilter.onchange=topicScope.onchange=()=>{updateSearchMode();query.focus();};
  bindFindOptions('message',()=>{filterTopics();query.focus();});
  $('searchScope').addEventListener('change',()=>{filterTopics();query.focus();});
  $('searchField').addEventListener('change',()=>{filterTopics();query.focus();});
  finder.addEventListener('close', () => {
    if (finder.open) return;
    clearTimeout(searchTimer); ++searchVersion;
    listedMatches=null;
    matches.replaceChildren();
  });
  query.addEventListener('input',()=>filterTopics());
  finder.addEventListener('keydown', event => {
    if (event.isComposing || event.target.matches('select')) return;
    const key=event.key.toLowerCase();
    if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.shiftKey?key==='p':key==='k')) {
      event.preventDefault();
      if (actionMode!==event.shiftKey) $('finderMode').click();
      query.select();
      return;
    }
    const rows = [...matches.querySelectorAll('button')];
    if (actionMode && event.target===query && rows.length) {
      const index=rows.indexOf(matches.querySelector('[aria-selected=true]'));
      if (event.key==='Enter') {
        event.preventDefault();
        if (!event.repeat) rows[index]?.click();
      } else if (['ArrowDown','ArrowUp'].includes(event.key)) {
        event.preventDefault();
        selectAction(rows[(index+(event.key==='ArrowDown'?1:-1)+rows.length)%rows.length]);
      }
      return;
    }
    const index = rows.indexOf(document.activeElement);
    if (event.key === 'Enter' && (document.activeElement === query || index >= 0)) {
      event.preventDefault();
      rows[Math.max(index, 0)]?.click();
    } else if (['ArrowDown', 'ArrowUp'].includes(event.key) && rows.length) {
      event.preventDefault();
      const next = event.key === 'ArrowDown' ? (index + 1) % rows.length
        : (index <= 0 ? rows.length - 1 : index - 1);
      rows[next].focus();
    }
  });
  document.addEventListener('keydown', event => {
    const key=event.key.toLowerCase();
    if (event.defaultPrevented || event.isComposing) return;
    if (event.altKey && !event.ctrlKey && !event.shiftKey && !event.metaKey &&
        ['ArrowUp','ArrowDown'].includes(event.key) && state && $('settingsPage').hidden &&
        !document.querySelector('dialog[open]') && !event.target.closest('select,[role=menu],aside')) {
      event.preventDefault();
      if (!event.repeat) stepConversation(event.key==='ArrowDown'?1:-1).catch(notice);
      return;
    }
    if (key==='n' && event.ctrlKey && event.altKey && !event.shiftKey && !event.metaKey &&
        !event.getModifierState('AltGraph') && state && $('settingsPage').hidden && !document.querySelector('dialog[open]')) {
      event.preventDefault();
      const topic=state.topics.find(t=>t.id===active);
      if (!event.repeat) createConversation(topic?.root && !topic.archived ? topic : null).catch(notice);
      return;
    }
    if (key==='escape' && activeMatches && !event.isComposing && !event.defaultPrevented &&
        event.target.closest('#matchNav,#chat') && !event.target.closest('input,textarea,[contenteditable],dialog,[role=menu]')) {
      event.preventDefault();$('closeMatches').click();return;
    }
    if (key==='f3' && !event.ctrlKey && !event.metaKey && !event.altKey && activeMatches &&
        !event.isComposing && $('settingsPage').hidden && sourceDrawer.hidden && !document.querySelector('dialog[open]')) {
      event.preventDefault();
      stepMatch(event.shiftKey?-1:1).catch(notice);return;
    }
    const current=event.shiftKey && key==='f';
    const actions=event.shiftKey && key==='p';
    const files=!event.shiftKey && key==='p' && state?.topics.some(t=>t.id===active && t.root && !t.archived);
    const help=!event.shiftKey && key==='/';
    if ((event.ctrlKey || event.metaKey) && !event.altKey && (actions || files || current || help || (!event.shiftKey && key==='k')) &&
        state &&
        $('settingsPage').hidden && !document.querySelector(files?'dialog[open]:not(#sourceSheet)':'dialog[open]')) {
      event.preventDefault();
      if (files) window.browseProjectFiles();
      else if (help) openHelp(document.activeElement); else openFinder({current,actions});
    }
  });

  function closeNavigation(focusTarget = openButton) {
    if (!document.body.classList.contains('topic-navigation-open')) return;
    document.body.classList.remove('topic-navigation-open');
    openButton.setAttribute('aria-expanded', 'false');
    focusTarget.focus({preventScroll: true});
  }

  openButton.addEventListener('click', () => {
    if (!narrow.matches) return;
    document.body.classList.add('topic-navigation-open');
    openButton.setAttribute('aria-expanded', 'true');
    closeButton.focus();
    revealCurrentTopic();
  });
  closeButton.addEventListener('click', () => closeNavigation());
  navigation.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    if (document.body.classList.contains('source-split')) {
      event.preventDefault();
      setSidebarCollapsed(true);
      toggle.focus();
      return;
    }
    if (!narrow.matches) return;
    event.preventDefault();
    closeNavigation();
  });

  navigation.addEventListener('click', event => {
    if (event.target.closest('#openSettingsMenu')) closeNavigation();
  }, true);

  narrow.addEventListener('change', () => {
    if (!narrow.matches) {
      if (document.body.classList.contains('topic-navigation-open')) {
        closeNavigation(document.getElementById('new'));
      }
    } else if (navigation.contains(document.activeElement)) {
      openButton.focus({preventScroll: true});
    }
  });

  window.closeTopicNavigation = () => closeNavigation(document.getElementById('title'));
})();
