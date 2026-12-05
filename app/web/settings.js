'use strict';

const settingsButtons = [...document.querySelectorAll('.settings-nav [data-panel]')];
const chatSurfaces = document.querySelectorAll('body > nav, body > main, body > aside');
let settingsSection = null;
let rememberedSection = null;
let rememberWrite = Promise.resolve();

function renderArchivedChats() {
  const archived=state.topics.filter(t=>t.archived);
  const list=$('archivedChats');
  if (!archived.length) {
    list.replaceChildren(element('p','暂无已归档对话。'));
    return;
  }
  list.replaceChildren(...archived.map(t=>{
    const row=element('div','','archived-chat');
    const info=element('div','');
    info.append(element('strong',t.title),element('small',t.root ? workspaceName(t.root)+' · '+t.root : '独立对话'));
    row.append(info,button('恢复',async()=>{await archive(t); notice('对话已恢复');}),
      button('删除',async()=>openDelete(t)));
    return row;
  }));
}

function leaveSettingsSection() {
  if (!settingsSection) return;
  $(settingsSection).hidden = true;
  if (settingsSection === 'channelPanel') closeChannelSettings();
  if (settingsSection === 'plugins') {
    personalbotApps.unmount();
    window.dispatchEvent(new Event('personalbot-extensions-changed'));
  }
  if (settingsSection === 'config') $('key').value = '';
  if (settingsSection === 'webToolsDialog') $('webBraveKey').value = '';
}

function showSettings(section) {
  if (!state) return;
  if (!section) {
    section = rememberedSection || state.settings_section;
  }
  const selected = settingsButtons.find(button => button.dataset.panel === section) || settingsButtons[0];
  const panel = selected.dataset.panel;
  if (panel !== settingsSection) {
    leaveSettingsSection();
    settingsSection = panel;
    for (const button of settingsButtons) {
      if (button === selected) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
    $(panel).hidden = false;
    const label = selected.lastChild.textContent;
    $('settingsCrumb').textContent = label;
    $('settingsHeading').textContent = label;
    if (panel === 'config' && $('configForm').ariaBusy !== 'true') loadModelSettings();
    if (panel === 'preferences') renderPrefs();
    if (panel === 'archivedChats') renderArchivedChats();
    if (panel === 'webToolsDialog') loadWebSettings().catch(notice);
    if (panel === 'channelPanel') openChannelSettings();
    if (panel === 'plugins') openPluginSettings();
    if (panel === 'localPanel') renderTerminalStatus();
    if (rememberedSection !== panel) {
      rememberedSection = panel;
      rememberWrite = rememberWrite.then(() => api('settings_section', {section:panel})).catch(notice);
    }
  }
  chatSurfaces.forEach(node => node.inert = true);
  const page = $('settingsPage');
  page.hidden = false;
  page.classList.remove('show-categories');
  page.querySelector('.settings-content').scrollTop = 0;
  $('settingsHeading').focus({preventScroll:true});
}

function closeSettings() {
  leaveSettingsSection();
  settingsSection = null;
  $('settingsPage').hidden = true;
  chatSurfaces.forEach(node => node.inert = false);
  const gear = $('openSettingsMenu');
  (gear.getClientRects().length ? gear : $('openTopicNav')).focus({preventScroll:true});
}

for (const button of settingsButtons) button.onclick = () => showSettings(button.dataset.panel);
$('openSettingsMenu').onclick = () => showSettings();
$('settingsBack').onclick = closeSettings;
$('settingsCategories').onclick = () => {
  $('settingsPage').classList.add('show-categories');
  document.querySelector('.settings-nav [aria-current]').focus();
};
$('settingsPage').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('[role="dialog"][data-state="open"]')) {
    event.preventDefault();
    closeSettings();
  }
});
refresh().then(() => { if (state && !state.settings.model) showSettings('config'); }).catch(notice);
