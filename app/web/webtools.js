'use strict';
(() => {
  const dialog = document.createElement('dialog');
  dialog.id = 'webToolsDialog';
  dialog.setAttribute('aria-labelledby', 'webToolsTitle');
  dialog.innerHTML = `
    <header><h2 id="webToolsTitle">网页搜索与阅读</h2><button type="button" id="closeWebTools">关闭</button></header>
    <form id="webSettings">
      <label class="vision"><input type="checkbox" id="webEnabled">启用公开网页工具</label>
      <label>搜索服务商<select id="webProvider"><option value="bing">Bing RSS（免密钥）</option><option value="brave">Brave Search</option></select></label>
      <div id="webBraveFields"><label>Brave Search 密钥<input id="webBraveKey" type="password" autocomplete="new-password"></label>
        <label class="vision"><input id="webBraveForget" type="checkbox">删除已保存的 Brave 密钥</label></div>
      <div class="actions"><button class="primary">保存网页配置</button></div>
    </form>
    <form id="webSearchForm"><label>测试搜索词<input id="webQuery" value="Python unittest documentation" required></label>
      <button>保存并测试搜索</button></form>
    <form id="webReadForm"><label>测试正文 URL<input id="webUrl" type="url" placeholder="https://docs.python.org/3/library/unittest.html" required></label>
      <button>保存并测试本机正文提取</button></form>
    <div id="webReport" aria-live="polite"></div>`;
  document.body.append(dialog);

  function showFields() {
    $('webBraveFields').hidden = $('webProvider').value !== 'brave';
  }
  function populate(cfg) {
    $('webEnabled').checked = cfg.enabled;
    $('webProvider').value = cfg.provider;
    $('webBraveKey').value = '';
    $('webBraveKey').placeholder = cfg.brave_saved ? '••••••••（留空沿用）' : '尚未保存';
    $('webBraveForget').checked = false;
    $('webBraveForget').disabled = !cfg.brave_saved;
    showFields();
  }
  function renderSources(box, ev) {
    const result = ev.web;
    if (!result) return;
    const block = element('section', '', 'web-sources');
    const kind = {body:'已读取正文', snippet:'仅取得搜索摘要', image:'已获取图片'}[result.kind];
    block.append(element('strong', kind || '网页来源'));
    if (result.query) block.append(element('p', '搜索词 · '+result.query));
    for (const source of result.sources) {
      const details = document.createElement('details');
      details.append(element('summary', source.title || source.url));
      let link = element('span', source.url);
      try {
        const url = new URL(source.url);
        if (['http:','https:'].includes(url.protocol) && !source.url.includes('[已隐藏') && !url.username && !url.password) {
          link = element('a', source.url);
          link.href = url.href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
      } catch (_) { /* Redacted URLs are displayed as text. */ }
      const position = source.start ? ' · 从第 '+(source.start+1)+' 个字符起' : '';
      details.append(link, element('div', source.method+position), element('pre', source.excerpt));
      block.append(details);
    }
    if (result.fallback) block.append(element('p', '使用本机提取 · '+result.fallback));
    if (result.truncated) block.append(element('small','此处显示部分正文。'));
    box.append(block);
  }
  window.renderWebSources = renderSources;
  const open = button('网页工具', async () => {
    const cfg = await api('web_config');
    populate(cfg);
    $('webReport').replaceChildren();
    dialog.showModal();
  });
  open.id = 'openWebTools';
  $('quit').before(open);
  $('closeWebTools').onclick = () => dialog.close();
  $('webProvider').onchange = showFields;

  async function submit(action) {
    const report = $('webReport');
    const enabled = $('webEnabled').checked;
    if (action && !enabled) {
      report.textContent = '请先勾选「启用公开网页工具」。';
      return;
    }
    const args = {enabled, provider:$('webProvider').value};
    if (args.provider === 'brave') {
      args.brave_key = $('webBraveKey').value;
      args.brave_forget = $('webBraveForget').checked;
    }
    const request = {query:$('webQuery').value.trim(), url:$('webUrl').value.trim()};
    const controls = dialog.querySelectorAll('form input,form select,form button');
    controls.forEach(c=>c.disabled=true);
    report.textContent = action ? '正在连接公开服务…' : '正在保存…';
    let cfg;
    try {
      cfg = await api('web_save', args);
      report.replaceChildren();
      if (action) renderSources(report, {web:await api(action, request)});
      else report.textContent = '网页配置已保存。';
    } catch (err) {
      report.textContent = err.message;
    } finally {
      controls.forEach(c=>c.disabled=false);
      if (cfg) populate(cfg);
    }
  }
  for (const [id, action] of [['webSettings',null], ['webReadForm','web_test_read'], ['webSearchForm','web_test_search']]) {
    $(id).onsubmit = event => { event.preventDefault(); submit(action); };
  }
})();
