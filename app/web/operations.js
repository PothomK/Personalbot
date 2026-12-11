'use strict';
window.operations = (() => {
  const cards = new Map();
  const seenDiffs = new Set();
  const diffViews = new WeakMap();
  const labels = {running:'执行中', done:'已完成', error:'已停止', approval:'等待审批',input:'等待回答'};
  const names = {edit_files:'编辑文件', run_terminal:'临时终端', read_file:'读文件',
    project_guidance:'项目约定',create_project_guide:'新建项目约定',implementation_plan:'计划来源',task_continuation:'接续任务',reply_continuation:'续写来源',request_user_input:'规划提问',
    list_directory:'列出目录', find_files:'查找文件', search_text:'搜索文本', read_attachment:'阅读附件',
    list_attachments:'查看附件清单', save_attachment_draft:'生成附件修改稿', create_chat_file:'创建对话文件'};

  const hunkHeader=/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;
  function splitRows(lines) {
    const rows=[];
    let before,after,removed=[],added=[];
    function flush() {
      for (let i=0;i<Math.max(removed.length,added.length);i++) rows.push([removed[i],added[i]]);
      removed=[]; added=[];
    }
    for (let i=2;i<lines.length;i++) {
      const line=lines[i], sign=line[0], content=line.slice(1);
      if (before!==undefined && sign==='-') {if (added.length) flush(); removed.push([before++,content,'diff-remove']); continue;}
      if (before!==undefined && sign==='+') {added.push([after++,content,'diff-add']); continue;}
      flush();
      if (sign===' ' && before!==undefined) {rows.push([[before++,content,''],[after++,content,'']]); continue;}
      const hunk=hunkHeader.exec(line);
      if (hunk) {before=Number(hunk[1]); after=Number(hunk[2]);}
      if (line || i+1<lines.length) rows.push(line);
    }
    flush();
    return rows;
  }
  function splitCapable(change) {
    return typeof change.diff==='string' && change.diff.length<=512000 && /^--- [^\n]*\n\+\+\+ [^\n]*\n@@ /.test(change.diff);
  }
  function canExport(change) {
    const path=change.path, diff=change.diff || '';
    if (path.split('/').some(p=>!p || p==='.' || p==='..' || p.toLowerCase()==='.git') || /[\\:"\x00-\x1f]/.test(path)) return false;
    return /^--- [^\n]*\n\+\+\+ [^\n]*\n@@ /.test(diff) ||
      (diff==='空文件' && (change.action==='新增' || change.action==='删除'));
  }
  function patchRows(change) {
    const rows=[];
    let oldLine=0;
    for (const line of change.diff.split('\n').slice(2)) {
      const hunk=/^@@ -(\d+)(?:,(\d+))? \+/.exec(line);
      if (hunk) {
        const start=Number(hunk[1])-(hunk[2]==='0'?0:1);
        if (start>oldLine) rows.push(start-oldLine);
        oldLine=start;
      } else if (line==='\\ 文件结尾无换行' || line==='\\ No newline at end of file') {
        rows[rows.length-1]+='\n\\ No newline at end of file';
      } else if (line) {
        rows.push(line);
        if (line[0]!=='+') oldLine++;
      }
    }
    return rows;
  }
  function combineRows(first,second) {
    const merged=[];
    let i=0,j=0;
    while (i<first.length && j<second.length) {
      const left=first[i],right=second[j];
      if (left[0]==='-') {merged.push(left);i++;continue;}
      if (right[0]==='+') {merged.push(right);j++;continue;}
      const leftGap=typeof left==='number',rightGap=typeof right==='number';
      const count=leftGap && rightGap?Math.min(left,right):1;
      if (leftGap && rightGap) merged.push(count);
      else if (leftGap) merged.push(right);
      else if (rightGap) merged.push(left);
      else {
        if (left.slice(1)!==right.slice(1)) throw Error('同一路径的变更内容不连续，请分别下载补丁。');
        if (left[0]!=='+' || right[0]!=='-') merged.push(left[0]==='+'?left:right);
      }
      if (leftGap && left>count) first[i]-=count; else i++;
      if (rightGap && right>count) second[j]-=count; else j++;
    }
    return merged.concat(first.slice(i),second.slice(j));
  }
  function mergeFileChanges(changes) {
    if (changes.length===1) return changes[0];
    const {path}=changes[0],created=changes[0].action==='新增',deleted=changes.at(-1).action==='删除';
    for (let i=1;i<changes.length;i++) {
      const previous=changes[i-1],current=changes[i];
      if (current.origin_turn && (!Object.hasOwn(previous,'after_hash') || !Object.hasOwn(current,'before_hash'))) {
        throw Error(path+' 的历史记录缺少版本指纹，请逐项查看或下载。');
      }
      if (Object.hasOwn(previous,'after_hash') && Object.hasOwn(current,'before_hash') && previous.after_hash!==current.before_hash) {
        throw Error(path+' 在两次写回之间发生过其他改动，请逐项下载补丁。');
      }
    }
    if ((created && deleted) || (changes[0].before_hash && changes[0].before_hash===changes.at(-1).after_hash)) return null;
    let rows=patchRows(changes[0]);
    for (const change of changes.slice(1)) rows=combineRows(rows,patchRows(change));
    let before=0,after=0,body='';
    for (let i=0;i<rows.length;) {
      if (typeof rows[i]==='number') {before+=rows[i];after+=rows[i];i++;continue;}
      const start=i,oldStart=before,newStart=after;
      let changed=false;
      while (i<rows.length && typeof rows[i]==='string') {
        const sign=rows[i++][0];
        if (sign!=='+') before++;
        if (sign!=='-') after++;
        if (sign!==' ') changed=true;
      }
      if (!changed) continue;
      body+='@@ -'+patchSpan(oldStart,before)+' +'+patchSpan(newStart,after)+' @@\n'+rows.slice(start,i).join('\n')+'\n';
    }
    if (!body && !created && !deleted) return null;
    const diff=body?'--- '+path+'\n+++ '+path+'\n'+body:'空文件';
    return {path,action:created?'新增':deleted?'删除':'修改',diff};
  }
  function patchSpan(begin,end) {return (end>begin?begin+1:begin)+','+(end-begin);}
  function patchSegment({path,diff,action}) {
    const created=action==='新增',deleted=action==='删除';
    const a='"a/'+path+'"',b='"b/'+path+'"';
    let patch='diff --git '+a+' '+b+'\n';
    if (created || deleted) patch+=(created?'new file mode':'deleted file mode')+' 100644\n';
    const textStart=diff.indexOf('\n@@ ');
    if (textStart>=0) {
      patch+='--- '+(created?'/dev/null':a)+'\n+++ '+(deleted?'/dev/null':b)+'\n';
      patch+=diff.slice(textStart+1).split('\n').map(line=>{
        if (line==='\\ 文件结尾无换行') return '\\ No newline at end of file';
        return line;
      }).join('\n');
    }
    return patch.endsWith('\n') ? patch : patch+'\n';
  }
  function savePatch(changes,name) {
    if (!changes.length) return notice('没有需要导出的净改动。');
    const url=URL.createObjectURL(new Blob(changes.map(patchSegment),{type:'application/octet-stream'}));
    const download=element('a','');
    download.href=url;download.download=name+'.patch';
    download.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function patchDownload(change) {
    if (!canExport(change)) return null;
    const link=button('下载补丁',async()=>savePatch([change],change.path.split('/').at(-1)),'diff-export');
    link.title='导出当前显示的 '+change.path+' 差异';
    return link;
  }
  function changeView(change, checkbox, pickLine, split=false, fold=false) {
    const item = element('div', '', 'file-difference');
    const label = element(checkbox ? 'label' : 'p', '');
    if (checkbox) label.append(checkbox);
    const origin=change.origin_turn ? '第 '+change.origin_turn+' 轮 · ' : '';
    label.append(document.createTextNode(pickLine ? origin+change.action : change.action + ' · ' + change.path));
    if (pickLine) {
      const download=patchDownload(change);
      if (download) label.append(download);
    }
    item.append(label);
    if (fold && change.diff?.startsWith('--- ')) {
      const details=element('details',''),summary=element('summary','查看差异');
      summary.setAttribute('aria-label','查看 '+change.path+' 的差异');
      details.append(summary);item.append(details);
      details.ontoggle=()=>{
        if (details.open && details.childElementCount===1) drawDiff(details,change,pickLine,split);
      };
    } else drawDiff(item,change,pickLine,split);
    return item;
  }
  function diffNumber(line,index,position) {
    const sign=line[0];
    if (sign==='@') {
      const hunk=hunkHeader.exec(line);
      if (hunk) {position.before=Number(hunk[1]);position.after=Number(hunk[2]);}
    }
    if (index<2 || position.before===undefined) return;
    if (sign==='-') return position.before++;
    if (sign===' ') position.before++;
    if (sign==='+' || sign===' ') return position.after++;
  }
  function collectDiffHits(change,part,pattern,hits,limit) {
    const lines=(change.diff || '').split('\n');
    if (!lines[0].startsWith('--- ') || !lines[1]?.startsWith('+++ ')) return false;
    const position={};
    for (let i=2;i<lines.length;i++) {
      const number=diffNumber(lines[i],i,position);
      if (number===undefined) continue;
      const side=lines[i][0]==='-'?'before':'after';
      pattern.lastIndex=1;
      let match;
      while ((match=pattern.exec(lines[i]))) {
        if (hits.length===limit) return true;
        hits.push({path:change.path,part,i,side,number,start:match.index,length:match[0].length});
      }
    }
    return false;
  }
  function drawDiff(item,change,pickLine,split) {
    const preview = element('pre', '');
    const lines = (change.diff || '').split('\n');
    item.append(preview);
    if (!lines[0].startsWith('--- ') || !lines[1]?.startsWith('+++ ')) {
      preview.textContent=change.diff || '';
      return;
    }
    const pairs=split && splitCapable(change) ? splitRows(lines) : null;
    if (pairs) {
      preview.classList.add('split-preview');
      const titles=element('div','','split-head');
      titles.append(element('span','变更前'),element('span','变更后'));
      item.insertBefore(titles,preview);
    }
    const pageSize=200, starts=[{}];
    const pageCount=Math.ceil((pairs || lines).length/pageSize);
    let page=0, previous, next, counter;
    function locate(number,side) {
      const before=side==='before';
      if (pairs) {
        return pairs.findIndex(pair=>Array.isArray(pair) && pair[before?0:1]?.[0]===number);
      }
      const position={};
      for (let i=2;i<lines.length;i++) {
        if (i%pageSize===0) starts[i/pageSize]={...position};
        if (diffNumber(lines[i],i,position)===number && (lines[i][0]==='-')===before) return i;
      }
      return -1;
    }
    function openRow(index,side,number) {
      const targetPage=Math.floor(index/pageSize);
      if (targetPage!==page) {
        if (preview.querySelector('.diff-gutter[aria-pressed=true]')) pickLine(null,'');
        page=targetPage;
        draw();
      }
      return preview.querySelector('[data-side="'+side+'"][data-number="'+number+'"]');
    }
    function jumpTo(number,side,restore) {
      const index=locate(number,side);
      if (index===-1) {
        if (restore) return false;
        throw Error('这份差异中没有对应行，请检查行号和变更方向。');
      }
      const gutter=openRow(index,side,number);
      if ((!restore || restore.selected) && !gutter.hasAttribute('aria-pressed')) gutter.click();
      if (!restore || restore.focused) gutter.focus({preventScroll:true});
      if (restore) {
        const patch=$('reviewPatch');
        patch.scrollTop+=gutter.getBoundingClientRect().top-patch.getBoundingClientRect().top-restore.offset;
      } else gutter.scrollIntoView({block:'center'});
      return true;
    }
    function showMatch({i,side,number,start,length}) {
      const index=pairs || !starts[Math.floor(i/pageSize)] ? locate(number,side) : i;
      if (index<0) return;
      const cell=openRow(index,side,number)?.parentElement;
      if (!cell || cell.lastChild.nodeType!==Node.TEXT_NODE) return;
      const node=cell.lastChild.splitText(start-(pairs?1:0));
      node.splitText(length);
      const mark=element('mark',node.data);
      node.replaceWith(mark);
      return mark;
    }
    function draw() {
      const position={...starts[page]};
      let firstGutter=true;
      const start=page*pageSize;
      function gutterFor(number,removed,text) {
        const reference=(removed?'变更前':'变更后')+'第 '+number+' 行';
        const gutter=element('button',String(number),'diff-gutter');
        gutter.type='button';
        gutter.dataset.side=removed?'before':'after';
        gutter.dataset.number=number;
        gutter.tabIndex=firstGutter ? 0 : -1;
        firstGutter=false;
        gutter.setAttribute('aria-label','引用'+reference);
        gutter.title=reference;
        gutter.onclick=()=>pickLine(gutter,reference,removed?null:{number,text});
        return gutter;
      }
      if (pairs) preview.replaceChildren(...pairs.slice(start,start+pageSize).map(pair=>{
        if (typeof pair==='string') return element('span',pair,'diff-meta split-meta');
        const row=element('span','','split-line');
        for (const [i,cell] of pair.entries()) {
          const part=element('span',cell?.[1] || '',cell?.[2] || '');
          if (cell) part.prepend(gutterFor(cell[0],i===0,cell[1]));
          row.append(part);
        }
        return row;
      }));
      else preview.replaceChildren(...lines.slice(start,start+pageSize).map((line,i) => {
        const index=start+i;
        const type = index < 2 || line.startsWith('@@') ? 'diff-meta' :
          line.startsWith('+') ? 'diff-add' : line.startsWith('-') ? 'diff-remove' : '';
        const content=element('span',line+(index+1<lines.length?'\n':''),type);
        if (!pickLine) return content;
        const number=diffNumber(line,index,position);
        if (number!==undefined) content.prepend(gutterFor(number,line.startsWith('-'),line.slice(1)));
        return content;
      }));
      starts[page+1]=position;
      preview.scrollTop=0;
      if (counter) {
        counter.textContent=(page+1)+' / '+pageCount+' 页';
        previous.disabled=page===0;
        next.disabled=page+1===pageCount;
      }
    }
    const controls=element('div','','diff-controls');
    if (pickLine) controls.append(item.firstElementChild);
    if (pageCount>1) {
      const pager=element('div','','diff-pages');
      counter=element('span','');
      counter.setAttribute('aria-live','polite');
      const flip=step=>{page+=step; if (pickLine) pickLine(null,''); draw();};
      previous=button('上一页',async()=>flip(-1));
      next=button('下一页',async()=>flip(1));
      pager.append(previous,counter,next);
      controls.append(pager);
    }
    if (pickLine) {
      diffViews.set(item,{jumpTo,showMatch});
      const sides={after:'变更后',before:pairs?'变更前':'删除行'};
      if (change.action==='删除') delete sides.after;
      if (change.action==='新增') delete sides.before;
      controls.append(lineJump(jumpTo,sides));
    }
    if (controls.childElementCount) item.insertBefore(controls,item.querySelector('.split-head') || preview);
    if (pickLine) {
      function crossPage(direction,column) {
        const start=direction>0 ? (page+1)*pageSize : page*pageSize-1;
        const count=(pairs || lines).length;
        for (let i=start;i>=0 && i<count;i+=direction) {
          if (pairs) {
            if (!Array.isArray(pairs[i]) || !pairs[i][column]) continue;
          } else if (i<2 || !['+','-',' '].includes(lines[i][0])) continue;
          page=Math.floor(i/pageSize);
          pickLine(null,'');
          draw();
          const side=column===0 ? 'before' : 'after';
          const targets=preview.querySelectorAll(pairs ? '[data-side="'+side+'"]' : '.diff-gutter');
          targets[direction>0?0:targets.length-1]?.focus();
          return;
        }
      }
      preview.addEventListener('focusin',ev=>{
        if (!ev.target.matches('.diff-gutter')) return;
        const old=preview.querySelector('.diff-gutter[tabindex="0"]');
        if (old) old.tabIndex=-1;
        ev.target.tabIndex=0;
      });
      preview.addEventListener('keydown',ev=>{
        if (pairs && ev.target.matches('.diff-gutter') && ev.key.startsWith('Arrow')) {
          const cell=ev.target.parentElement, row=cell.parentElement;
          const column=Number(cell===row.lastElementChild);
          let target;
          if (ev.key==='ArrowLeft' || ev.key==='ArrowRight') {
            target=row.children[Number(ev.key==='ArrowRight')].querySelector('button');
          } else {
            const adjacent=ev.key==='ArrowDown'?'nextElementSibling':'previousElementSibling';
            for (let next=row[adjacent]; next && !target; next=next[adjacent])
              target=next.children[column]?.querySelector('button');
            if (!target) crossPage(ev.key==='ArrowDown'?1:-1,column);
          }
          ev.preventDefault(); target?.focus(); return;
        }
        if (!ev.target.matches('.diff-gutter') || !['Home','End','ArrowUp','ArrowDown'].includes(ev.key)) return;
        ev.preventDefault();
        const rows=Array.from(preview.querySelectorAll('.diff-gutter'));
        const i=ev.key==='Home' ? 0 : ev.key==='End' ? rows.length-1 :
          rows.indexOf(ev.target)+(ev.key==='ArrowUp' ? -1 : 1);
        if (i<0 || i>=rows.length) crossPage(i<0?-1:1);
        else rows[i].focus();
      });
    }
    draw();
  }

  function approvalCard(card, topic) {
    if (cards.has(card.id)) return cards.get(card.id);
    const box = element('section', '', 'approval-card');
    const title = {chat_files:'允许将文件保存到此话题？', edit:'允许修改工作区文件？', writeback:'选择要写回工作区的文件', network:'允许本次终端命令联网？', risk:'允许本次敏感操作？', public_query:'允许发送以下内容到网页服务？', mcp:'允许本次 MCP 工具调用？'};
    const single=card.kind==='edit' && card.changes.length===1 ? card.changes[0] : null;
    box.append(element('h3', single ? '允许'+single.action+' '+single.path+'？' : title[card.kind]), element('p', card.root, 'approval-path'));
    if (card.purpose) box.append(element('p', card.purpose));
    if (card.command) box.append(element('pre', card.command));
    if (card.kind === 'network') box.append(element('p', '仅限这次命令及其子进程。下一次命令默认断网。'));
    const selections = [],key='personalbot-writeback:'+topic;
    let omitted=new Set();
    if (card.kind==='writeback') {
      try {
        const previous=JSON.parse(sessionStorage.getItem(key));
        if (previous?.id===card.id && Array.isArray(previous.omitted)) omitted=new Set(previous.omitted);
      } catch {}
    }
    const overview=element('div','','writeback-selection');
    const count=element('output','');
    const approve=button(card.kind==='writeback'?'批准所选写回':'仅批准本次',()=>decide(true));
    function syncSelection(save) {
      const off=[];
      selections.forEach(([input],i)=>{if (!input.checked) off.push(i);});
      count.textContent='已选 '+(selections.length-off.length)+' / '+selections.length+' 个文件';
      approve.textContent=off.length===selections.length?'跳过全部写回':'批准所选写回';
      if (save) {
        try {sessionStorage.setItem(key,JSON.stringify({id:card.id,omitted:off}));}
        catch {notice('浏览器未能保存本次勾选，刷新后请重新核对。');}
      }
    }
    if (card.kind==='writeback') {
      overview.append(count);
      if (card.changes.length>1) {
        for (const [label,checked] of [['全选',true],['清空选择',false]]) {
          overview.append(button(label,async()=>{
            for (const [input] of selections) input.checked=checked;
            syncSelection(true);
          }));
        }
      }
      box.append(overview);
    }
    for (const change of card.changes) {
      let checkbox;
      if (card.kind === 'writeback') {
        checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = !omitted.has(selections.length);
        checkbox.onchange=()=>syncSelection(true);
        selections.push([checkbox, change.path]);
      }
      box.append(changeView(change,checkbox,null,false,card.changes.length>=5));
    }
    if (card.kind==='writeback') syncSelection(false);
    async function decide(allow) {
      const paths = card.kind === 'writeback' ? selections.filter(([b])=>b.checked).map(([,p])=>p)
        : card.changes.map(c=>c.path);
      const controls = box.querySelectorAll('button:enabled,input:enabled');
      controls.forEach(control=>control.disabled=true);
      try {
        await api('approval', {topic, id:card.id, allow, paths});
        if (card.kind==='writeback') {
          try {if (JSON.parse(sessionStorage.getItem(key))?.id===card.id) sessionStorage.removeItem(key);} catch {}
        }
        box.replaceChildren(element('p',allow ? card.kind==='writeback' && !paths.length?'已跳过全部写回':'已提交本次批准' : '已拒绝'));
        await refresh(active);
      } catch (err) {
        controls.forEach(control=>control.disabled=false);
        throw err;
      }
    }
    const actions = element('div','','approval-actions');
    actions.append(approve,button('拒绝',()=>decide(false)));
    box.append(actions);
    cards.set(card.id, box);
    if (cards.size > 32) cards.delete(cards.keys().next().value);
    return box;
  }

  function planQuestion(ev,turn) {
    const box=element('section','','plan-question'),title=element('h3',ev.question);
    box.id='clarification-'+ev.prompt_id;box.tabIndex=-1;
    const key='personalbot-plan-answer:'+ev.prompt_id;
    box.append(title);
    if (ev.response || ev.status!=='input' || turn.status!=='running') {
      if (ev.response) {
        const response=element('p','');
        response.append(element('span','你的回答 · ','answer-prefix'),ev.response);
        box.append(response);
      }
      try {sessionStorage.removeItem(key);} catch {}
      return box;
    }
    const topic=turn.topic,epoch=state.topics.find(t=>t.id===topic)?.epoch;
    const options=element('div','','plan-choices'),label=element('label','你的回答'),input=element('textarea','');
    input.maxLength=500;input.rows=2;
    input.placeholder='选一项，或写下自己的回答';
    try {input.value=sessionStorage.getItem(key) || '';} catch {}
    const submit=button('提交回答',async()=>{
      if (topic!==active || !input.value.trim()) return;
      const controls=[...options.children,input,submit];
      controls.forEach(b=>b.disabled=true);
      try {
        await api('answer_plan_question',{topic,epoch,turn:turn.id,token:ev.prompt_id,text:input.value});
        try {sessionStorage.removeItem(key);} catch {}
        if (topic===active) await refresh(topic);
      } finally {controls.forEach(b=>b.disabled=false);update();}
    });
    function update() {
      submit.disabled=!input.value.trim();
      for (const choice of options.children) choice.setAttribute('aria-pressed',String(choice.textContent===input.value));
    }
    input.oninput=()=>{
      try {if (input.value) sessionStorage.setItem(key,input.value);else sessionStorage.removeItem(key);} catch {}
      update();
    };
    for (const text of ev.options) {
      const choice=button(text,async()=>{input.value=text;input.oninput();});
      options.append(choice);
    }
    label.append(input);box.append(options,label,submit);update();
    return box;
  }
  function activityLocations(ev,evidence) {
    if (!evidence.size || ev.status!=='done') return [];
    if (ev.tool==='read_file' && ev.read_count>0 && evidence.has(ev.path+'#L'+ev.read_start))
      return [{path:ev.path,line:ev.read_start}];
    if (ev.tool==='search_text' && Array.isArray(ev.locations))
      return ev.locations.filter(hit=>evidence.has(hit.path+'#L'+hit.line));
    return [];
  }
  function activitySources(ev,turn,hits) {
    function link(path,line,label) {
      const open=button(label,async()=>{
        if (active===turn.topic && open.isConnected) await preview(turn.id,path,line,open);
      },'activity-source');
      open.title='查看 '+path+' 第 '+line+' 行的当前内容';
      return open;
    }
    if (ev.tool==='read_file') {
      const last=ev.read_start+ev.read_count-1;
      const label='第 '+ev.read_start+(last>ev.read_start?'–'+last:'')+' 行';
      return link(ev.path,ev.read_start,label);
    }
    const list=element('details','','activity-hits');
    list.append(element('summary',(ev.truncated?'已返回 ':'')+hits.length+' 处匹配'));
    for (const hit of hits) list.append(link(hit.path,hit.line,hit.path+':'+hit.line));
    return list;
  }
  function foundFiles(ev,turn,root) {
    const list=element('details','','activity-hits');
    list.append(element('summary',(ev.truncated?'已返回 ':'')+ev.found_files.length+' 个文件'));
    list.addEventListener('toggle',()=>{
      if (!list.open || list.childElementCount>1) return;
      for (const path of ev.found_files) {
        if (!root || root!==turn.source_root) {
          list.append(element('div',path));
          continue;
        }
        const open=button(path,async()=>{
          if (open.isConnected && active===turn.topic && state.topics.find(t=>t.id===active)?.root===root)
            await preview(null,path,null,open);
        },'activity-source');
        open.title='查看当前文件 '+path;
        list.append(open);
      }
    });
    return list;
  }
  function render(ev,turn,chat,compact=false,history=false) {
    const row = element('div', '', 'tool operation');
    const summary=[labels[ev.status] || ev.status,names[ev.tool] || ev.tool,ev.path,ev.detail];
    if (ev.status==='done') {
      if (ev.tool==='list_directory' && Number.isInteger(ev.entry_count))
        summary.push('列出 '+ev.entry_count+' 项'+(ev.truncated?'，还有更多':''));
      if ((ev.tool==='search_text' && ev.locations?.length===0) || (ev.tool==='find_files' && ev.found_files?.length===0))
        summary.push(ev.truncated?'本页无匹配，尚未搜完':'未找到匹配');
      if (ev.tool==='read_file' && ev.read_count===0) summary.push('没有更多行');
    }
    row.append(element('span',summary.filter(Boolean).join(' · ')));
    if (ev.tool==='request_user_input' && ev.question) row.append(planQuestion(ev,turn));
    if (ev.tool==='project_guidance' && ev.path && ev.status==='done' &&
        turn.source_root && state.topics.some(t=>t.id===turn.topic && !t.archived && t.root===turn.source_root)) {
      const open=button('查看约定',async()=>{
        if (!open.isConnected || active!==turn.topic || state.topics.find(t=>t.id===active)?.root!==turn.source_root) return;
        await preview(null,ev.path,null,open);
      },'activity-source guide-link');
      row.append(' ',open);
    }
    if (['implementation_plan','task_continuation','reply_continuation'].includes(ev.tool) && Number.isSafeInteger(ev.source_turn)) {
      const resume=ev.tool==='task_continuation';
      const label=ev.tool==='reply_continuation'?'查看原回复':resume?'查看中断位置':'查看原方案';
      row.append(button(label,async()=>{
        const topic=state.topics.find(t=>t.id===turn.topic);
        if (topic) await focusTurnElement({topic:topic.id,epoch:topic.epoch},ev.source_turn,(resume?'question-':'answer-')+ev.source_turn);
      }));
    }
    if (!compact && ev.command && !ev.direct) row.append(element('pre',ev.command));
    if (ev.mcp_source) {
      const trace = document.createElement('details');
      trace.append(element('summary','MCP 来源与返回内容'),element('p',ev.mcp_source));
      if (ev.mcp_result) trace.append(element('pre',ev.mcp_result));
      row.append(trace);
    }
    if (!compact && ev.exit_code !== undefined) row.append(element('p','退出代码 '+ev.exit_code));
    if (!compact && ev.output !== undefined) {
      const output = element('pre',ev.output || '（无输出）');
      if (ev.direct && (ev.output.length>1000 || ev.output.split('\n').length>12)) {
        const details=element('details','');
        details.append(element('summary','查看完整输出'),output);
        row.append(details);
      } else row.append(output);
    }
    if (!compact && (ev.tool==='run_terminal' || ev.run_id)) {
      const actions=element('div','','terminal-copy');
      const command=ev.command || (ev.direct ? turn.question.slice(1) : '');
      if (command) actions.append(PersonalbotMarkdown.copyButton('复制命令',command));
      if (ev.output) actions.append(PersonalbotMarkdown.copyButton('复制输出',ev.output));
      if (actions.childElementCount) row.append(actions);
    }
    if (history && ev.artifact_id && !ev.deliverables?.length && turn.source_root) window.terminalDownload(row,ev,turn);
    if (history && ev.workspace) row.append(element('small',ev.workspace+' · '+(ev.network?'本次允许联网':'断网')+
      (ev.ended && ev.started ? ' · '+Math.max(0,Math.round(ev.ended-ev.started))+' 秒' : '')));
    if (!history && window.terminalControls && (ev.tool==='run_terminal' || ev.run_id || ev.artifact_id)) window.terminalControls(row,ev,turn,compact);
    if (ev.changes?.length) {
      const details = document.createElement('details');
      details.append(element('summary','查看 '+ev.changes.length+' 项文件差异'));
      let loading=false;
      details.addEventListener('toggle',async()=>{
        if (!details.open || loading || details.childElementCount!==1) return;
        loading=true;
        try {
          const epoch=state.topics.find(t=>t.id===turn.topic)?.epoch;
          const changes=ev.diff_event===undefined ? ev.changes :
            (await api('change_detail',{topic:turn.topic,epoch,turn:turn.id,event:ev.diff_event})).changes;
          if (details.isConnected && details.open && active===turn.topic && state.topics.find(t=>t.id===active)?.epoch===epoch)
            details.append(...changes.map(c=>changeView(c)));
        } catch(error) { if (details.isConnected && details.open) notice(error); }
        finally { loading=false; }
      });
      row.append(details);
    }
    if (ev.card && turn.status==='running' && (compact || ev.direct)) row.append(approvalCard(ev.card, turn.topic));
    chat.append(row);
    return row;
  }
  function plan(steps,box,view,running) {
    const done=steps.filter(step=>step.status==='completed').length;
    const current=steps.find(step=>step.status==='in_progress');
    const details=element('details','','turn-plan');
    details.open=view.planOpen ?? running;
    details.addEventListener('toggle',()=>{if (details.isConnected) view.planOpen=details.open;});
    const heading=element('summary','执行计划 · '+done+'/'+steps.length);
    if (current && running) heading.append(element('span','　'+current.text,'plan-current'));
    const list=element('ol','');
    const labels={pending:running?'待处理':'未完成',in_progress:running?'进行中':'未完成',completed:'已完成'};
    for (const step of steps) {
      const item=element('li','');
      item.dataset.status=step.status;
      item.append(element('span',labels[step.status],'plan-status'),element('span',step.text));
      list.append(item);
    }
    details.append(heading,list);
    box.append(details);
  }
  function failed(ev) {
    return ev.status==='error' || (Number.isInteger(ev.exit_code) && ev.exit_code!==0);
  }
  function activityFilter(rows) {
    const bar=element('div','','activity-filter');
    const field=element('input',''), count=element('output','');
    field.type='search';
    field.placeholder='筛选路径、命令或输出';
    field.setAttribute('aria-label','筛选本轮执行步骤');
    const errors=element('button','只看异常');
    errors.type='button';
    errors.setAttribute('aria-pressed','false');
    bar.append(field,errors,count);
    rows.before(bar);
    let entries=[];
    const normalize=text=>text.toLowerCase().replaceAll('\\','/');
    function apply() {
      const query=normalize(field.value.trim());
      const onlyFailed=errors.getAttribute('aria-pressed')==='true';
      let visible=0;
      for (const {row,text,error} of entries) {
        row.hidden=(onlyFailed && !error) || !text.includes(query);
        if (!row.hidden) visible++;
      }
      count.textContent=visible+' / '+entries.length+' 步';
    }
    field.oninput=apply;
    errors.onclick=()=>{
      errors.setAttribute('aria-pressed',String(errors.getAttribute('aria-pressed')!=='true'));
      apply();
    };
    bar.onkeydown=event=>{
      if (event.key!=='Escape' || event.isComposing) return;
      event.preventDefault();
      event.stopPropagation();
      field.value='';
      errors.setAttribute('aria-pressed','false');
      field.focus();
      apply();
    };
    return events=>{
      entries=events.map((ev,i)=>{
        const row=rows.children[i];
        if (entries[i]?.row===row) return entries[i];
        const text=normalize([names[ev.tool],ev.tool,ev.path,ev.detail,ev.command,ev.output,
          ...(ev.changes || []).map(change=>change.path),...(ev.locations || []).map(hit=>hit.path),
          ...(ev.found_files || [])].join('\n'));
        return {row,text,error:failed(ev)};
      });
      apply();
    };
  }
  function activity(box) {
    const details=element('details','','agent-activity');
    const heading=element('summary',''), rows=element('div','');
    details.append(heading,rows);
    box.append(details);
    const signatures=[];
    let events=[],turn,root,filter;
    function drawRows() {
      if (!details.open) {
        if (signatures.length) {
          rows.replaceChildren();
          filter?.([]);
        }
        signatures.length=0;
        return;
      }
      const evidence=new Set(root && root===turn.source_root ? turn.evidence : []);
      for (let i=0;i<events.length;i++) {
        const ev=events[i], hits=activityLocations(ev,evidence);
        const signature=JSON.stringify([ev,hits]);
        if (signature===signatures[i]) continue;
        signatures[i]=signature;
        const fragment=document.createDocumentFragment();
        const row=render(ev,turn,fragment,false,true);
        if (hits.length) row.append(activitySources(ev,turn,hits));
        if (ev.tool==='find_files' && ev.found_files?.length) row.append(foundFiles(ev,turn,root));
        const old=rows.children[i];
        if (old) old.replaceWith(fragment); else rows.append(fragment);
      }
      while (rows.children.length>events.length) rows.lastElementChild.remove();
      signatures.length=events.length;
      if (events.length>=6 && !filter) filter=activityFilter(rows);
      filter?.(events);
    }
    details.addEventListener('toggle',drawRows);
    return (updated,currentTurn,currentRoot)=>{
      if (turn?.events===currentTurn.events && turn.status===currentTurn.status &&
          turn.evidence===currentTurn.evidence && root===currentRoot) return;
      events=updated; turn=currentTurn; root=currentRoot;
      const files=new Set(events.filter(ev=>ev.tool==='read_file' && ev.status==='done').map(ev=>ev.path));
      const current=events.findLast(ev=>ev.status==='running');
      const label=current && turn.status==='running' ? '正在处理 · '+(current.purpose || current.path || names[current.tool] || current.tool)
        : files.size ? '已查看 '+files.size+' 个文件 · 执行详情' : '查看执行详情';
      const duration=turn.started_at && turn.finished_at ? ' · 本轮 '+elapsedTime(turn.started_at,turn.finished_at) : '';
      const text=label+'（'+events.length+' 步）'+duration;
      if (heading.textContent!==text) heading.textContent=text;
      drawRows();
    };
  }
  function returnToChat(dialog) {
    dialog.close();
    if ($('sourceSheet').open || narrowSource.matches && !sourceDrawer.hidden) dismissSource();
  }
  function reviewNotes(revisions, scopeLabel, canEdit) {
    const panel=$('reviewNotes'), list=$('reviewNoteList'), copy=$('copyReviewNotes');
    const notes=new Map(), keys=new Map();
    for (const [path,revision] of revisions) {
      const key=revision.replace('personalbot-viewed:', 'personalbot-review-notes:');
      keys.set(path,key);
      if (!canEdit()) continue;
      try {
        for (const entry of JSON.parse(sessionStorage.getItem(key) || '[]')) {
          if (Array.isArray(entry) && entry.length===2 && entry.every(v=>typeof v==='string')) {
            notes.set(JSON.stringify([path,entry[0]]),{path,line:entry[0],text:entry[1]});
          }
        }
      } catch {}
    }
    function save(path) {
      const entries=Array.from(notes.values()).filter(n=>n.path===path).map(n=>[n.line,n.text]);
      try {
        if (entries.length) sessionStorage.setItem(keys.get(path),JSON.stringify(entries));
        else sessionStorage.removeItem(keys.get(path));
      } catch { notice('浏览器未能保存审阅草稿，请在关闭窗口前将意见加入输入框。'); }
    }
    function describe(n) { return '「'+n.path+'」'+(n.line?'（'+n.line+'）':''); }
    function update() {
      panel.hidden=!notes.size;
      $('reviewNotesCount').textContent='待发审阅意见（'+notes.size+'）';
      copy.disabled=!Array.from(notes.values()).some(n=>n.text.trim());
    }
    function render(focusKey) {
      list.replaceChildren();
      for (const [key,n] of notes) {
        const row=element('div',''), label=element('label',describe(n)), input=element('textarea','');
        input.rows=2; input.value=n.text;
        input.oninput=()=>{ n.text=input.value; save(n.path); update(); };
        label.append(input);
        const remove=button('移除',async()=>{
          notes.delete(key); save(n.path); render();
          (list.querySelector('textarea') || $('reviewActions').querySelector('.review-add-note'))?.focus();
        });
        remove.setAttribute('aria-label','移除对'+describe(n)+'的意见');
        row.append(label,remove); list.append(row);
        if (key===focusKey) input.focus();
      }
      update();
    }
    copy.onclick=()=>{
      const input=$('question');
      if (!canEdit() || input.readOnly || $('composer').hidden) return;
      if (input.value.trimStart().startsWith('!')) return notice('请先处理输入框中的直接命令。');
      const ready=Array.from(notes.entries()).filter(([,n])=>n.text.trim());
      if (!ready.length) return;
      const lines=ready.map(([,n])=>describe(n)+'：'+n.text.trim());
      const draft=(input.value?input.value+'\n\n':'')+'关于'+scopeLabel+'的改动：\n'+lines.join('\n\n');
      if (new TextEncoder().encode(draft).length>16000) return notice('加入后将超出消息长度，请缩短意见或分批加入。');
      input.value=draft; input.dispatchEvent(new Event('input'));
      for (const [key] of ready) notes.delete(key);
      for (const path of new Set(ready.map(([,n])=>n.path))) save(path);
      render(); returnToChat($('changeReview')); input.focus(); input.setSelectionRange(draft.length,draft.length);
    };
    panel.open=false;
    render();
    return (path,line)=>{
      if (!canEdit()) return;
      const key=JSON.stringify([path,line]);
      if (!notes.has(key)) { notes.set(key,{path,line,text:''}); save(path); }
      panel.hidden=false; panel.open=true; render(key);
    };
  }
  function readReviewFile(scope,path,anchor,onBack,valid) {
    const panel=$('reviewDisk'),actions=$('reviewActions'),patch=$('reviewPatch');
    const status=element('p',''),body=element('pre','','disk-lines'),controls=element('div','','diff-pages');
    const back=button('返回差异',async()=>{
      panel.hidden=true; panel.replaceChildren(); actions.hidden=patch.hidden=false;
      onBack();
    });
    const previous=button('上段',()=>load({before:page.start}));
    const next=button('下段',()=>load({start:page.start+page.lines.length}));
    const first=button('回到开头',()=>load({start:1}));
    const jump=lineJump(n=>load({start:n},true));
    let page,sequence=0;
    function paging() {
      previous.disabled=!page?.lines.length || page.start<=1;
      next.disabled=!page?.has_more;
      first.disabled=page?.start===1;
    }
    async function load(range,jumped=false) {
      const ticket=++sequence;
      status.textContent='正在读取当前文件…';
      previous.disabled=next.disabled=first.disabled=true;
      try {
        const data=await api('workspace_preview',{...scope,path,...range});
        if (ticket!==sequence || !back.isConnected || !valid()) return;
        if (jumped && !data.lines.length) throw new Error('当前文件没有第 '+range.start+' 行。');
        page=data;
        const last=data.start+data.lines.length-1;
        let label=data.lines.length?'当前磁盘第 '+data.start+'–'+last+' 行。':'这一段在当前文件中没有内容。';
        if (anchor && anchor.number>=data.start && anchor.number<=last)
          label+=data.lines[anchor.number-data.start]===anchor.text.replace(/\r$/,'')?'所选行与历史差异中的文字一致。':'所选行的文字已变化。';
        status.textContent=label;
        body.replaceChildren(...PersonalbotMarkdown.sourceLines(path,data.lines).map((line,i)=>{
          const number=data.start+i,row=element('span',String(number).padStart(4)+'  ');
          row.append(line);
          if ((jumped?range.start:anchor?.number)===number) row.classList.add('disk-anchor');
          return row;
        }));
        body.scrollTop=body.scrollLeft=0;
        paging();
        if (jumped) {body.tabIndex=-1;body.focus({preventScroll:true});}
        return true;
      } catch(error) {
        if (ticket!==sequence || !back.isConnected || !valid()) return;
        status.textContent=error.message;
        if (!jumped) {body.replaceChildren();page=null;}
        paging();
        if (!page) first.disabled=range.start===1;
        if (jumped) throw error;
      }
    }
    status.setAttribute('role','status');
    controls.append(back,previous,next,first,jump);
    panel.replaceChildren(controls,status,body);
    panel.onkeydown=event=>focusLineJump(event,panel);
    patch.hidden=actions.hidden=true; panel.hidden=false;
    back.focus();
    return load({start:anchor?.number || 1});
  }
  let restoreAttempt=0;
  async function previewRestore(opener,scope,label,valid,candidates) {
    const dialog=$('restoreReview'),parent=$('changeReview');
    if (dialog.open || !valid() || opener.disabled) return;
    const attempt=++restoreAttempt;
    const picker=$('restorePicker'),all=$('restoreAll'),choices=$('restoreChoices'),back=$('reviseRestore');
    const loss=$('restoreLoss'),ack=$('confirmLoss'),diff=$('restoreDiff');
    const confirm=$('applyRestore'),cancel=$('cancelRestore'),status=$('restoreStatus');
    const target=$('reviewRoot').textContent+'\n'+label;
    let request,files,losses;
    function cleanup() {
      if (dialog.open || dialog.onclose!==cleanup) return;
      diff.replaceChildren();choices.replaceChildren();
      loss.hidden=picker.hidden=back.hidden=true;
      loss.querySelector('span').textContent='';
      all.onchange=choices.onchange=ack.onchange=back.onclick=null;
      confirm.onclick=cancel.onclick=dialog.oncancel=dialog.onclose=null;
      if (parent.open && opener.isConnected) opener.focus({preventScroll:true});
    }
    function selected() {
      return Array.from(choices.querySelectorAll('input:checked'),input=>input.value);
    }
    function updateCount() {
      const count=selected().length;
      all.checked=count===candidates.length;
      all.indeterminate=count>0 && !all.checked;
      confirm.disabled=count===0 || count>32;
      status.textContent='已选 '+count+' / '+candidates.length+' 个文件。'+(count>32?'每批最多还原 32 个文件。':'');
    }
    function choose() {
      request=null;
      diff.replaceChildren();
      loss.hidden=back.hidden=true;
      picker.hidden=picker.disabled=false;
      $('restoreTitle').textContent='批量还原';
      $('restoreScope').textContent=target+' · 当前列表中有可还原记录的文件';
      confirm.textContent='预览还原';
      confirm.classList.remove('delete-file');
      confirm.onclick=()=>preview().catch(notice);
      updateCount();
      if (dialog.open) all.focus();
    }
    async function preview() {
      const args=candidates?{...scope,paths:selected()}:scope;
      if (candidates) {
        picker.disabled=confirm.disabled=true;
        status.textContent='正在核对所选文件…';
      } else opener.disabled=true;
      let result;
      try {result=await api('restore_preview',args);}
      catch (error) {
        if (!candidates) throw error;
        if (dialog.open && attempt===restoreAttempt) {
          picker.disabled=false;
          updateCount();
          status.textContent=error.message;
        }
        return;
      } finally {opener.disabled=false;}
      if (attempt!==restoreAttempt || !opener.isConnected || !valid() || !parent.open ||
          dialog.open!==!!candidates) return;
      files=result.changes || [result.change];
      losses=result.confirm_losses || [];
      request={...args,token:result.token,submission_id:crypto.randomUUID()};
      const multiple=files.length>1,remove=!multiple && files[0].action==='删除';
      picker.hidden=true;
      back.hidden=!candidates;
      back.disabled=false;
      loss.hidden=!losses.length;
      ack.checked=ack.disabled=false;
      const deletions=files.filter(file=>file.action==='删除').length;
      const effect=!deletions?'清空':deletions===losses.length?'删除':'删除或清空';
      loss.querySelector('span').textContent=losses.length?'我确认'+effect+'以下文件：'+losses.join('、'):'';
      ack.onchange=()=>{confirm.disabled=!ack.checked;};
      $('restoreTitle').textContent=multiple?'还原这 '+files.length+' 个文件？':remove?'删除这次新增的文件？':'还原此文件？';
      $('restoreScope').textContent=target+' · 还原'+(multiple?'所选文件':'此文件')+'的 '+result.count+' 次改动';
      diff.replaceChildren(...files.map(change=>changeView(change,null,null,false,files.length>=5)));
      diff.scrollTop=0;
      status.textContent='确认后会写入当前工作区，并在对话中记录这次还原。';
      confirm.textContent=remove?'确认删除文件':'确认还原';
      confirm.classList.toggle('delete-file',remove || !!losses.length);
      confirm.disabled=!!losses.length;
      confirm.onclick=apply;
      if (!dialog.open) showDialog();
      cancel.focus();
      dialog.scrollTop=0;
    }
    function showDialog() {
      dialog.onclose=cleanup;
      cancel.disabled=false;
      dialog.oncancel=event=>{if (cancel.disabled) event.preventDefault();};
      cancel.onclick=()=>dialog.close();
      dialog.showModal();
    }
    async function apply() {
      if (confirm.disabled || !dialog.open || !request || (losses.length && !ack.checked)) return;
      if (!valid()) {status.textContent='工作区已经变化，请重新打开改动。';confirm.disabled=true;return;}
      if (losses.length) request.confirm_losses=losses;
      confirm.disabled=cancel.disabled=ack.disabled=back.disabled=true;
      status.textContent='正在核对并还原…';
      try {
        await api('restore_apply',request);
      } catch (error) {
        const rejected=error.status>=400 && error.status<500;
        const received=!rejected && await api('submission_received',request).catch(()=>false);
        if (!received) {
          if (!dialog.open || confirm.onclick!==apply) return;
          cancel.disabled=false;
          back.disabled=!rejected;
          confirm.disabled=rejected;
          status.textContent=rejected ? error.message : '尚未确认结果。可重试同一次还原，或关闭后核对改动记录。';
          return;
        }
      }
      if (!dialog.open || confirm.onclick!==apply) return;
      dialog.close();
      parent.close();
      if (active!==scope.topic) return;
      notice(files.length>1?'已还原 '+files.length+' 个文件。':'已还原「'+files[0].path+'」。');
      await refresh(scope.topic).catch(notice);
      if (active===scope.topic && historical) showLatest();
    }
    if (!candidates) return preview();
    choices.replaceChildren(...candidates.map(([path,changes])=>{
      const row=element('label',''),check=element('input','');
      check.type='checkbox';check.value=path;
      const action=changes[0].before_hash===null?'删除':changes.at(-1).after_hash===null?'恢复文件':'还原内容';
      row.append(check,element('span',path),element('small',action));
      return row;
    }));
    choices.onchange=updateCount;
    all.onchange=()=>{
      for (const input of choices.querySelectorAll('input')) input.checked=all.checked;
      updateCount();
    };
    back.onclick=choose;
    choose();
    showDialog();
  }
  function diffFindControls(list,visibleChanges,selectFile) {
    const panel=$('diffFind'),opener=$('openDiffFind'),input=$('diffQuery'),counter=$('diffCount');
    const previous=$('diffFindPrev'),next=$('diffFindNext'),patch=$('reviewPatch');
    const scope=$('diffScope'),multiple=list.childElementCount>1;
    const limit=2000;
    let hits=[],index=0,timer,mark,truncated=false;
    const current=()=>list.querySelector('[aria-current]')?.dataset.path;
    const count=()=>hits.length+(truncated?'+':'');
    function unmark() {
      if (mark?.isConnected) {
        const cell=mark.parentElement;
        mark.replaceWith(...mark.childNodes);
        cell.normalize();
      }
      mark=null;
    }
    function clear() {
      clearTimeout(timer);
      timer=null;
      hits=[];
      truncated=false;
      unmark();
      counter.textContent=counter.title='';
      previous.disabled=next.disabled=true;
    }
    function reveal(target) {
      unmark();
      index=(target+hits.length)%hits.length;
      const hit=hits[index];
      if (current()!==hit.path) selectFile(hit.path);
      mark=diffViews.get(patch.children[hit.part])?.showMatch(hit);
      counter.textContent=(index+1)+' / '+count();
      if (mark) {
        const area=patch.getBoundingClientRect(),rect=mark.getBoundingClientRect();
        patch.scrollTop+=rect.top-area.top-(area.height-rect.height)/2;
        panel.scrollIntoView({block:'nearest'});
        mark.scrollIntoView({block:'nearest'});
      }
    }
    function search(target=0) {
      clear();
      if (panel.hidden || !input.value.trim() || opener.hidden) return;
      const pattern=literalExpression(input.value,findOptions('diff'));
      const activePath=current();
      for (const item of list.children) {
        if (item.hidden || scope.value==='file' && item.dataset.path!==activePath) continue;
        const changes=visibleChanges(item.dataset.path);
        if (changes.some((change,part)=>collectDiffHits(change,part,pattern,hits,limit))) {
          truncated=true;
          break;
        }
      }
      if (!hits.length) {counter.textContent='无匹配';return;}
      previous.disabled=next.disabled=false;
      if (truncated) counter.title='仅定位前 '+limit+' 处，请输入更具体的文字。';
      if (target==='current') {
        index=hits.findIndex(hit=>hit.path===activePath);
        if (index<0) {counter.textContent='0 / '+count();return;}
        target=index;
      }
      reveal(target<hits.length?target:0);
    }
    function step(direction) {
      if (timer) search(direction>0?0:-1);
      else if (hits.length) reveal(index<0 && direction<0?-1:index+direction);
    }
    function close() {
      clear();
      panel.hidden=true;
      scope.hidden=true;
      opener.setAttribute('aria-expanded','false');
    }
    function open(all) {
      const mode=multiple && all?'list':'file';
      if (panel.hidden || scope.value!==mode) {
        scope.value=mode;
        scope.hidden=!multiple;
        panel.hidden=false;
        opener.setAttribute('aria-expanded','true');
        search();
      }
      input.focus();input.select();
    }
    opener.onclick=()=>open(!patch.querySelector('.diff-gutter'));
    opener.title=multiple?'查找当前差异 (Ctrl+F) 或列表内文件 (Ctrl+Shift+F)':'查找当前文件的差异 (Ctrl+F)';
    scope.onchange=()=>{search();input.focus();};
    input.value='';
    close();
    $('closeDiffFind').onclick=()=>{close();opener.focus();};
    input.oninput=event=>{
      clear();
      if (!event.isComposing && input.value.trim()) timer=setTimeout(search,150);
    };
    bindFindKeys(input,previous,step);
    setFindOptions('diff');
    bindFindOptions('diff',()=>search());
    function keydown(event) {
      if (event.isComposing || event.altKey || event.defaultPrevented || opener.hidden) return;
      if (event.ctrlKey || event.metaKey) {
        if (event.key.toLowerCase()==='f') {
          event.preventDefault();open(event.shiftKey);
        }
      } else if (!panel.hidden && event.key==='F3') {
        event.preventDefault();step(event.shiftKey?-1:1);
      } else if (!panel.hidden && event.key==='Escape' && (panel.contains(event.target) || event.target===scope)) {
        event.preventDefault();$('closeDiffFind').click();
      }
    }
    function refresh(keepPosition) {
      opener.hidden=!multiple && !Array.from(patch.children).some(item=>diffViews.has(item));
      if (opener.hidden) close();
      else if (!panel.hidden) search(keepPosition && index>=0?index:'current');
    }
    return {refresh,keydown,close,filter:()=>{if (scope.value==='list' && !panel.hidden) search('current');}};
  }
  let releaseReview;
  function review(events,turn,box,initialPath,returnToHistory) {
    const files = new Map();
    const range=!!turn.first_turn;
    const scopeLabel='第 '+(range?turn.first_turn+' 至 ':'')+turn.id+' 轮';
    let trigger;
    const orderedChanges=events.flatMap(ev=>ev.changes);
    for (const change of orderedChanges) {
      if (!files.has(change.path)) files.set(change.path,[]);
      files.get(change.path).push(change);
    }
    async function open() {
      const dialog=$('changeReview'), topic=active, epoch=state.topics.find(t=>t.id===active)?.epoch;
      const sourceTopic=turn.topic ?? topic;
      const otherTopic=sourceTopic!==topic;
      if (events.some(ev=>ev.diff_event!==undefined)) {
        const detail=await api('change_detail',{topic,epoch,turn:turn.id});
        if (!trigger?.isConnected || active!==topic || state.topics.find(t=>t.id===topic)?.epoch!==epoch ||
            !$('settingsPage').hidden || document.querySelector('dialog[open]')) return;
        return review([detail],detail,null,initialPath);
      }
      const revisions=new Map(await Promise.all(Array.from(files,async([path,changes])=>{
        const identity=range?[turn.first_turn,turn.id]:turn.id;
        const bytes=new TextEncoder().encode(JSON.stringify([sourceTopic,identity,turn.source_root,path,changes]));
        const digest=await crypto.subtle.digest('SHA-256',bytes);
        const key='personalbot-viewed:'+Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
        try { if (sessionStorage.getItem(key)) seenDiffs.add(key); } catch {}
        return [path,key];
      })));
      if (active!==topic || state.topics.find(t=>t.id===topic)?.epoch!==epoch || !$('settingsPage').hidden ||
          document.querySelector(returnToHistory?'dialog[open]:not(#sourceSheet)':'dialog[open]')) return;
      releaseReview?.();
      function canEdit() {
        const current=state.topics.find(t=>t.id===topic);
        return !otherTopic && active===topic && current?.epoch===epoch && !current.archived && current.root===turn.source_root;
      }
      const addNote=reviewNotes(revisions,scopeLabel,canEdit);
      $('reviewTitle').textContent=otherTopic?scopeLabel+'文件改动 · 只读':range?scopeLabel+'文件改动':'本轮文件改动';
      $('reviewRoot').textContent=(otherTopic?'「'+turn.source_title+'」 · ':'')+(turn.source_root || '独立对话');
      $('reviewRoot').title=$('reviewRoot').textContent;
      const back=$('backToChanges');
      back.hidden=!returnToHistory;
      back.onclick=returnToHistory ? ()=>{dialog.close();returnToHistory();} : null;
      const download=$('downloadTurnPatch');
      download.textContent=range?'下载范围补丁':'下载本轮补丁';
      download.hidden=orderedChanges.length<2 || !orderedChanges.every(canExport);
      download.title='合并'+scopeLabel+'的 '+orderedChanges.length+' 项变更，包含筛选隐藏的文件';
      download.onclick=download.hidden ? null : ()=>{
        try {savePatch(Array.from(files.values(),mergeFileChanges).filter(Boolean),'Personalbot-'+(range?turn.first_turn+'-':'')+turn.id);}
        catch(error) {notice(error);}
      };
      const list=$('reviewFiles');
      const restorable=new Map();
      if (turn.status!=='running' && canEdit()) {
        for (const [path,changes] of files) {
          if (changes.every(ch=>canExport(ch) && Object.hasOwn(ch,'before_hash') && Object.hasOwn(ch,'after_hash')) &&
              changes[0].before_hash!==changes.at(-1).after_hash) restorable.set(path,changes);
        }
      }
      const batch=$('restoreMultiple'),restoreScope={topic,epoch,first:turn.first_turn || turn.id,last:turn.id};
      let candidates=[];
      batch.onclick=()=>previewRestore(batch,restoreScope,scopeLabel,canEdit,candidates).catch(notice);
      const fileToggle=$('toggleReviewFiles');
      fileToggle.hidden=files.size<2;
      function toggleFiles(expanded) {
        fileToggle.setAttribute('aria-expanded',String(expanded));
        fileToggle.textContent=expanded?'收起列表':'切换文件';
      }
      toggleFiles(false);
      fileToggle.onclick=()=>{
        const open=fileToggle.getAttribute('aria-expanded')!=='true';
        toggleFiles(open);
        if (open) list.querySelector('[aria-current]')?.scrollIntoView({block:'nearest'});
      };
      const combined=new Map();
      function visibleChanges(path) {
        return combined.has(path) ? [combined.get(path)].filter(Boolean) : files.get(path);
      }
      const wide=matchMedia('(min-width:900px)');
      let expandedPath,preferSplit=false,selectedPath=files.has(initialPath)?initialPath:files.keys().next().value;
      const query=$('reviewFilter'),unseen=$('reviewUnseen');
      query.value='';unseen.checked=false;
      $('reviewFilters').hidden=files.size<2;
      try { preferSplit=localStorage.getItem('personalbot-review-layout')==='split'; } catch {}
      function progress() {
        const terms=query.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
        let seen=0,matched=0,first,keep=false;
        candidates=[];
        for (const item of list.children) {
          const viewed=seenDiffs.has(revisions.get(item.dataset.path));
          item.classList.toggle('reviewed',viewed);
          item.setAttribute('aria-label',item.dataset.path+(item.dataset.stats || '')+(viewed?'，已查看':''));
          const path=item.dataset.path.toLocaleLowerCase();
          item.hidden=(unseen.checked && viewed) || !terms.every(term=>path.includes(term));
          if (!item.hidden) {
            matched++;first??=item.dataset.path;
            if (restorable.has(item.dataset.path)) candidates.push([item.dataset.path,restorable.get(item.dataset.path)]);
            if (selectedPath===item.dataset.path) keep=true;
          }
          if (viewed) seen++;
        }
        $('reviewProgress').textContent=(range?turn.changed_turns+' 轮有写回 · ':'')+'已查看 '+seen+' / '+files.size+' 个文件'+(terms.length || unseen.checked?' · 筛选出 '+matched+' 个':'');
        $('reviewEmpty').hidden=matched>0;
        batch.hidden=candidates.length<2;
        if (!matched) toggleFiles(true);
        else if (fileToggle.disabled && !fileToggle.getClientRects().length) toggleFiles(false);
        fileToggle.disabled=!matched;
        if (!keep) show(first);
        else find.filter();
      }
      function redraw() {
        const patch=$('reviewPatch');
        if (!selectedPath || patch.hidden) return;
        const gutter=patch.querySelector('.diff-gutter[aria-pressed=true]') || patch.querySelector('.diff-gutter:focus');
        const index=gutter && Array.from(patch.children).indexOf(gutter.closest('.file-difference'));
        const restore=gutter && {
          selected:gutter.hasAttribute('aria-pressed'),focused:gutter===document.activeElement,
          offset:gutter.getBoundingClientRect().top-patch.getBoundingClientRect().top
        };
        show(selectedPath,true);
        if (gutter) diffViews.get(patch.children[index])?.jumpTo(Number(gutter.dataset.number),gutter.dataset.side,restore);
        find.refresh(true);
      }
      function show(path,redrawing=false) {
        if (selectedPath!==path) expandedPath=undefined;
        selectedPath=path;
        let selectedLine='', selectedGutter, diskAnchor;
        $('reviewDisk').hidden=true;
        $('reviewDisk').replaceChildren();
        $('reviewPatch').hidden=$('reviewActions').hidden=false;
        for (const item of list.children) {
          item.tabIndex=item.dataset.path===path ? 0 : -1;
          if (item.dataset.path===path) item.setAttribute('aria-current','true');
          else item.removeAttribute('aria-current');
        }
        $('reviewBody').hidden=!path;
        if (!path) { find.close();$('reviewActions').replaceChildren();$('reviewPatch').replaceChildren();return; }
        $('reviewPath').textContent=path;
        const actions=$('reviewActions');
        actions.replaceChildren();
        const extra=[PersonalbotMarkdown.copyButton('复制文件路径',path)];
        const changes=files.get(path),wideAtOpen=wide.matches,split=wideAtOpen && preferSplit;
        const merged=combined.has(path);
        const visible=visibleChanges(path);
        if (changes.length>1 && changes.every(canExport)) {
          const toggle=button(merged?'逐次查看':'合并查看',async()=>{
            if (merged) combined.delete(path);
            else combined.set(path,mergeFileChanges(changes));
            show(path);
            $('reviewActions').querySelector('.merge-toggle').focus();
          },'merge-toggle');
          toggle.title=merged?'按写回顺序查看 '+changes.length+' 次改动':'对比首次写回前与最后一次写回后的内容';
          actions.append(toggle);
        }
        if (wide.matches && visible.some(splitCapable)) {
          const toggle=button('并排查看',async()=>{
            preferSplit=!preferSplit;
            try { localStorage.setItem('personalbot-review-layout',preferSplit?'split':'unified'); } catch {}
            redraw(); $('reviewActions').querySelector('.split-toggle')?.focus();
          },'split-toggle');
          toggle.setAttribute('aria-pressed',String(split)); actions.append(toggle);
        }
        const key=revisions.get(path);
        const mark=button('标记已查看',async()=>{
          if (seenDiffs.has(key)) seenDiffs.delete(key); else seenDiffs.add(key);
          try {
            if (seenDiffs.has(key)) sessionStorage.setItem(key,'1'); else sessionStorage.removeItem(key);
          } catch {}
          mark.setAttribute('aria-pressed',String(seenDiffs.has(key)));
          progress();
          if (!mark.isConnected) ($('reviewActions').querySelector('.review-mark') || unseen).focus({preventScroll:true});
        },'review-mark');
        mark.setAttribute('aria-pressed',String(seenDiffs.has(key)));
        actions.append(mark);
        const current=state.topics.find(t=>t.id===topic);
        if (canEdit()) {
          const last=changes.at(-1);
          actions.append(button('添加意见',async()=>addNote(path,selectedLine),'review-add-note'));
          if (last.action!=='删除' && (last.diff?.startsWith('--- ') || last.diff==='空文件')) {
            const backToPatch=()=>{
              if (wideAtOpen!==wide.matches) redraw();
              $('reviewActions').querySelector('.review-current-file')?.focus({preventScroll:true});
            };
            const openFile=button('查看当前文件',()=>readReviewFile({topic,epoch},path,diskAnchor,backToPatch,
              ()=>dialog.open && canEdit()),'review-current-file');
            actions.append(openFile);
          }
          if (Object.hasOwn(changes.at(-1),'after_hash')) {
            const result=element('output','','disk-comparison');
            result.setAttribute('aria-live','polite');
            const verify=button('核对磁盘版本',async()=>{
              verify.disabled=true; result.textContent='读取中…';
              try {
                const message=await api('check_recorded_file',{topic,epoch,turn:last.origin_turn || turn.id,path,expected:last.after_hash});
                if (verify.isConnected && dialog.open && canEdit()) result.textContent=message;
              } catch(error) {
                if (verify.isConnected && dialog.open) result.textContent=error.message;
              } finally {verify.disabled=false;}
            });
            extra.push(verify);
            actions.append(result);
          }
          if (restorable.has(path)) {
            const scope={...restoreScope,path};
            const restore=button('预览还原',()=>previewRestore(restore,scope,scopeLabel,canEdit),'review-restore');
            restore.title='还原'+scopeLabel+'对这个文件的全部改动';
            extra.push(restore);
          }
          const reviewable=range ? turn.reviewable : turn.origin==='local' && !(turn.direct ?? turn.question?.startsWith('!'));
          if (current.root && reviewable) {
            const occupied=()=>$('question').value || $('question').readOnly || AttachmentUI.hasFiles(topic);
            const request=button(range?'请助手审阅范围':'请助手审阅本轮',async()=>{
              if (!canEdit() || occupied()) return;
              const input=$('question');
              input.value='/review #'+(range?turn.first_turn+'..#':'')+turn.id+' ';
              input.dispatchEvent(new Event('input'));
              returnToChat(dialog); input.focus();
            });
            request.disabled=!!occupied();
            if (request.disabled) request.title='请先处理输入框中的草稿或附件';
            extra.push(request);
          }
          actions.append(button('在输入框引用',async()=>{
            if (active!==topic || $('question').readOnly || $('composer').hidden) return;
            const input=$('question');
            if (input.value.trimStart().startsWith('!')) return notice('请先处理输入框中的直接命令。');
            const draft=input.value+(input.value ? '\n' : '')+'关于'+scopeLabel+'对「'+path+'」的改动'+(selectedLine?'（'+selectedLine+'）':'')+'：';
            if (messageBytes(draft)>messageLimit) return notice('引用后将超出消息长度，请先缩短草稿。');
            input.value=draft;
            input.dispatchEvent(new Event('input'));
            returnToChat(dialog);
            input.focus();
            input.setSelectionRange(input.value.length,input.value.length);
          }));
        }
        actions.onkeydown=null;
        if (extra.length>1) {
          const toggle=button('更多操作',async()=>expand(expandedPath!==path),'review-more');
          toggle.title=extra.map(item=>item.textContent).join('、');
          function expand(open) {
            expandedPath=open?path:undefined;
            toggle.setAttribute('aria-expanded',String(open));
            for (const item of extra) item.hidden=!open;
          }
          actions.onkeydown=event=>{
            if (event.key==='Escape' && expandedPath===path) {
              event.preventDefault();
              expand(false);
              toggle.focus();
            }
          };
          actions.append(toggle);
          expand(expandedPath===path);
        }
        actions.append(...extra);
        $('reviewPatch').replaceChildren(...visible.map((change,i)=>changeView(change,null,(gutter,reference,anchor)=>{
          selectedGutter?.removeAttribute('aria-pressed');
          const origin=change.origin_turn ? '第 '+change.origin_turn+' 轮，' : '';
          const ordinal=changes.length>1 ? (range?'范围内第 ':'第 ')+(i+1)+' 次变更，' : '';
          const revision=merged ? '合并后，' : origin+ordinal;
          selectedLine=!gutter || selectedGutter===gutter ? '' : revision+reference;
          selectedGutter=selectedLine?gutter:null;
          diskAnchor=selectedGutter?anchor:null;
          selectedGutter?.setAttribute('aria-pressed','true');
          $('reviewPath').textContent=selectedLine ? path+' · '+selectedLine : path;
        },split)));
        if (!visible.length) $('reviewPatch').append(element('p','这 '+changes.length+' 次改动相互抵消，文件与首次修改前一致。'));
        $('reviewPatch').scrollTop=0;
        if (!redrawing) find.refresh(false);
      }
      list.replaceChildren(...Array.from(files,([path,changes])=>{
        const item=button(path,async()=>{
          show(path);
          if (fileToggle.getClientRects().length) {
            toggleFiles(false);
            fileToggle.focus({preventScroll:true});
            $('reviewPath').scrollIntoView({block:'nearest'});
          }
        });
        item.dataset.path=path;
        let added=0,removed=0;
        for (const change of changes) {
          const lines=(change.diff || '').split('\n');
          if (!lines[0].startsWith('--- ') || !lines[1]?.startsWith('+++ ')) continue;
          for (let i=2;i<lines.length;i++) {
            if (lines[i][0]==='+') added++;
            if (lines[i][0]==='-') removed++;
          }
        }
        if (added || removed) {
          const counts=element('small','','diff-counts');
          counts.append(element('span','+'+added),element('span','−'+removed));
          item.dataset.stats='，各次变更累计新增 '+added+' 行，删除 '+removed+' 行';
          item.append(counts);
        }
        return item;
      }));
      list.onkeydown=ev=>{
        if (!['ArrowUp','ArrowDown','Home','End'].includes(ev.key)) return;
        ev.preventDefault();
        const items=Array.from(list.children).filter(item=>!item.hidden);
        if (!items.length) return;
        const i=ev.key==='Home' ? 0 : ev.key==='End' ? items.length-1 :
          items.indexOf(ev.target)+(ev.key==='ArrowUp' ? -1 : 1);
        const item=items[Math.max(0,Math.min(items.length-1,i))];
        show(item.dataset.path); item.focus();
      };
      const find=diffFindControls(list,visibleChanges,path=>{
        show(path,true);
        if (fileToggle.getClientRects().length) toggleFiles(false);
        else list.querySelector('[aria-current]')?.scrollIntoView({block:'nearest'});
      });
      query.oninput=unseen.onchange=progress;
      query.onkeydown=ev=>{
        if (ev.key==='ArrowDown' || ev.key==='Enter') {
          const item=list.querySelector('[aria-current]:not([hidden])');
          if (item) {ev.preventDefault();item.focus();}
        } else if (ev.key==='Escape' && query.value) {
          ev.preventDefault();query.value='';progress();
        }
      };
      progress();
      show(selectedPath);
      const jump=event=>{
        if (!dialog.open || $('restoreReview').open || !$('reviewDisk').hidden || $('reviewBody').hidden || event.target.closest('#reviewNotes')) return;
        find.keydown(event);
        const diff=event.target.closest('.file-difference') || $('reviewPatch').querySelector('[aria-pressed=true]')?.closest('.file-difference');
        focusLineJump(event,diff || $('reviewPatch'));
      };
      document.addEventListener('keydown',jump);
      wide.addEventListener('change',redraw);
      const closed=()=>{if (!dialog.open) releaseReview?.();};
      releaseReview=()=>{
        document.removeEventListener('keydown',jump);
        wide.removeEventListener('change',redraw);
        dialog.removeEventListener('close',closed);
        find.close();
        $('reviewDisk').replaceChildren();
        download.onclick=null;
        batch.onclick=null;
        back.onclick=null;
        releaseReview=null;
      };
      dialog.addEventListener('close',closed);
      dialog.showModal();
    }
    if (!box) return open();
    trigger=button('查看本轮改动 · '+files.size+' 个文件',open,'file-result');
    box.append(trigger);
  }
  let historyInstance=0;
  async function browseChanges(initialPath='',workspace=false) {
    const dialog=$('changeHistory'), query=$('changeQuery'), list=$('changeMatches'), more=$('moreChanges');
    const topic=active, current=state.topics.find(t=>t.id===topic);
    if (!current?.root || dialog.open) return;
    const scope={topic,epoch:current.epoch}, instance=++historyInstance;
    let version=0,timer,before,opening=0;
    const valid=request=>instance===historyInstance && request===version && dialog.open && active===topic && state.topics.find(t=>t.id===topic)?.epoch===scope.epoch;
    const choose=$('chooseRange'),compare=$('openRange'),mode=$('changeScope');
    mode.hidden=!!current.archived;
    mode.value=workspace && !mode.hidden?'workspace':'topic';
    let choosing=false;
    function selectedTurns() {
      return Array.from(list.querySelectorAll('input:checked'),field=>Number(field.value)).sort((a,b)=>a-b);
    }
    function updateRange() {
      const fields=list.querySelectorAll('input');
      $('changeRange').hidden=fields.length<2 || mode.value==='workspace';
      const selected=selectedTurns();
      choose.textContent=choosing?'取消选择':'跨轮查看';
      choose.setAttribute('aria-pressed',String(choosing));
      compare.hidden=!choosing;
      compare.disabled=selected.length!==2;
      $('rangeHint').textContent=!choosing ? '' : selected.length===2 ?
        '第 '+selected[0]+' 至 '+selected[1]+' 轮'+(query.value.trim()?'，含筛选外的文件':'，全部文件') : '选两轮，查看期间所有文件改动';
      for (const field of fields) {
        field.hidden=!choosing;
        if (!choosing) field.checked=false;
        field.disabled=choosing && !field.checked && selected.length===2;
      }
    }
    choose.onclick=()=>{opening++;choosing=!choosing;updateRange();};
    async function openDetail(request,opener,args,path) {
      const selected=++opening;
      let detail;
      try {
        detail=await api(args.turn?'change_detail':'change_range',{...scope,...args});
      } catch (error) {
        if (valid(request) && selected===opening) notice(error);
        return;
      }
      if (!valid(request) || selected!==opening) return;
      const scroll=list.scrollTop;
      dialog.close();
      await review([detail],detail,null,path,()=>{
        if (instance!==historyInstance || active!==topic || state.topics.find(t=>t.id===topic)?.epoch!==scope.epoch ||
            !$('settingsPage').hidden || document.querySelector('dialog[open]:not(#sourceSheet)')) return;
        dialog.showModal();
        list.scrollTop=scroll;
        opener.focus({preventScroll:true});
      });
    }
    compare.onclick=()=>{
      const [first,last]=selectedTurns();
      if (!choosing || !last) return;
      openDetail(version,compare,{first,last}).catch(notice);
    };
    async function load(request,append) {
      more.disabled=true;
      try {
        const project=mode.value==='workspace';
        const result=await api('change_history',{...scope,workspace:project,query:query.value,before:append?before:undefined});
        if (!valid(request)) return;
        const fragment=document.createDocumentFragment();
        for (const record of result.matches) {
          const section=element('section','');
          const heading=element('h3','');
          const title=record.direct?'直接命令':record.excerpt?.replace(/\s+/g,' ').trim() || '助手改动';
          const jump=button('回到原文',async()=>{
            if (!valid(request)) return;
            if (record.source_topic && record.source_topic!==topic) {
              if (jump.disabled) return;
              jump.disabled=true;
              try {
                const historyFrom={...scope,source_epoch:record.source_epoch};
                if (await select(record.source_topic,{searchRoot:current.root,resumeReading:false,historyFrom}))
                  await focusQuestion({topic:record.source_topic,epoch:record.source_epoch},record.turn);
              } finally {jump.disabled=false;}
            } else {
              returnToChat(dialog);
              await focusQuestion(scope,record.turn);
            }
          },'change-origin');
          jump.setAttribute('aria-label','回到第 '+record.turn+' 轮原文');
          const field=element('input','');
          field.type='checkbox';field.value=record.turn;
          field.setAttribute('aria-label','选择第 '+record.turn+' 轮');
          field.onchange=()=>{opening++;updateRange();};
          if (project) {
            const origin=element('div',(record.source_topic===topic?'当前 · ':'')+record.source_title,'change-topic');
            origin.title=record.source_title;section.append(origin);
          } else heading.append(field);
          heading.append(element('span','第 '+record.turn+' 轮 · '+title),jump);
          section.append(heading);
          for (const path of record.paths) {
            const args={turn:record.turn,source_topic:record.source_topic,source_epoch:record.source_epoch};
            const file=button(path,()=>openDetail(request,file,args,path),'change-file');
            section.append(file);
          }
          fragment.append(section);
        }
        if (!append) list.replaceChildren();
        const firstNew=fragment.querySelector('.change-file');
        list.append(fragment);
        updateRange();
        if (!list.childElementCount) list.append(element('p',query.value.trim()?'没有匹配的文件。':
          project?'此工作区还没有可查看的对话改动。':'此对话还没有已写回的工作区改动。'));
        before=result.matches.at(-1)?.turn;
        more.hidden=!result.more;
        if (append) firstNew?.focus();
      } catch(error) {
        if (!valid(request)) return;
        if (append) notice(error); else list.replaceChildren(element('p',error.message));
      } finally {
        if (instance===historyInstance && request===version) more.disabled=false;
      }
    }
    function filter(delay) {
      const request=++version;
      const project=mode.value==='workspace';
      $('changeTitle').textContent=project?'工作区改动':'此对话的工作区改动';
      clearTimeout(timer); before=undefined;
      list.replaceChildren(element('p','查找中…')); more.hidden=true;
      choosing=false;updateRange();
      timer=setTimeout(()=>load(request,false),delay);
    }
    query.value=initialPath.replaceAll('\\','/'); query.oninput=()=>filter(140);
    mode.onchange=()=>filter(0);
    query.onkeydown=ev=>{
      if (ev.key==='Escape' && query.value) {
        ev.preventDefault();query.value='';filter(0);
      } else if (ev.key==='ArrowDown' || ev.key==='Enter') {
        const first=list.querySelector('.change-file');
        if (first) {ev.preventDefault();first.focus();}
      }
    };
    list.onkeydown=ev=>{
      if (!ev.target.matches('.change-file') || !['ArrowUp','ArrowDown','Home','End'].includes(ev.key)) return;
      ev.preventDefault();
      const items=Array.from(list.querySelectorAll('.change-file'));
      const i=ev.key==='Home'?0:ev.key==='End'?items.length-1:items.indexOf(ev.target)+(ev.key==='ArrowUp'?-1:1);
      (i<0?query:items[Math.min(i,items.length-1)]).focus();
    };
    more.onclick=()=>load(version,true);
    dialog.onclose=()=>{if (!dialog.open) {opening++;clearTimeout(timer);}};
    $('changeWorkspace').textContent=current.root;
    dialog.showModal(); query.focus(); filter(0);
  }
  function failure(ev) {
    return [ev.path || names[ev.tool] || ev.tool, ev.detail || '命令退出代码 '+ev.exit_code].join(' · ');
  }
  return {render,activity,review,browseChanges,failed,failure,plan};
})();
