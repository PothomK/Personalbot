'use strict';

const AttachmentUI = (() => {
  const drafts = new Map();
  const maxFile = 8 * 1024 * 1024, maxTotal = 2 * maxFile;
  const textExt = new Set('txt text log md markdown rst csv tsv json jsonl geojson xml yaml yml toml ini cfg conf properties sql py pyi js mjs cjs ts jsx tsx css scss less html htm vue svelte c cc cpp cxx h hh hpp cs fs fsx java kt kts swift go rs rb php lua sh bash zsh fish ps1 psm1 bat cmd r tex cmake gradle proto diff patch env gitignore dockerignore lock'.split(' '));
  const named = new Set(['makefile','dockerfile','license','readme','gemfile','rakefile']);
  const imageExt = new Set(['png','jpg','jpeg','gif','webp']);
  const visionMessage = '当前模型未启用图片输入。请在「模型与偏好」切换到支持图片的模型并勾选「模型支持图片输入」。';
  const suffix = file => file.name.toLowerCase().split('.').pop();
  let topicId, cfg = {}, input, pickerTopic;

  function vision(settings) {
    if (typeof settings?.vision === 'boolean') return settings.vision;
    return settings?.provider === 'OpenAI' && /^gpt-4(?:\.1(?:-mini|-nano)?|o(?:-mini)?)(?:-\d{4}-\d{2}-\d{2})?$/i.test(settings?.model || '');
  }
  function add(topic, chosen) {
    const next = [...(drafts.get(topic) || [])];
    for (const file of chosen) {
      const ext = suffix(file);
      if (!textExt.has(ext) && !imageExt.has(ext) && !named.has(file.name.toLowerCase()) && !['docx','pdf'].includes(ext)) {
        throw Error('暂不支持此附件格式：' + file.name);
      }
      if (file.size > maxFile) throw Error('单个附件最大 8 MiB：' + file.name);
      next.push(file);
    }
    if (next.length > 8 || next.reduce((total, f) => total + f.size, 0) > maxTotal) {
      throw Error('每条消息最多 8 个附件，合计最大 16 MiB。');
    }
    drafts.set(topic, next);
    render(topicId, cfg);
  }
  function attachControls() {
    input = document.createElement('input');
    input.type = 'file'; input.multiple = true; input.hidden = true; input.id = 'attachmentInput';
    input.setAttribute('aria-label','选择附件');
    // Extensionless code files (e.g. Makefile) must also be selectable.
    document.body.append(input);
    input.onchange = () => {
      try { if (pickerTopic === topicId) add(pickerTopic, input.files); }
      catch (error) { notice(error); }
      input.value = '';
    };
    const main = document.querySelector('main');
    main.addEventListener('dragover', ev => {
      if (!ev.dataTransfer.types.includes('Files')) return;
      ev.preventDefault();
      if (!$('composer').hidden) main.classList.add('drop-files');
    });
    main.addEventListener('dragleave', ev => {
      if (!main.contains(ev.relatedTarget)) main.classList.remove('drop-files');
    });
    main.addEventListener('drop', ev => {
      if (!ev.dataTransfer.types.includes('Files')) return;
      ev.preventDefault(); main.classList.remove('drop-files');
      if ($('composer').hidden || $('send').disabled) return;
      try { add(topicId, ev.dataTransfer.files); }
      catch (error) { notice(error); }
    });
  }
  function render(topic, settings) {
    topicId = topic; cfg = settings || {};
    if (!input) attachControls();
    const box = $('pendingFiles'), files = drafts.get(topic) || [];
    box.replaceChildren();
    for (const [index, file] of files.entries()) {
      const chip = element('span', '', 'attachment-chip');
      const remove = document.createElement('button');
      remove.type = 'button'; remove.textContent = '×'; remove.title = '移除 ' + file.name;
      remove.setAttribute('aria-label',remove.title);
      remove.onclick = () => { files.splice(index, 1); render(topic, cfg); };
      chip.append(element('span', file.name), remove);
      box.append(chip);
    }
    if (files.some(f => imageExt.has(suffix(f))) && !vision(cfg)) {
      box.append(element('p', visionMessage, 'attachment-warning'));
    }
  }
  async function prepare(topic, settings) {
    const files = drafts.get(topic) || [];
    if (files.some(f => imageExt.has(suffix(f))) && !vision(settings)) throw Error(visionMessage);
    return Promise.all(files.map(file => new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(Error('读取附件失败：' + file.name));
      reader.onload = () => resolve({name:file.name, data:reader.result.split(',')[1]});
      reader.readAsDataURL(file);
    })));
  }
  async function download(topic, id) {
    const file = await api('download_attachment', {topic,id});
    const bytes = Uint8Array.from(atob(file.data), c => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], {type:'application/octet-stream'}));
    const a = document.createElement('a');
    a.href = url; a.download = file.name; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  function links(chat, turn, topic) {
    if (!turn.attachments?.length) return;
    const list = element('div', '', 'attachment-links');
    for (const file of turn.attachments) {
      const link = button((file.draft===2 ? '下载文件 · ' : file.draft ? '下载修改稿 · ' : '下载副本 · ') + file.name,
                          () => download(topic, file.id), 'attachment-download');
      list.append(link);
      if (file.note) list.append(element('small', file.note));
    }
    chat.append(list);
  }
  return {
    render, prepare, links, vision,
    choose() { pickerTopic = topicId; input.click(); },
    clear(topic) { drafts.delete(topic); if (topic === topicId) render(topic, cfg); },
  };
})();
