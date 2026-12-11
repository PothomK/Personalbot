'use strict';

(() => {
  const retryKey='personalbot-startup-retry';
  let failed=false;
  function checkResource(event) {
    const target=event.target;
    if (target instanceof HTMLScriptElement || target instanceof HTMLLinkElement && target.rel==='stylesheet' ||
        event instanceof ErrorEvent && event.filename.startsWith(location.origin+'/')) failed=true;
  }
  window.addEventListener('error',checkResource,true);
  document.addEventListener('DOMContentLoaded',async()=>{
    window.removeEventListener('error',checkResource,true);
    if (!failed) {
      try { sessionStorage.removeItem(retryKey); } catch {}
      return;
    }
    document.body.inert=true;
    try {
      if (typeof browserSession!=='undefined') await browserSession;
      if (!sessionStorage.getItem(retryKey)) {
        sessionStorage.setItem(retryKey,'1');
        location.reload();
        return;
      }
    } catch {
      if (document.getElementById('browserLogin')?.open) return;
    }
    const dialog=document.getElementById('startupError');
    dialog.oncancel=event=>event.preventDefault();
    dialog.querySelector('button').onclick=()=>location.reload();
    dialog.showModal();
  },{once:true});
})();
