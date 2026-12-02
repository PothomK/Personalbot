'use strict';

const PersonalbotMarkdown = (() => {
  // Tokenize citations before ordinary inline syntax can split a file path.
  // Marked handles code blocks and code spans as opaque tokens.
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

  // Decode only entity references. Model text never becomes HTML.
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
    } catch { /* Unusable destinations keep their visible label. */ }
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

  function codeBlock(token) {
    const block = node('div', undefined, 'md-code-block');
    const toolbar = node('div', undefined, 'md-code-tools');
    const language = token.lang?.trim().split(/\s+/, 1)[0];
    const copy = node('button', '复制代码');
    copy.type = 'button';
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(token.text);
        copy.textContent = '已复制';
        setTimeout(() => { copy.textContent = '复制代码'; }, 1600);
      } catch {
        notice('无法访问剪贴板，请选中代码并复制。');
      }
    });
    toolbar.append(node('span', language || '代码'), copy);
    const pre = node('pre');
    pre.append(node('code', token.text));
    block.append(toolbar, pre);
    return block;
  }

  function render(markdown, citation) {
    function content(tokens, interactive = true) {
      const fragment = document.createDocumentFragment();
      for (const token of tokens) {
        const piece = renderToken(token, interactive);
        if (piece != null) fragment.append(piece);
      }
      return fragment;
    }

    function table(token) {
      const scroll = node('div', undefined, 'md-table');
      const grid = node('table');
      function row(cells, header) {
        const tr = node('tr');
        for (const cell of cells) {
          const td = node(header ? 'th' : 'td');
          if (header) td.scope = 'col';
          if (cell.align) td.className = 'md-align-' + cell.align;
          td.append(content(cell.tokens));
          tr.append(td);
        }
        return tr;
      }
      const head = grid.createTHead();
      head.append(row(token.header, true));
      const body = grid.createTBody();
      for (const cells of token.rows) body.append(row(cells, false));
      scroll.append(grid);
      return scroll;
    }

    function renderToken(token, interactive) {
      switch (token.type) {
        case 'space':
        case 'def': return null;
        case 'text': return token.tokens ? content(token.tokens, interactive) : decode(token.text);
        case 'html': return token.raw;
        case 'escape': return token.text;
        case 'codespan': return node('code', token.text);
        case 'code': return codeBlock(token);
        case 'sourceCitation': return (interactive && citation(token.path, token.line)) || token.raw;
        case 'br':
        case 'hr': return node(token.type);
        case 'table': return table(token);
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
      return content(parser.lexer(markdown));
    } catch {
      // Deeply nested or otherwise unparseable output must remain readable.
      return document.createTextNode(markdown);
    }
  }

  return {render};
})();
