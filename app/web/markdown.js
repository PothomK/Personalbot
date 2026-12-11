'use strict';

const PersonalbotMarkdown = (() => {
  const parser = new marked.Marked({
    gfm: true,
    breaks: true,
    extensions: [{
      name: 'sourceCitation',
      level: 'inline',
      start(text) { return text.indexOf('[['); },
      tokenizer(text) {
        const match = /^\[\[([^\]\n]+)#L(\d+)\]\]/.exec(text);
        if (match) return {type: 'sourceCitation', raw: match[0], path: match[1], line: match[2]};
      },
    }],
  });

  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    if (className) result.className = className;
    return result;
  }

  const entityDecoder = document.createElement('textarea');
  function decode(text) {
    return text.replace(/&(?:[a-zA-Z][a-zA-Z0-9]{0,31}|#[0-9]{1,8}|#x[\da-fA-F]{1,8});/g, entity => {
      entityDecoder.innerHTML = entity;
      return entityDecoder.value;
    });
  }

  function destination(href) {
    try {
      const address = decode(href);
      if (address.includes('[已隐藏')) return null;
      const url = new URL(address);
      if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) return url.href;
    } catch { }
    return null;
  }

  function externalLink(href, label) {
    const link = node('a');
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer nofollow';
    link.append(label);
    return link;
  }

  function copyButton(label, text) {
    const copy = node('button', label);
    copy.type = 'button';
    let reset;
    copy.dataset.label=label;
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(typeof text==='function'?text():text);
        copy.textContent = '已复制';
        clearTimeout(reset);
        reset = setTimeout(() => { copy.textContent = copy.dataset.label; }, 1600);
      } catch {
        notice('无法访问剪贴板，请选中内容后复制。');
      }
    });
    return copy;
  }

  const syntaxNames=new Map(Object.entries({
    html:'markup',xml:'markup',svg:'markup',markup:'markup',css:'css',js:'javascript',javascript:'javascript',
    mjs:'javascript',cjs:'javascript',ts:'typescript',mts:'typescript',cts:'typescript',typescript:'typescript',py:'python',python:'python',ps1:'powershell',pwsh:'powershell',
    powershell:'powershell',sh:'bash',shell:'bash',bash:'bash',json:'json',yml:'yaml',yaml:'yaml',sql:'sql',
  }));
  const syntaxClasses=new Map(Object.entries({
    keyword:'keyword',atrule:'keyword',boolean:'literal',number:'literal',constant:'literal',
    string:'string',char:'string',regex:'string','attr-value':'string',comment:'comment',
    function:'name','class-name':'name',tag:'name',selector:'name',property:'field','attr-name':'field',
  }));
  function syntaxParts(text,language) {
    const grammarName=syntaxNames.get(language?.toLowerCase());
    if (!grammarName || !window.Prism || text.length>24576) return null;
    const parts=[];
    let visited=0;
    function visit(token,style) {
      if (++visited>2500) throw RangeError('code token limit');
      if (typeof token==='string') parts.push([token,style]);
      else if (Array.isArray(token)) {for (const item of token) visit(item,style);}
      else visit(token.content,syntaxClasses.get(token.type) || style);
    }
    try {
      visit(Prism.tokenize(text,Prism.languages[grammarName]));
      return parts;
    } catch {return null;}
  }
  function styled(text,style) {
    return style ? node('span',text,'syntax-'+style) : document.createTextNode(text);
  }
  function codeText(text,language,interactive) {
    const code=node('code');
    const parts=interactive && syntaxParts(text,language);
    if (parts) code.append(...parts.map(([part,style])=>styled(part,style))); else code.textContent=text;
    return code;
  }
  function sourceLines(path,lines,hitIndex,match) {
    const rows=lines.map(()=>document.createDocumentFragment());
    if (!rows.length) return rows;
    const text=lines.join('\n'),language=/\.([a-z0-9]+)$/i.exec(path)?.[1];
    const parts=syntaxParts(text,language) || [[text]];
    const mark=match && node('mark');
    let line=0,offset=0;
    for (const [part,style] of parts) {
      for (const [i,slice] of part.split('\n').entries()) {
        if (i) {line++;offset=0;}
        if (!slice) continue;
        const row=rows[line],end=offset+slice.length;
        if (line===hitIndex && mark && offset<match.index+match[0].length && end>match.index) {
          const a=Math.max(0,match.index-offset),b=Math.min(slice.length,match.index+match[0].length-offset);
          if (a) row.append(styled(slice.slice(0,a),style));
          if (!mark.parentNode) row.append(mark);
          mark.append(styled(slice.slice(a,b),style));
          if (b<slice.length) row.append(styled(slice.slice(b),style));
        } else row.append(styled(slice,style));
        offset=end;
      }
    }
    return rows;
  }
  function foldCode(block,collapsed) {
    const toggle=block.querySelector('.md-code-fold');
    if (!toggle) return;
    block.querySelector('pre').hidden=collapsed;
    toggle.setAttribute('aria-expanded',String(!collapsed));
    toggle.title=(collapsed?'展开':'收起')+'代码 · '+toggle.firstElementChild.textContent+' · '+toggle.lastElementChild.textContent;
    toggle.setAttribute('aria-label',toggle.title);
  }
  function codeBlock(token, interactive) {
    const block = node('div', undefined, 'md-code-block');
    const toolbar = node('div', undefined, 'md-code-tools');
    const language = token.lang?.trim().split(/\s+/, 1)[0];
    const pre = node('pre');
    if (/^[a-z0-9_+#.-]{1,32}$/i.test(language || '')) pre.dataset.language=language;
    pre.append(codeText(token.text,language,interactive));
    const lines=interactive ? token.text.split('\n') : [];
    if (lines.length>12) {
      const toggle=node('button',undefined,'md-code-fold');
      toggle.type='button';
      toggle.append(node('span',language || '代码'),node('small',lines.length+' 行'));
      toggle.onclick=()=>{
        const stuck=toolbar.getBoundingClientRect().top>block.getBoundingClientRect().top+2;
        foldCode(block,!pre.hidden);
        if (stuck) block.scrollIntoView({block:'start'});
      };
      toolbar.append(toggle);
    } else toolbar.append(node('span',language || '代码','md-code-language'));
    if (interactive) {
      const actions=node('span',undefined,'md-code-actions');
      if (lines.some(line=>line.length>60)) {
        const wrap=node('button','自动换行');
        wrap.type='button'; wrap.setAttribute('aria-pressed','false');
        wrap.onclick=()=>wrap.setAttribute('aria-pressed',String(pre.classList.toggle('wrap-code')));
        actions.append(wrap);
      }
      actions.append(copyButton('复制代码',token.text));
      toolbar.append(actions);
    }
    block.append(toolbar, pre);
    if (lines.length>12) foldCode(block,false);
    return block;
  }

  function spreadsheetCell(value) {
    const text=value.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g,' ').trim();
    if (/^[=+\-@＝＋－＠]/.test(text) && !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?%?$/i.test(text))
      return "'"+text;
    return text.startsWith('"')?'"'+text.replaceAll('"','""')+'"':text;
  }
  function copyTable(grid) {
    const copy=copyButton('复制表格',()=>Array.from(grid.rows)
      .filter(row=>!row.hidden)
      .map(row=>Array.from(row.cells,cell=>spreadsheetCell(cell.textContent)).join('\t')).join('\n'));
    copy.title='复制表头和可见行，按列粘贴到电子表格';
    return copy;
  }
  function openTable(grid,raw) {
    const dialog=$('tableReader'),view=$('tableViewport'),field=$('tableFilter');
    const table=grid.cloneNode(true);
    for (const link of table.querySelectorAll('a,button')) link.replaceWith(link.textContent);
    const rows=Array.from(table.tBodies[0].rows);
    const labels=rows.map(row=>Array.from(row.cells,cell=>cell.textContent.toLowerCase()).join('\t'));
    const copy=copyTable(table),markdown=copyButton('复制 Markdown',raw);
    markdown.title='复制完整的 Markdown 表格';
    $('tableActions').replaceChildren(copy,markdown);
    view.replaceChildren(table);
    field.value='';
    function filter() {
      table.querySelector('.table-match')?.classList.remove('table-match');
      const terms=field.value.trim().toLowerCase().split(/\s+/);
      let count=0;
      rows.forEach((row,index)=>{
        const visible=terms.every(term=>labels[index].includes(term));
        if (row.hidden===visible) row.hidden=!visible;
        if (visible) count++;
      });
      $('tableCount').textContent=(count===rows.length?count:count+' / '+rows.length)+' 行';
      $('tableEmpty').hidden=count!==0;
      copy.disabled=!count;
      copy.textContent=copy.dataset.label=count===rows.length?'复制表格':'复制筛选结果';
      view.scrollTop=0;
    }
    field.oninput=filter;
    dialog.onkeydown=event=>{
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase()==='f') {
        event.preventDefault();field.focus();field.select();
      }
    };
    dialog.onclose=()=>{
      if (dialog.open) return;
      view.replaceChildren();
      $('tableActions').replaceChildren();
      field.value='';
      field.oninput=dialog.onkeydown=dialog.onclose=null;
    };
    filter();
    dialog.showModal();
    view.scrollLeft=0;
    field.focus();
    const range=CSS.highlights?.get('message-match')?.values().next().value;
    const source=range?.startContainer.parentElement?.closest('td,th');
    if (source && grid.contains(source)) {
      const row=table.rows[source.parentElement.rowIndex],cell=row.cells[source.cellIndex];
      cell.classList.add('table-match');
      const box=view.getBoundingClientRect(),bounds=cell.getBoundingClientRect();
      if (source.cellIndex) view.scrollLeft=bounds.left-box.left-row.cells[0].offsetWidth-4;
      if (source.parentElement.rowIndex) view.scrollTop=bounds.top-box.top-Math.max(table.tHead.offsetHeight+4,view.clientHeight/3);
    }
  }

  const previews=new WeakMap();
  function render(markdown, citation, previewTarget, documentView) {
    function content(tokens, interactive = true) {
      const fragment = document.createDocumentFragment();
      for (const token of tokens) {
        const piece = renderToken(token, interactive);
        if (piece != null) fragment.append(piece);
      }
      return fragment;
    }

    function table(token, interactive) {
      const scroll = node('div', undefined, 'md-table');
      const grid = node('table');
      function row(cells, header) {
        const tr = node('tr');
        for (const cell of cells) {
          const td = node(header ? 'th' : 'td');
          if (header) td.scope = 'col';
          if (cell.align) td.className = 'md-align-' + cell.align;
          td.append(content(cell.tokens,interactive));
          tr.append(td);
        }
        return tr;
      }
      const head = grid.createTHead();
      head.append(row(token.header, true));
      const body = grid.createTBody();
      for (const cells of token.rows) body.append(row(cells, false));
      scroll.append(grid);
      if (!interactive) return scroll;
      const block=node('div',undefined,'md-table-block');
      const toolbar=node('div',undefined,'md-table-tools');
      const expand=node('button','放大查看');
      expand.type='button';
      expand.setAttribute('aria-haspopup','dialog');
      expand.setAttribute('aria-controls','tableReader');
      expand.onclick=()=>openTable(grid,token.raw.trimEnd());
      toolbar.append(node('span',token.rows.length+' 行 × '+token.header.length+' 列'),expand,copyTable(grid));
      block.append(toolbar,scroll);
      return block;
    }

    function renderToken(token, interactive) {
      switch (token.type) {
        case 'space':
        case 'def': return null;
        case 'text': return token.tokens ? content(token.tokens, interactive) : decode(token.text);
        case 'html': return token.raw;
        case 'escape': return token.text;
        case 'codespan': return node('code', token.text);
        case 'code': return codeBlock(token,interactive);
        case 'sourceCitation': return (interactive && citation?.(token.path, token.line)) || token.raw;
        case 'br':
        case 'hr': return node(token.type);
        case 'table': return table(token,interactive);
        case 'checkbox': return token.checked ? '☑ ' : '☐ ';
        case 'list': {
          const list = node(token.ordered ? 'ol' : 'ul');
          if (token.ordered) list.start = token.start;
          for (const item of token.items) {
            const li = node('li');
            li.append(content(item.tokens, interactive));
            list.append(li);
          }
          return list;
        }
        case 'link':
        case 'image': {
          const label = token.type === 'image' ? '图片 · ' + (decode(token.text) || '打开图片') : content(token.tokens, false);
          if (interactive && documentView) {
            const local=documentView.link(decode(token.href),label);
            if (local) return local;
          }
          if (interactive && token.type==='link' && citation) {
            const local=/^([^?#\r\n]+?)(?:#L|:)([1-9]\d{0,7})$/.exec(decode(token.href));
            if (local) {
              const reference=citation(local[1],local[2],label);
              if (reference) return reference;
            }
          }
          const href = interactive && destination(token.href);
          return href ? externalLink(href, label) : label;
        }
        case 'heading':
        case 'paragraph':
        case 'blockquote':
        case 'strong':
        case 'em':
        case 'del': {
          const tag = token.type === 'heading' ? 'h' + token.depth : token.type === 'paragraph' ? 'p' : token.type;
          const result = node(tag);
          result.append(content(token.tokens, interactive));
          return result;
        }
        default: return token.raw;
      }
    }

    try {
      const tokens=parser.lexer(markdown);
      if (documentView) {
        const fragment=document.createDocumentFragment();
        let cursor=0,line=1;
        for (const token of tokens) {
          const offset=markdown.indexOf(token.raw,cursor);
          for (;cursor<offset;cursor++) if (markdown[cursor]==='\n') line++;
          const start=line;
          const end=offset<0?cursor:offset+token.raw.length;
          for (;cursor<end;cursor++) if (markdown[cursor]==='\n') line++;
          const block=renderToken(token,true);
          if (block==null) continue;
          if (block instanceof HTMLElement && offset>=0) block.dataset.sourceLine=start;
          fragment.append(block);
        }
        return fragment;
      }
      if (!previewTarget) return content(tokens);
      const links=JSON.stringify(tokens.links);
      const prior=previews.get(previewTarget), blocks=prior?.blocks || [];
      let keep=0;
      if (prior?.links===links) {
        while (keep<blocks.length && keep<tokens.length && blocks[keep].type===tokens[keep].type &&
               blocks[keep].raw===tokens[keep].raw) keep++;
      }
      if (!prior) previewTarget.replaceChildren();
      for (const block of blocks.splice(keep)) block.nodes.forEach(n=>n.remove());
      const suffix=document.createDocumentFragment();
      for (let i=keep;i<tokens.length;i++) {
        const fragment=content([tokens[i]],false);
        blocks.push({type:tokens[i].type,raw:tokens[i].raw,nodes:Array.from(fragment.childNodes)});
        suffix.append(fragment);
      }
      previewTarget.append(suffix);
      previews.set(previewTarget,{links,blocks});
    } catch {
      if (previewTarget) {
        previews.delete(previewTarget);
        previewTarget.textContent=markdown;
      } else return document.createTextNode(markdown);
    }
  }

  function relativeLink(href,path) {
    let address;
    try {address=decodeURIComponent(href).replaceAll('\\','/');} catch {return null;}
    if (!address || /^\/|[:?*\x00-\x1f]/.test(address)) return null;
    if (address.startsWith('#')) return {anchor:address.slice(1)};
    const location=/^([^#]+?)(?:#L([1-9]\d{0,7}))?$/.exec(address);
    if (!location || location[1].endsWith('/') || Number(location[2])>10000000) return null;
    const parts=path.split('/').slice(0,-1);
    for (const part of location[1].split('/')) {
      if (part==='.' || !part) continue;
      if (part==='..') {
        if (!parts.length) return null;
        parts.pop();
      } else {
        if (['.git','.ssh','.aws','.gnupg'].includes(part.toLowerCase())) return null;
        parts.push(part);
      }
    }
    return parts.length?{path:parts.join('/'),line:Number(location[2]) || 1}:null;
  }
  let readerVersion=0;
  async function openDocument(scope,path,version,line,valid,openSource) {
    const dialog=$('markdownReader'),body=$('documentBody'),status=$('documentStatus');
    const sections=$('documentSections'),jump=$('documentSource');
    if (dialog.open || !valid()) return;
    const request=++readerVersion;
    const current=()=>request===readerVersion && dialog.open && valid();
    body.replaceChildren();
    body.hidden=sections.hidden=jump.hidden=true;
    status.textContent='正在读取…';
    $('documentTitle').textContent=path;
    $('documentTitle').title=path;
    dialog.onclose=()=>{
      if (dialog.open) return;
      body.replaceChildren();sections.replaceChildren();
      sections.onchange=body.onscroll=jump.onclick=null;
      status.textContent='';
    };
    dialog.showModal();
    const anchors=new Map();
    let opening=false,pinned;
    async function showSource(target,at) {
      if (!current() || opening) return;
      opening=true;
      status.textContent='';
      try {
        if (await openSource(target,at,()=>request===readerVersion && dialog.open) && dialog.open && request===readerVersion) {
          dialog.close();
          $('source').querySelector('.source-gutter[tabindex="0"]')?.focus();
        }
      } catch(error) {
        if (current()) status.textContent=error.message;
      } finally {opening=false;}
    }
    function scrollTo(block) {
      if (block) body.scrollTop+=block.getBoundingClientRect().top-body.getBoundingClientRect().top-8;
      else body.scrollTop=0;
      pinned=block && {block,position:body.scrollTop};
      body.onscroll?.();
    }
    function link(href,label) {
      const local=relativeLink(href,path);
      if (!local) return null;
      const control=node('button','','md-local');
      control.type='button';control.append(label);
      control.title=href;
      control.onclick=()=>{
        if (local.path) return showSource(local.path,local.line);
        const heading=anchors.get(local.anchor.toLowerCase());
        status.textContent=local.anchor && !heading?'未找到此标题。':'';
        if (heading || !local.anchor) scrollTo(heading);
      };
      return control;
    }
    try {
      const markdown=await api('workspace_markdown',{...scope,path,version});
      if (!current()) return;
      if (!markdown.trim()) {status.textContent='空文档';return;}
      body.append(render(markdown,null,null,{link}));
      const blocks=Array.from(body.children).filter(el=>el.dataset.sourceLine);
      const headings=blocks.filter(el=>/^H[1-6]$/.test(el.tagName));
      sections.replaceChildren(new Option('文档开头','0'));
      for (const [i,heading] of headings.entries()) {
        const label=heading.textContent.trim();
        const slug=label.toLowerCase().replace(/[^\p{L}\p{N}\p{M}\s_-]/gu,'').replace(/\s/g,'-');
        let id=slug,n=0;
        while (anchors.has(id)) id=slug+'-'+(++n);
        anchors.set(id,heading);
        sections.add(new Option('　'.repeat(Number(heading.tagName[1])-1)+(label || '无标题'),String(i+1)));
      }
      function topIndex(items) {
        const top=body.getBoundingClientRect().top+10;
        let lo=0,hi=items.length;
        while (lo<hi) {
          const mid=(lo+hi)>>1;
          if (items[mid].getBoundingClientRect().top<=top) lo=mid+1;
          else hi=mid;
        }
        return lo-1;
      }
      sections.hidden=!headings.length;
      sections.onchange=()=>scrollTo(headings[sections.selectedIndex-1]);
      body.hidden=jump.hidden=false;
      status.textContent='';
      body.onscroll=()=>{
        if (pinned && pinned.position!==body.scrollTop) pinned=null;
        const block=pinned?.block || blocks[topIndex(blocks)];
        const at=Number(block?.dataset.sourceLine || 1);
        sections.selectedIndex=pinned?headings.findLastIndex(heading=>Number(heading.dataset.sourceLine)<=at)+1:topIndex(headings)+1;
        jump.title='定位到第 '+at+' 行';
        jump.onclick=()=>showSource(path,at);
      };
      scrollTo(blocks.findLast(block=>Number(block.dataset.sourceLine)<=line));
      body.focus({preventScroll:true});
    } catch(error) {if (current()) status.textContent=error.message;}
  }

  return {render, copyButton, sourceLines, foldCode, openDocument};
})();
