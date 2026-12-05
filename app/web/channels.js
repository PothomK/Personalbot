'use strict';
(() => {
  const panel = $('channelPanel');
  const title = kind => kind==='feishu' ? '飞书' : '微信';
  let timer, scan = 0, verification;
  async function refreshChannels() {
    const data = await api('channel_state');
    const accounts = $('channelAccounts');
    accounts.replaceChildren();
    for (const kind of ['feishu','weixin']) {
      accounts.append(element('h3',title(kind)));
      const items = data.accounts.filter(a=>a.kind===kind);
      if (!items.length) accounts.append(element('p','未配置'));
      for (const a of items) {
        accounts.append(element('p',[a.account,a.connection,a.receive,a.send].join(' · ')),
          button(a.enabled?'停用':'启用',async()=>{
            await api('channel_toggle',{instance:a.id,enabled:!a.enabled});
            await refreshChannels();
          }));
      }
    }
    const peers = $('channelPeers');
    peers.replaceChildren();
    if (data.peers.length) peers.append(element('h3','待配对用户'));
    for (const p of data.peers) {
      peers.append(element('p',[title(p.kind),p.sender,p.code].join(' · ')),
        button('核对并批准 '+p.code,async()=>{await api('channel_approve',p);await refreshChannels();}));
    }
    for (const r of data.failed || []) {
      peers.append(button('重试投递 · '+title(r.kind)+' · '+r.mid,async()=>{
        await api('channel_retry',{id:r.id});await refreshChannels();
      }));
    }
  }
  window.openChannelSettings = () => {
    refreshChannels().catch(notice);
    timer = setInterval(()=>refreshChannels().catch(notice),3000);
  };
  function resetScan() {
    scan++;
    $('scanCode').hidden=true;
    $('verifyBox').hidden=true;
    $('verifyValue').value='';
    $('scanStatus').textContent='';
    if (verification) verification('');
  }
  window.closeChannelSettings = () => {
    clearInterval(timer);
    resetScan();
    $('channelSecret').value='';
    refresh(active).catch(notice);
  };
  async function connect(kind) {
    resetScan();
    const generation=scan;
    const current=()=>!panel.hidden && generation===scan;
    const status=$('scanStatus');
    status.textContent='正在获取'+title(kind)+'二维码…';
    try {
      const {matrix,session}=await api('channel_begin',{kind});
      if (!current()) return;
      const canvas=$('scanCode');
      const scale=Math.max(2,Math.floor(248/matrix.length));
      canvas.width=canvas.height=scale*matrix.length;
      const ctx=canvas.getContext('2d');
      ctx.fillStyle='#fff';ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.fillStyle='#000';
      matrix.forEach((row,y)=>row.forEach((on,x)=>{if(on) ctx.fillRect(x*scale,y*scale,scale,scale);}));
      canvas.hidden=false;
      status.textContent='请使用'+title(kind)+'扫码并在手机上确认。';
      let verify='';
      while(current()) {
        await new Promise(resolve=>setTimeout(resolve,3000));
        if (!current()) return;
        const result=await api('channel_poll',{kind,session,verify});
        verify='';
        if (!current()) return;
        if(result.done) {
          resetScan();status.textContent='授权完成，请私聊机器人取得配对码。';
          await refreshChannels();return;
        }
        if(result.challenge) {
          $('verifyBox').hidden=false;
          verify=await new Promise(resolve=>{verification=resolve;});
          verification=null;
          $('verifyBox').hidden=true;
          $('verifyValue').value='';
        }
      }
    } catch(e) {
      if(current()) {resetScan();status.textContent=e.message;}
    }
  }
  $('verifySubmit').onclick=()=>verification?.($('verifyValue').value.trim());
  $('scanFeishu').onclick=()=>connect('feishu');
  $('scanWeixin').onclick=()=>connect('weixin');
  $('channelCredentials').onsubmit=async event=>{
    event.preventDefault();
    try {
      await api('channel_save',{kind:'feishu',account:$('channelApp').value.trim(),secret:$('channelSecret').value});
      $('channelSecret').value='';await refreshChannels();
    } catch(e) {notice(e);}
  };
})();
