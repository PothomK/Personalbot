'use strict';
window.operations = (() => {
  const cards = new Map();
  const labels = {running:'执行中', done:'已完成', error:'已停止', approval:'等待审批'};
  const names = {edit_files:'编辑文件', run_terminal:'临时终端', read_file:'读文件',
    list_directory:'列出目录', search_text:'搜索文本', read_attachment:'阅读附件',
    list_attachments:'查看附件清单', save_attachment_draft:'生成附件修改稿', create_chat_file:'创建对话文件'};

  function changeView(change, checkbox) {
    const item = element('div', '', 'file-difference');
    const label = element(checkbox ? 'label' : 'p', '');
    if (checkbox) label.append(checkbox);
    label.append(document.createTextNode(change.action + ' · ' + change.path));
    item.append(label, element('pre', change.diff));
    return item;
  }

  function approvalCard(card, topic) {
    if (cards.has(card.id)) return cards.get(card.id);
    const box = element('section', '', 'approval-card');
    const title = {chat_files:'允许将文件保存到此话题？', edit:'批准后修改工作区文件', writeback:'选择要写回工作区的文件', network:'允许本次终端命令联网', public_query:'允许发送以下内容到网页服务', mcp:'允许本次 MCP 工具调用'};
    box.append(element('h3', title[card.kind]), element('p', card.root, 'approval-path'));
    if (card.command) box.append(element('pre', card.command), element('p', card.purpose));
    if (card.kind === 'network') box.append(element('p', '仅限这次命令及其子进程。下一次命令默认断网。'));
    const selections = [];
    for (const change of card.changes) {
      let checkbox;
      if (card.kind === 'writeback') {
        checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = true;
        selections.push([checkbox, change.path]);
      }
      box.append(changeView(change, checkbox));
    }
    async function decide(allow) {
      const paths = card.kind === 'writeback' ? selections.filter(([b])=>b.checked).map(([,p])=>p)
        : card.changes.map(c=>c.path);
      const buttons = box.querySelectorAll('button');
      buttons.forEach(b=>b.disabled=true);
      try {
        await api('approval', {topic, id:card.id, allow, paths});
        box.replaceChildren(element('p', allow ? '已提交本次批准' : '已拒绝'));
        await refresh(active);
      } catch (err) {
        buttons.forEach(b=>b.disabled=false);
        throw err;
      }
    }
    const actions = element('div','','approval-actions');
    actions.append(button(card.kind === 'writeback' ? '批准所选写回' : '仅批准本次', ()=>decide(true)),
                   button('拒绝', ()=>decide(false)));
    box.append(actions);
    cards.set(card.id, box);
    if (cards.size > 32) cards.delete(cards.keys().next().value);
    return box;
  }

  function render(ev,turn,chat) {
    const row = element('div', '', 'tool operation');
    row.append(element('span', [labels[ev.status] || ev.status,names[ev.tool] || ev.tool,ev.path,ev.detail].filter(Boolean).join(' · ')));
    if (ev.command) row.append(element('pre',ev.command));
    if (ev.mcp_source) {
      const trace = document.createElement('details');
      trace.append(element('summary','MCP 来源与返回内容'),element('p',ev.mcp_source));
      if (ev.mcp_result) trace.append(element('pre',ev.mcp_result));
      row.append(trace);
    }
    if (ev.exit_code !== undefined) row.append(element('p','退出代码 '+ev.exit_code));
    if (ev.output !== undefined) row.append(element('pre',ev.output || '（无输出）'));
    if (window.terminalControls && (ev.tool==='run_terminal' || ev.run_id || ev.artifact_id)) window.terminalControls(row,ev,turn);
    if (ev.changes?.length) {
      const details = document.createElement('details');
      details.append(element('summary','查看 '+ev.changes.length+' 项文件差异'));
      details.append(...ev.changes.map(c=>changeView(c)));
      row.append(details);
    }
    if (ev.card && turn.status==='running') row.append(approvalCard(ev.card, turn.topic));
    chat.append(row);
  }
  return {render};
})();
