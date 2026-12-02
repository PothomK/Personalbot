'use strict';

window.addEventListener('DOMContentLoaded', () => {
  const open = document.getElementById('extensionsOpen');
  open.onclick = () => {
    const topic = state?.topics.find(value => value.id === active);
    if (!topic) return notice('请先打开一个对话。');
    const scope = {topic:topic.id, epoch:topic.epoch};
    window.personalbotApps.open({
      root:topic.root || '',
      request:(action, data = {}) => api('ext_' + action, {...data, ...scope}),
      close:(prompt, destination) => {
        window.dispatchEvent(new Event('personalbot-extensions-changed'));
        if (active !== topic.id) return;
        if (destination === 'workspace') document.getElementById('chooseWorkspace').click();
        else if (destination === 'terminal') document.getElementById('settings').click();
        else if (prompt) {
          const question = document.getElementById('question');
          question.value = question.value.trim() ? question.value + '\n' + prompt : prompt;
          question.dispatchEvent(new Event('input', {bubbles:true}));
          question.focus();
        } else open.focus();
      }
    });
  };
});
