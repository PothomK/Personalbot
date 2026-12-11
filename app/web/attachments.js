'use strict';

const AttachmentUI = (() => {
  const drafts = new Map();
  const maxFile = 8 * 1024 * 1024, maxTotal = 2 * maxFile;
  const textExt = new Set('txt text log md markdown rst csv tsv json jsonl geojson xml yaml yml toml ini cfg conf properties sql py pyi js mjs cjs ts jsx tsx css scss less html htm vue svelte c cc cpp cxx h hh hpp cs fs fsx java kt kts swift go rs rb php lua sh bash zsh fish ps1 psm1 bat cmd r tex cmake gradle proto diff patch env gitignore dockerignore lock'.split(' '));
  const named = new Set(['makefile','dockerfile','license','readme','gemfile','rakefile']);
  const imageExt = new Set(['png','jpg','jpeg','gif','webp']);
  const visionMessage = '当前模型未启用图片输入。请切换到支持图片的模型，或在「模型连接」中开启图片输入。';
  const suffix = file => file.name.toLowerCase().split('.').pop();
  let topicId, cfg = {}, input, pickerTopic,pickerFile;
  let lastFiles,lastVision;
  const previewUrls=[];
  let previewVersion=0,storedImageUrl,draggedFile,refocusChip;

  function resetPreview() {
    ++previewVersion;
    const image=$('attachmentImage');
    image.onload=image.onerror=null;
    image.removeAttribute('src');image.hidden=true;image.alt='';image.style.width='';
    $('imageViewport').hidden=$('imageControls').hidden=$('attachmentNav').hidden=true;
    $('previousAttachment').onclick=$('nextAttachment').onclick=null;
    $('attachmentOrder').hidden=true;
    $('workspaceMediaActions').hidden=true;
    $('citeMedia').onclick=$('attachMedia').onclick=null;
    $('attachmentEarlier').onclick=$('attachmentLater').onclick=null;
    $('attachmentTitle').textContent=$('attachmentMeta').textContent=$('attachmentStatus').textContent='';
    $('attachmentText').textContent='';$('attachmentText').hidden=true;
    $('attachmentStatus').hidden=$('attachmentPages').hidden=true;
    $('attachmentPages').replaceChildren();
    if (storedImageUrl) {URL.revokeObjectURL(storedImageUrl);storedImageUrl=null;}
  }

  function imageControls() {
    const frame=$('imageViewport'),image=$('attachmentImage');
    let drag;
    function scale() {return image.getBoundingClientRect().width/image.naturalWidth;}
    function report() {
      if (frame.hidden || !image.naturalWidth) return;
      const ratio=scale();
      $('imageScale').textContent=Math.max(1,Math.round(ratio*100))+'%';
      $('imageSmaller').disabled=ratio<=.05;
      $('imageLarger').disabled=ratio>=8;
      $('imageActual').disabled=Math.abs(ratio-1)<.001;
      $('imageFit').disabled=!image.style.width;
      frame.classList.toggle('pan',frame.scrollWidth>frame.clientWidth || frame.scrollHeight>frame.clientHeight);
    }
    function zoom(ratio) {
      if (frame.hidden || !image.naturalWidth) return;
      const rect=image.getBoundingClientRect();
      const x=(frame.scrollLeft+frame.clientWidth/2)/Math.max(frame.clientWidth,rect.width);
      const y=(frame.scrollTop+frame.clientHeight/2)/Math.max(frame.clientHeight,rect.height);
      image.style.width=ratio ? Math.max(.05,Math.min(8,ratio))*image.naturalWidth+'px' : '';
      frame.classList.toggle('fit',!ratio);
      frame.scrollLeft=x*image.width-frame.clientWidth/2;
      frame.scrollTop=y*image.height-frame.clientHeight/2;
      report();
    }
    $('imageLarger').onclick=()=>zoom(scale()*1.5);
    $('imageSmaller').onclick=()=>zoom(scale()/1.5);
    $('imageActual').onclick=()=>zoom(1);
    $('imageFit').onclick=()=>zoom(0);
    image.ondblclick=()=>zoom(image.style.width?0:1);
    frame.onpointerdown=event=>{
      if (event.button || !event.isPrimary || event.pointerType==='touch' || !frame.classList.contains('pan')) return;
      drag={id:event.pointerId,x:event.clientX+frame.scrollLeft,y:event.clientY+frame.scrollTop};
      frame.setPointerCapture(event.pointerId);
    };
    frame.onpointermove=event=>{
      if (drag?.id!==event.pointerId) return;
      frame.scrollLeft=drag.x-event.clientX;
      frame.scrollTop=drag.y-event.clientY;
    };
    frame.onlostpointercapture=()=>{drag=null;};
    const observer=new ResizeObserver(report);
    observer.observe(frame);
    observer.observe(image);
    $('attachmentPreview').addEventListener('keydown',event=>{
      if (event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return;
      const photo={'-':'imageSmaller','+':'imageLarger','=':'imageLarger','0':'imageFit','1':'imageActual'};
      if (!frame.hidden && Object.hasOwn(photo,event.key)) {
        event.preventDefault();$(photo[event.key]).click();
      } else if (!$('attachmentNav').hidden && !event.shiftKey && ['ArrowLeft','ArrowRight'].includes(event.key)) {
        if (event.target===frame && frame.scrollWidth>frame.clientWidth) return;
        event.preventDefault();$(event.key==='ArrowLeft'?'previousAttachment':'nextAttachment').click();
      }
    });
  }

  function vision(settings) {
    if (typeof settings?.vision === 'boolean') return settings.vision;
    return settings?.provider === 'OpenAI' && /^gpt-4(?:\.1(?:-mini|-nano)?|o(?:-mini)?)(?:-\d{4}-\d{2}-\d{2})?$/i.test(settings?.model || '');
  }
  function choose(file) {
    pickerTopic=topicId;pickerFile=file;
    input.multiple=!file;input.click();
  }
  function add(topic, chosen,replacing) {
    const next = [...(drafts.get(topic) || [])];
    if (replacing && !next.includes(replacing)) return;
    for (const file of chosen) {
      const ext = suffix(file);
      if (!textExt.has(ext) && !imageExt.has(ext) && !named.has(file.name.toLowerCase()) && !['docx','pdf'].includes(ext)) {
        throw Error('暂不支持此附件格式：' + file.name);
      }
      if (file.size > maxFile) throw Error('单个附件最大 8 MiB：' + file.name);
      const candidates=next.filter(f=>f.missing && f.name===file.name && f.size===file.size);
      const exact=candidates.filter(f=>f.lastModified===file.lastModified);
      if (!replacing && candidates.length>1 && exact.length!==1) throw Error('存在多个同名同大小的附件，请分别点击对应的「重新选择」。');
      const index=next.indexOf(replacing || exact[0] || candidates[0]);
      if (index>=0) next[index]=file;else next.push(file);
    }
    if (next.length > 8 || next.reduce((total, f) => total + f.size, 0) > maxTotal) {
      throw Error('每条消息最多 8 个附件，合计最大 16 MiB。');
    }
    storeFiles(topic,next);
    render(topicId, cfg);
    composerState();
  }
  function storeFiles(topic,files) {
    if (files.length) drafts.set(topic,files);else drafts.delete(topic);
    const key='personalbot-draft-copies:'+topic;
    try {
      if (files.length) sessionStorage.setItem(key,JSON.stringify(files.map(f=>f.copy_id?f:{
        missing:true,name:f.name,size:f.size,lastModified:f.lastModified})));
      else sessionStorage.removeItem(key);
    } catch {}
  }
  function attachControls() {
    input = document.createElement('input');
    input.type = 'file'; input.multiple = true; input.hidden = true; input.id = 'attachmentInput';
    input.setAttribute('aria-label','选择附件');
    document.body.append(input);
    imageControls();
    $('showTopicFiles').onclick=openFileIndex;
    $('attachmentPreview').addEventListener('close',()=>{
      if ($('attachmentPreview').open) return;
      resetPreview();
      if (refocusChip?.isConnected && !document.querySelector('dialog[open]')) refocusChip.focus();
      refocusChip=null;
    });
    input.onchange = () => {
      try { if (pickerTopic === topicId && canAttach()) add(pickerTopic,input.files,pickerFile); }
      catch (error) { notice(error); }
      input.value='';pickerFile=null;
    };
    const main = document.querySelector('main');
    const canAttach = () => topicId != null && !$('composer').hidden && !$('plus').disabled;
    $('question').addEventListener('paste', ev => {
      const files = ev.clipboardData?.files;
      if (!files?.length) return;
      if (!ev.clipboardData.getData('text/plain')) ev.preventDefault();
      if (!canAttach()) return;
      try { add(topicId, files); }
      catch (error) { notice(error); }
    });
    main.addEventListener('dragover', ev => {
      if (!ev.dataTransfer.types.includes('Files')) return;
      ev.preventDefault();
      if (canAttach()) main.classList.add('drop-files');
    });
    main.addEventListener('dragleave', ev => {
      if (!main.contains(ev.relatedTarget)) main.classList.remove('drop-files');
    });
    main.addEventListener('drop', ev => {
      if (!ev.dataTransfer.types.includes('Files')) return;
      ev.preventDefault(); main.classList.remove('drop-files');
      if (!canAttach()) return;
      try { add(topicId, ev.dataTransfer.files); }
      catch (error) { notice(error); }
    });
  }
  function moveFile(topic,files,from,to,inPreview=false) {
    if (topic!==topicId || files!==drafts.get(topic) || $('plus').disabled || to===from ||
        to<0 || to>=files.length || from<0 || from>=files.length) return;
    const next=files.slice();
    next.splice(from,1);
    next.splice(to,0,files[from]);
    storeFiles(topic,next);
    render(topic,cfg,inPreview);
    const control=$('pendingFiles').querySelectorAll('.attachment-chip')[to].firstElementChild;
    if (inPreview) refocusChip=control;
    else control.focus();
    return next;
  }
  function bindFileOrder(chip,topic,files,index) {
    chip.draggable=true;
    chip.title+=' · 拖动或按 Alt + ← / → 调整顺序';
    chip.onkeydown=event=>{
      if (!event.altKey || event.ctrlKey || event.metaKey || !['ArrowLeft','ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      moveFile(topic,files,index,index+(event.key==='ArrowLeft'?-1:1));
    };
    chip.ondragstart=event=>{
      if ($('plus').disabled) {event.preventDefault();return;}
      draggedFile={files,index};
      event.dataTransfer.effectAllowed='move';
      event.dataTransfer.setData('application/x-personalbot-attachment',String(index));
    };
    const leave=()=>chip.classList.remove('drop-before','drop-after');
    chip.ondragleave=leave;
    chip.ondragend=()=>{draggedFile=null;leave();};
    chip.ondragover=event=>{
      if (draggedFile?.files!==files || index===draggedFile.index) return;
      event.preventDefault();
      event.dataTransfer.dropEffect='move';
      chip.classList.add(index<draggedFile.index?'drop-before':'drop-after');
    };
    chip.ondrop=event=>{
      if (draggedFile?.files!==files || !event.dataTransfer.types.includes('application/x-personalbot-attachment')) return;
      event.preventDefault();
      const from=draggedFile.index;
      draggedFile=null;
      leave();
      moveFile(topic,files,from,index);
    };
  }
  function draftFiles(topic) {
    if (!drafts.has(topic)) {
      try {
        const copies=JSON.parse(sessionStorage.getItem('personalbot-draft-copies:'+topic));
        if (Array.isArray(copies) && copies.length && copies.length<=8 && copies.every(f=>
          (Number.isSafeInteger(f?.copy_id) || f?.missing===true) && typeof f.name==='string' && Number.isSafeInteger(f.size))) drafts.set(topic,copies);
      } catch {}
    }
    return drafts.get(topic);
  }
  function render(topic,settings,keepPreview=false) {
    const files = topicId===topic?drafts.get(topic):draftFiles(topic), supportsImages=vision(settings);
    const unchanged = input && topicId===topic && lastFiles===files && lastVision===supportsImages;
    topicId = topic; cfg = settings || {};
    if (unchanged) return;
    lastFiles=files; lastVision=supportsImages;
    if (!input) attachControls();
    draggedFile=null;
    if (!keepPreview) {
      const preview=$('attachmentPreview');
      if (preview.open) preview.close();
      resetPreview();
      refocusChip=null;
    }
    for (const url of previewUrls.splice(0)) URL.revokeObjectURL(url);
    const box = $('pendingFiles');
    box.replaceChildren();
    box.scrollTop=0;
    for (const [index, file] of (files || []).entries()) {
      const chip = element('span', '', 'attachment-chip');
      chip.title=file.name;
      if (files.length>1) bindFileOrder(chip,topic,files,index);
      const remove = document.createElement('button');
      remove.type = 'button'; remove.textContent = '×'; remove.title = '移除 ' + file.name;
      remove.setAttribute('aria-label',remove.title);
      remove.onclick = () => {
        if ($('plus').disabled || topic!==topicId || files!==drafts.get(topic)) return;
        storeFiles(topic,files.filter((_,i)=>i!==index));
        render(topic,cfg); composerState();
        (box.querySelectorAll('.attachment-chip button:last-child')[index] ||
          box.querySelector('.attachment-chip:last-of-type button:last-child') || $('question')).focus();
      };
      if (file.missing) {
        const restore=button('重新选择 '+file.name,async()=>choose(file),'missing-file');
        chip.append(restore);
      } else if (!file.copy_id && imageExt.has(suffix(file))) {
        const url=URL.createObjectURL(file);
        previewUrls.push(url);
        const thumb=element('img','');
        thumb.alt='';thumb.draggable=false;thumb.src=url;
        const open=button('',()=>previewFile(topic,files,file,true),'image-chip');
        open.setAttribute('aria-label','预览 '+file.name);
        open.append(thumb,element('span',file.name));
        chip.append(open);
      } else {
        const open=button(file.name,()=>previewFile(topic,files,file,true),'attachment-open');
        open.setAttribute('aria-label','预览 '+file.name);chip.append(open);
      }
      chip.append(remove);
      box.append(chip);
    }
    if (files?.some(f=>f.missing)) {
      box.prepend(element('p','刷新后需要重新选择本地附件。也可以移除无需发送的文件。','attachment-warning'));
    } else if (files?.some(f => imageExt.has(suffix(f))) && !supportsImages) {
      box.prepend(element('p', visionMessage, 'attachment-warning'));
    }
  }
  function encodeFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(Error('读取附件失败：' + file.name));
      reader.onload = () => resolve({name:file.name, data:reader.result.split(',')[1]});
      reader.readAsDataURL(file);
    });
  }
  async function prepare(topic, settings) {
    const files = drafts.get(topic) || [];
    if (files.some(f=>f.missing)) throw Error('请先重新选择或移除待发送的本地附件。');
    if (files.some(f => imageExt.has(suffix(f))) && !vision(settings)) throw Error(visionMessage);
    return Promise.all(files.map(file => file.copy_id ? {copy_id:file.copy_id} : encodeFile(file)));
  }
  function decodedFile(data) {
    const raw=atob(data),bytes=new Uint8Array(raw.length);
    for (let i=0;i<raw.length;i++) bytes[i]=raw.charCodeAt(i);
    return bytes;
  }
  function fileUrl(file,type) {
    return URL.createObjectURL(new Blob([decodedFile(file.data)],{type}));
  }
  async function download(topic, id) {
    const file = await api('download_attachment', {topic,id});
    const url=fileUrl(file,'application/octet-stream');
    const a = document.createElement('a');
    a.href = url; a.download = file.name; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  function fileSize(size) {
    if (size>=1048576) return (size/1048576).toFixed(1)+' MiB';
    if (size>=1024) return (size/1024).toFixed(1)+' KiB';
    return size+' 字节';
  }
  function reuse(topic,files) {
    const originals=files.filter(f=>!f.draft).map(f=>({copy_id:f.id,name:f.name,size:f.size,kind:f.kind}));
    if (originals.length) add(topic,originals);
  }
  function openFileIndex() {
    const dialog=$('topicFiles'),list=$('topicFileList'),status=$('topicFileStatus');
    const query=$('topicFileQuery'),source=$('topicFileSource'),more=$('moreTopicFiles');
    const attach=$('attachSelection'),clear=$('clearFileSelection');
    const topic=state.topics.find(t=>t.id===active);
    if (!topic || topic.id!==topicId || dialog.open) return;
    const scope={topic:topic.id,epoch:topic.epoch};
    const selected=new Map();
    const inDraft=new Set(drafts.get(topic.id)?.map(item=>item.copy_id));
    const valid=()=>dialog.open && dialog.onclose===cleanup && active===topic.id && topicId===active &&
      state.topics.find(t=>t.id===active)?.epoch===scope.epoch;
    let files=[],request=0,timer;
    function cleanup() {
      if (dialog.open) return;
      clearTimeout(timer);
      list.replaceChildren();
      query.oninput=query.onkeydown=source.onchange=list.onkeydown=null;
      attach.onclick=clear.onclick=more.onclick=dialog.onclose=null;
    }
    function updateSelection() {
      attach.hidden=clear.hidden=!selected.size;
      attach.textContent='添加到草稿 ('+selected.size+')';
      attach.title=[...selected.values()].map(file=>file.name).join('\n');
      for (const check of list.querySelectorAll('input')) check.checked=selected.has(Number(check.value));
    }
    function row(file) {
      const item=element('div','','topic-file');
      const open=button('',()=>previewFile(topic.id,files,file),'topic-file-name');
      open.title='预览 '+file.name;
      open.append(element('strong',file.name),element('small',['上传文件','修改稿','生成文件'][file.draft]+' · '+fileSize(file.size)));
      const jump=button('#'+file.turn,async()=>{
        if (!valid()) return;
        dialog.close();
        await focusQuestion(scope,file.turn,file.id);
      });
      jump.title='定位到消息 #'+file.turn;
      jump.setAttribute('aria-label',jump.title);
      const save=button('下载',()=>download(topic.id,file.id));
      save.setAttribute('aria-label','下载 '+file.name);
      if (!topic.archived && !file.draft) {
        const check=element('input','');
        check.type='checkbox';check.value=file.id;
        check.disabled=inDraft.has(file.id);
        check.title=(check.disabled?'已在草稿中：':'选择 ')+file.name;
        check.setAttribute('aria-label',check.title);
        check.onchange=()=>{
          if (check.checked && selected.size===8) {
            check.checked=false;
            status.textContent='每条消息最多 8 个附件。';
            return;
          }
          if (check.checked) selected.set(file.id,file);
          else selected.delete(file.id);
          status.textContent='';
          updateSelection();
        };
        item.append(check);
      }
      item.append(open,jump,save);
      return item;
    }
    async function load(append=false) {
      const token=++request;
      const last=files.at(-1);
      const cursor=append?[last.turn,last.id]:undefined;
      more.disabled=true;
      if (!append) {list.replaceChildren();files=[];more.hidden=true;}
      status.textContent='加载中…';
      try {
        const page=await api('topic_files',{...scope,query:query.value,source:source.value,cursor});
        if (!valid() || request!==token) return;
        files.push(...page.files);
        const rows=page.files.map(row);
        list.append(...rows);
        more.hidden=!page.more;
        status.textContent=files.length?'':'没有匹配的文件。';
        updateSelection();
        if (append) rows[0]?.querySelector('.topic-file-name').focus();
      } catch(error) {
        if (valid() && request===token) status.textContent=error.message;
      } finally {if (valid() && request===token) more.disabled=false;}
    }
    query.value=status.textContent='';
    source.value='all';
    dialog.onclose=cleanup;
    query.oninput=()=>{
      ++request;
      clearTimeout(timer);
      list.replaceChildren();more.hidden=true;
      timer=setTimeout(()=>{if (valid()) load();},140);
    };
    query.onkeydown=event=>{
      if (event.isComposing) return;
      if (event.key==='ArrowDown' || event.key==='Enter') {
        event.preventDefault();
        list.querySelector('.topic-file-name')?.focus();
      }
    };
    list.onkeydown=event=>{
      if (!event.target.matches('.topic-file-name')) return;
      const item=event.target.parentElement;
      if (!['ArrowDown','ArrowUp'].includes(event.key)) return;
      event.preventDefault();
      const next=event.key==='ArrowDown'?item.nextElementSibling:item.previousElementSibling;
      if (next) next.querySelector('.topic-file-name').focus();
      else if (event.key==='ArrowUp') query.focus();
      else if (!more.hidden) more.focus();
    };
    source.onchange=()=>{clearTimeout(timer);load();};
    more.onclick=()=>load(true);
    clear.onclick=()=>{
      selected.clear();updateSelection();query.focus();
      if (files.length) status.textContent='';
    };
    attach.onclick=()=>{
      if (!valid() || !selected.size) return;
      if ($('plus').disabled || $('composer').hidden) {
        status.textContent='当前无法添加附件。';
        return;
      }
      try {
        reuse(topic.id,[...selected.values()]);
        dialog.close();$('question').focus();
      } catch(error) {status.textContent=error.message;}
    };
    updateSelection();
    dialog.showModal();
    load();
  }
  function supportsWorkspacePreview(path) {
    return /\.(?:pdf|docx|png|jpe?g|gif|webp)$/i.test(path);
  }
  async function previewWorkspace(scope,path,paths,valid,onOpen) {
    if (!valid() || $('attachmentPreview').open) return;
    const files=paths.filter(supportsWorkspacePreview).map(name=>({name}));
    return previewFile(scope.topic,files,files.find(item=>item.name===path),false,{scope,valid,onOpen});
  }
  function workspaceActions(path,file,current) {
    const input=$('question');
    function finish() {
      $('attachmentPreview').close();
      $('workspaceFiles').close();
      $('markdownReader').close();
      if (!sourceDrawer.hidden) dismissSource();
    }
    $('workspaceMediaActions').hidden=false;
    $('citeMedia').onclick=()=>{
      if (current()) appendWorkspaceReference('「'+path+'」',finish);
    };
    $('attachMedia').onclick=()=>{
      if (!current()) return;
      try {
        if ($('plus').disabled || input.readOnly || $('composer').hidden) throw Error('请先回到可编辑的对话。');
        if (input.value.trimStart().startsWith('!')) throw Error('请先处理输入框中的直接命令。');
        if (Array.from(file.name).length>180) throw Error('文件名超过 180 个字符，无法添加为附件。');
        add(topicId,[file]);
        finish();
        input.focus();
      } catch (error) {
        $('attachmentStatus').hidden=false;$('attachmentStatus').textContent=error.message;
      }
    };
  }
  async function previewFile(topic,files,item,pending=false,project=null) {
    if (topic!==topicId || pending && files!==drafts.get(topic)) return;
    const dialog=$('attachmentPreview'),status=$('attachmentStatus'),body=$('attachmentText');
    if (!item || item.missing || !files.includes(item) || project && !project.valid()) return;
    const focus=dialog.open && document.activeElement;
    resetPreview();
    const version=previewVersion;
    const current=()=>version===previewVersion && dialog.open && topic===topicId && (!project || project.valid());
    const id=item.id || item.copy_id;
    const meta=$('attachmentMeta'),previous=$('previousAttachment'),next=$('nextAttachment');
    const label=project?'项目文件':'附件';
    $('attachmentNav').setAttribute('aria-label','切换'+label);
    previous.title='上一个'+label+' (←)';next.title='下一个'+label+' (→)';
    previous.setAttribute('aria-label','上一个'+label);next.setAttribute('aria-label','下一个'+label);
    const earlier=$('attachmentEarlier'),later=$('attachmentLater');
    function position() {
      const index=files.indexOf(item);
      const before=files.slice(0,index).findLast(f=>!f.missing);
      const after=files.slice(index+1).find(f=>!f.missing);
      $('attachmentNav').hidden=files.length<2;
      $('attachmentIndex').textContent=(index+1)+' / '+files.length;
      previous.disabled=!before;next.disabled=!after;
      previous.onclick=()=>previewFile(topic,files,before,pending,project);
      next.onclick=()=>previewFile(topic,files,after,pending,project);
      $('attachmentOrder').hidden=!pending || files.length<2;
      earlier.disabled=index===0;later.disabled=index===files.length-1;
    }
    function reorder(delta) {
      const from=files.indexOf(item);
      const updated=moveFile(topic,files,from,from+delta,true);
      if (!updated) return;
      files=updated;
      position();
      (delta<0 && !earlier.disabled || later.disabled?earlier:later).focus();
    }
    earlier.onclick=()=>reorder(-1);
    later.onclick=()=>reorder(1);
    position();
    $('attachmentTitle').textContent=item.name;
    status.hidden=false;status.textContent='正在读取'+label+'…';
    if (!dialog.open) dialog.showModal();
    else if (focus && (focus.disabled || !focus.getClientRects().length)) (next.disabled?previous:next).focus();
    dialog.scrollTop=0;
    try {
      let file=item,local;
      if (project) {
        const data=await api('workspace_media',{...project.scope,path:item.name});
        if (!current()) return;
        file=new File([decodedFile(data.data)],data.name,{type:data.mime,lastModified:data.modified});
        local=data.preview;
        project.onOpen?.(item.name);
      }
      meta.textContent=(project?'项目文件 · ':pending?'待发送 · ':'')+fileSize(file.size);
      if (id ? file.kind==='image' : imageExt.has(suffix(file))) {
        if (id) {
          const data=await api('download_attachment',{topic,id});
          if (!current()) return;
          if (!['image/png','image/jpeg','image/webp','image/gif'].includes(data.mime)) throw Error('此图片格式无法预览。');
          storedImageUrl=fileUrl(data,data.mime);
        } else storedImageUrl=URL.createObjectURL(file);
        const img=$('attachmentImage'),frame=$('imageViewport');
        img.onerror=()=>{if (current()) status.textContent='无法显示此图片，请检查文件内容。';};
        img.onload=()=>{
          if (!current()) return;
          meta.textContent+=' · '+img.naturalWidth+' × '+img.naturalHeight;
          frame.classList.add('fit');
          frame.hidden=img.hidden=$('imageControls').hidden=false;
          status.hidden=true;
          if (project) workspaceActions(item.name,file,current);
        };
        img.alt=file.name;
        img.src=storedImageUrl;
        return;
      }
      if (!id && !local) {
        const encoded=await encodeFile(file);
        if (!current()) return;
        local=await api('preview_upload',encoded);
        if (!current()) return;
      }
      async function show(offset,focus) {
        const data=local || await api('preview_attachment',{topic,id,offset});
        if (!current()) return;
        const end=Math.min(data.total,offset+8000);
        status.textContent=data.note || (data.kind==='document'?'提取的正文 · ':'')+(data.total?
          '第 '+(offset+1)+'–'+end+' 字符，共 '+data.total+' 字符':'空文本文件。');
        body.textContent=local ? local.pages[offset/8000] || '' : data.text;
        body.hidden=!data.total || !!data.note;body.scrollTop=body.scrollLeft=0;
        const pages=$('attachmentPages');
        pages.hidden=data.total<=8000 || !!data.note;
        const previous=button('上一段',()=>navigate(offset-8000)),next=button('下一段',()=>navigate(end));
        previous.disabled=offset===0;next.disabled=end>=data.total;pages.replaceChildren(previous,next);
        if (focus) body.focus({preventScroll:true});
        async function navigate(target) {
          previous.disabled=next.disabled=true;
          try {await show(target,true);}
          catch(error) {
            if (current()) {previous.disabled=offset===0;next.disabled=end>=data.total;status.textContent=error.message;}
          }
        }
      }
      await show(0,false);
      if (project && current()) workspaceActions(item.name,file,current);
    } catch(error) {if (current()) status.textContent=error.message;}
  }
  function links(chat, turn, topic) {
    if (!turn.attachments?.length) return;
    const list = element('div', '', 'attachment-links');
    for (const file of turn.attachments) {
      const label=file.draft===2?'下载文件':file.draft?'下载修改稿':'下载副本';
      const link=button(label,()=>download(topic,file.id),'attachment-download');
      link.setAttribute('aria-label',label+' '+file.name);
      const item=element('div','','attachment-item');
      const open=button(file.name,()=>previewFile(topic,turn.attachments,file),'attachment-open');
      open.id='attachment-'+file.id;
      open.title='预览 '+file.name;open.setAttribute('aria-label',open.title);
      item.append(open,link);
      if (file.note) item.append(element('small',file.note));
      list.append(item);
    }
    chat.append(list);
  }
  return {
    render, prepare, links, vision, supportsWorkspacePreview, previewWorkspace, reuse,
    draftNames(topic) {return (draftFiles(topic) || []).map(file=>file.name);},
    hasFiles(topic) { return !!drafts.get(topic)?.length; },
    hasMissing(topic) {return !!drafts.get(topic)?.some(f=>f.missing);},
    choose,
    clear(topic) { storeFiles(topic,[]); if (topic === topicId) render(topic,cfg); },
  };
})();
