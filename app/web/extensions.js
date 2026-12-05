'use strict';

function openPluginSettings() {
  const topic = state?.topics.find(value => value.id === active);
  if (!topic) return notice('请先打开一个对话。');
  const scope = {topic:topic.id, epoch:topic.epoch};
  window.personalbotApps.open({
    root:topic.root || '',
    request:(action, data = {}) => api(action.startsWith('skills_') ? action : 'ext_' + action, {...data, ...scope}),
    close:(prompt, destination) => {
      if (destination === 'terminal') return showSettings('localPanel');
      closeSettings();
      if (active !== topic.id) return;
      if (destination === 'workspace') $('chooseWorkspace').click();
      else if (prompt) {
        const question = $('question');
        question.value = question.value.trim() ? question.value + '\n' + prompt : prompt;
        question.dispatchEvent(new Event('input', {bubbles:true}));
        question.focus();
      }
    }
  });
}
