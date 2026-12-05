'use strict';
(() => {
  const dialog = $('skillsDialog'), preview = $('skillPreview'), status = $('skillFeedback');
  let view = 0;
  function currentTopic() { return state.topics.find(t=>t.id===active); }
  async function library() {
    const t = currentTopic(), items = await api('skills_list',{topic:t.id});
    $('skillsScope').textContent = t.root || '选择工作区后可启用技能。';
    $('skillLibrary').replaceChildren(...items.map(item=>{
      const row = element('div','');
      row.append(element('span','$'+item.name+' · '+item.source));
      if (t.root && !t.archived) row.append(button(item.enabled?'在此工作区停用':'在此工作区启用',async()=>{
        await api('skills_enable',{topic:t.id,epoch:t.epoch,name:item.name,enabled:!item.enabled});
        await library();
      }));
      return row;
    }));
    if (!items.length) $('skillLibrary').textContent = '尚未安装技能。';
  }
  $('skillsOpen').onclick = () => {
    preview.hidden=true;
    status.textContent='';
    dialog.showModal();
    library().catch(notice);
  };
  dialog.addEventListener('close',()=>{view++});
  function showPreview(p) {
    preview.replaceChildren(element('h3','核对安装内容'),element('p',p.source));
    for (const item of p.skills) {
      preview.append(element('h4','$'+item.name),element('pre',item.body),
        element('p',item.files.length+' 个文件'),element('pre',item.files.join('\n')));
    }
    if (Object.keys(p.servers).length) preview.append(element('h4','随附 MCP 服务'),element('pre',JSON.stringify(p.servers,null,2)));
    if (p.service_files?.length) preview.append(element('h4','本地 MCP 服务文件'),
      element('p','服务从插件副本目录启动。项目副本位于沙盒内 C:/work，可通过 PERSONALBOT_WORKSPACE 访问。'),
      element('pre',p.service_files.join('\n')));
    preview.append(button('确认安装',async()=>{
      await api('skills_install',{token:p.token});
      preview.hidden=true;
      status.textContent='安装成功。可在当前工作区启用技能，在「MCP 与 CLI 工具」测试服务并逐项授权。';
      await library();
    },'primary'));
    preview.hidden=false;
    preview.scrollIntoView({block:'nearest'});
  }
  async function loadPreview(action,args) {
    const id=++view;
    status.textContent='正在读取安装内容…'; preview.hidden=true;
    try {
      const p=await api(action,args);
      if (id===view) {status.textContent='';showPreview(p);}
    } catch(err) { if(id===view) status.textContent=err.message; }
  }
  form('skillSearchForm',async()=>{
    const id=++view, box=$('skillResults');
    preview.hidden=true; box.replaceChildren(); status.textContent='正在搜索…';
    try {
      const items=await api('skills_search',{query:$('skillSearch').value});
      if(id!==view) return;
      box.replaceChildren(...items.map(item=>{
        const row=element('div','');
        row.append(element('span',item.name+' · '+item.repo),button('预览安装',()=>loadPreview('skills_online_preview',item)));
        return row;
      }));
      status.textContent=items.length?'':'没有找到匹配的技能。';
    } catch(err) { if(id===view) status.textContent=err.message; }
  });
  function encoded(file) {
    return new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(',')[1]);
      reader.onerror=()=>reject(Error('无法读取所选文件。'));
      reader.readAsDataURL(file);
    });
  }
  form('skillCreate',async()=>loadPreview('skills_preview',{name:$('skillName').value,files:[{path:'SKILL.md',data:await encoded(new Blob([$('skillBody').value]))}]}));
  async function importFiles(input,folder) {
    const list=Array.from(input.files);
    input.value='';
    if (!list.length) return;
    if (list.length>256 || list.reduce((sum,f)=>sum+f.size,0)>8*1024*1024) throw Error('请选择 8 MiB、256 个文件以内的技能或插件。');
    if (!folder && list[0].name.toLowerCase().endsWith('.zip')) {
      return loadPreview('skills_preview',{archive:await encoded(list[0]),name:$('skillImportName').value.trim()});
    }
    const files=await Promise.all(list.map(async f=>({
      path:folder?f.webkitRelativePath.split('/').slice(1).join('/'):'SKILL.md',data:await encoded(f)
    })));
    await loadPreview('skills_preview',{files,name:$('skillImportName').value.trim()});
  }
  $('skillUpload').onchange=e=>importFiles(e.target,false).catch(notice);
  $('skillFolder').onchange=e=>importFiles(e.target,true).catch(notice);
})();

