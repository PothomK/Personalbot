'use strict';
(() => {
  const panel = $('channelPanel');
  let timer, scan = 0, verification;
  async function refreshChannels() {
    const data = await api('channel_state');
    const accounts = $('channelAccounts');
    accounts.replaceChildren();
    accounts.append(element('h3','微信'));
    if (!data.accounts.length) accounts.append(element('p','未配置'));
    for (const a of data.accounts) {
      accounts.append(element('p',[a.account,a.connection,a.receive,a.send].join(' · ')),
        button(a.enabled?'停用':'启用',async()=>{
          await api('channel_toggle',{instance:a.id,enabled:!a.enabled});
          await refreshChannels();
        }));
    }
    const peers = $('channelPeers');
    peers.replaceChildren();
    if (data.peers.length) peers.append(element('h3','待配对用户'));
    for (const p of data.peers) {
      peers.append(element('p',['微信',p.sender,p.code].join(' · ')),
        button('核对并批准 '+p.code,async()=>{await api('channel_approve',p);await refreshChannels();}));
    }
    for (const p of data.paired) {
      peers.append(element('p',p.sender+' · '+(p.is_self?'本人微信':'独立记忆')));
      if (!p.is_self) peers.append(button('确认为本人微信',async()=>{
        if (confirm('允许 '+p.sender+' 使用本机用户的记忆？')) {
          await api('channel_self',p); await refreshChannels();
        }
      }));
    }
    for (const r of data.failed || []) {
      peers.append(button((r.delivery==='uncertain'?'送达未确认 · 可能重复，仍要重发':'投递失败 · 重发')+' · 微信 · '+r.mid,async()=>{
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
    refresh(active).catch(notice);
  };
  async function connect() {
    resetScan();
    const generation=scan;
    const current=()=>!panel.hidden && generation===scan;
    const status=$('scanStatus');
    status.textContent='正在获取微信二维码…';
    try {
      const {matrix,session}=await api('channel_begin',{kind:'weixin'});
      if (!current()) return;
      const canvas=$('scanCode');
      const scale=Math.max(2,Math.floor(248/matrix.length));
      canvas.width=canvas.height=scale*matrix.length;
      const ctx=canvas.getContext('2d');
      ctx.fillStyle='#fff';ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.fillStyle='#000';
      matrix.forEach((row,y)=>row.forEach((on,x)=>{if(on) ctx.fillRect(x*scale,y*scale,scale,scale);}));
      canvas.hidden=false;
      status.textContent='请使用微信扫码并在手机上确认。';
      let verify='';
      while(current()) {
        await new Promise(resolve=>setTimeout(resolve,3000));
        if (!current()) return;
        const result=await api('channel_poll',{kind:'weixin',session,verify});
        verify='';
        if (!current()) return;
        if(result.done) {
          resetScan();status.textContent='已保存账号授权。连接状态显示「已连接」后，请私聊机器人取得配对码。';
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
  $('scanWeixin').onclick=connect;
})();
