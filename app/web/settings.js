'use strict';

const settingsButtons = [...document.querySelectorAll('.settings-nav [data-panel]')];
const chatSurfaces = document.querySelectorAll('body > nav, body > main, body > aside');
let settingsSection = null;
let rememberedSection = null;
let rememberWrite = Promise.resolve();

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
