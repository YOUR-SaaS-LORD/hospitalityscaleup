/* HospitalityScaleUp offline order outbox (IndexedDB). */
(()=>{
 'use strict';
 const DB='hospitalityscaleup-offline',STORE='orders',VERSION=1;
 const openDB=()=>new Promise((resolve,reject)=>{
  const req=indexedDB.open(DB,VERSION);
  req.onupgradeneeded=()=>{if(!req.result.objectStoreNames.contains(STORE))req.result.createObjectStore(STORE,{keyPath:'id'})};
  req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);
 });
 const transaction=(mode,fn)=>openDB().then(db=>new Promise((resolve,reject)=>{
  const tx=db.transaction(STORE,mode);let result;
  try{result=fn(tx.objectStore(STORE))}catch(e){db.close();reject(e);return}
  tx.oncomplete=()=>{db.close();resolve(result)};
  tx.onerror=()=>{db.close();reject(tx.error)};
  tx.onabort=()=>{db.close();reject(tx.error)};
 }));
 const put=x=>transaction('readwrite',s=>s.put(x));
 const del=id=>transaction('readwrite',s=>s.delete(id));
 const getAll=()=>openDB().then(db=>new Promise((resolve,reject)=>{
  const tx=db.transaction(STORE,'readonly'),r=tx.objectStore(STORE).getAll();
  r.onsuccess=()=>resolve(r.result||[]);r.onerror=()=>reject(r.error);
  tx.oncomplete=()=>db.close();tx.onerror=()=>{db.close();reject(tx.error)};
 }));
 const scope=()=>window.HS_OFFLINE_SCOPE||'';
 const message=(txt)=>{let el=document.getElementById('hs-offline-status');if(!el){el=document.createElement('div');el.id='hs-offline-status';el.setAttribute('role','status');el.setAttribute('aria-live','polite');el.style.cssText='position:sticky;top:0;z-index:99999;padding:10px 14px;background:#fff3cd;color:#664d03;text-align:center;font-weight:600';document.body.prepend(el)}el.textContent=txt};
 async function sync(){
  if(!navigator.onLine||!scope())return;
  let items;try{items=await getAll()}catch(_){message('Offline storage is unavailable on this device.');return}
  for(const item of items.filter(x=>x.scope===scope())){
   try{
    const body=new FormData();item.entries.forEach(([k,v])=>body.append(k,v));
    const response=await fetch(item.url,{method:'POST',body,credentials:'same-origin',headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'}});
    if(response.url.includes('/gateway')||response.url.includes('/login')){message('Please sign in again to synchronize your saved order.');return}
    const data=await response.json().catch(()=>null);
    if(!response.ok||!data||data.success!==true){message('A saved order needs attention: '+((data&&data.error)||'The server could not accept it. Your saved order remains on this device.'));return}
    await del(item.id);
    message(data.duplicate?'Previously synchronized order confirmed.':'Your saved offline order has synchronized successfully.');
   }catch(_){message('Offline order saved on this device. It will synchronize when internet returns.');return}
  }
  const remaining=(await getAll().catch(()=>[])).filter(x=>x.scope===scope()).length;
  if(!remaining)message('All saved orders are synchronized.');
 }
 async function registerBackgroundSync(){try{const reg=await navigator.serviceWorker.ready;if(reg.sync)await reg.sync.register('hospitality-orders')}catch(_){}}
 async function queueForm(form){
  const tenant=form.querySelector('[name="tenant_id"]')?.value||new URL(form.action,location.href).pathname.split('/').filter(Boolean).pop();
  const id=crypto.randomUUID?crypto.randomUUID():Date.now()+'-'+Math.random().toString(16).slice(2);
  const body=new FormData(form);body.set('tenant_id',tenant);body.set('_offline_event_id',id);
  const entries=Array.from(body.entries());
  if(entries.some(x=>typeof x[1]!=='string')){message('This order contains an attachment and must be submitted while online.');return false}
  if(!scope())throw new Error('Business workspace is not identified.');
  await put({id,scope:scope(),url:form.action||('/place_order/'+encodeURIComponent(tenant)),entries,createdAt:new Date().toISOString()});
  message('Order saved on this device only. It has NOT reached the business. It will synchronize when internet returns.');
  form.reset();
  if(window.HS_CLEAR_CART)window.HS_CLEAR_CART();
  registerBackgroundSync();
  return true;
 }
 document.addEventListener('submit',async event=>{
  const form=event.target;if(!form||form.id!=='orderForm'||navigator.onLine)return;
  event.preventDefault();event.stopImmediatePropagation();
  try{
   if(window.HospitalityLocalHub && window.HospitalityLocalHub.isPaired()){
    try{
     const accepted=await window.HospitalityLocalHub.submitForm(form);
     if(accepted){
      message('Order received by the business Local Hub. Departments on the business network can see it now; cloud confirmation will follow when internet returns.');
      form.reset();if(window.HS_CLEAR_CART)window.HS_CLEAR_CART();return;
     }
    }catch(hubError){message('Local Hub unavailable. Saving this order on this device until a connection is available.');}
   }
   await queueForm(form);
  }catch(e){message('Could not save order offline: '+e.message+' Your entries have been kept.')}
 },true);
 window.addEventListener('online',sync);
 document.addEventListener('DOMContentLoaded',()=>{
  if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').then(registerBackgroundSync).catch(()=>message('Offline page support could not start.'));
  if(navigator.storage&&navigator.storage.persist)navigator.storage.persist().catch(()=>{});
  if(navigator.onLine)sync();
 });
 if('serviceWorker'in navigator)navigator.serviceWorker.addEventListener('message',e=>{if(e.data&&e.data.type==='HS_OFFLINE_SYNC')sync()});
 window.HospitalityOffline={sync,queueForm};

 // Cross-platform PWA installation and safe, user-controlled updates.
 let installPrompt = null;
 function pwaButton(label, action) {
  let button = document.getElementById('hs-pwa-action');
  if (!button) {
   button = document.createElement('button');
   button.id = 'hs-pwa-action';
   button.type = 'button';
   button.style.cssText = 'position:fixed;right:14px;bottom:14px;z-index:100001;padding:12px 16px;border:0;border-radius:999px;background:#123b35;color:#fff;font-weight:700;box-shadow:0 5px 18px #0003;cursor:pointer';
   document.body.appendChild(button);
  }
  if (button.dataset.sidebarInstall === '1') {
   button.title = label;
   button.setAttribute('aria-label', label);
  } else {
   button.textContent = label;
  }
  button.onclick = action;
  button.hidden = false;
 }
 function isInstalledPWA() {
  return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
 }
 // Keep the sidebar control useful even in browsers without an automatic install prompt.
 const sidebarInstallButton = document.getElementById('hs-pwa-action');
 if (sidebarInstallButton && !isInstalledPWA()) {
  sidebarInstallButton.onclick = () => message('Use your browser menu and choose Install App or Add to Home Screen.');
 }
 const tenantManifestLink = document.querySelector('link[rel="manifest"]');
 const appleAppTitle = document.querySelector('meta[name="apple-mobile-web-app-title"]');
 if (tenantManifestLink && appleAppTitle) {
  fetch(tenantManifestLink.href, {cache: 'no-store'})
   .then(response => response.ok ? response.json() : null)
   .then(manifest => {
    if (manifest && (manifest.short_name || manifest.name)) {
     appleAppTitle.content = manifest.short_name || manifest.name;
    }
   }).catch(() => {});
 }
 window.addEventListener('beforeinstallprompt', event => {
  event.preventDefault();
  installPrompt = event;
  if (!isInstalledPWA()) pwaButton('Install App', async () => {
   if (!installPrompt) { message('Use your browser menu and choose Install App or Add to Home Screen.'); return; }
   installPrompt.prompt();
   await installPrompt.userChoice;
   installPrompt = null;
   const button = document.getElementById('hs-pwa-action');
   if (button) button.hidden = true;
  });
 });
 window.addEventListener('appinstalled', () => {
  installPrompt = null;
  const button = document.getElementById('hs-pwa-action');
  if (button) button.hidden = true;
  message('This business app is installed on this device.');
 });
 if (!isInstalledPWA() && /iPad|iPhone|iPod/.test(navigator.userAgent)) {
  document.addEventListener('DOMContentLoaded', () => pwaButton('How to install', () => {
   message('Tap the Share button in Safari, then choose “Add to Home Screen”.');
  }));
 }
 if ('serviceWorker' in navigator) {
  const hadControllerAtPageLoad = !!navigator.serviceWorker.controller;
  let updateNoticeShown = false;
  navigator.serviceWorker.addEventListener('controllerchange', () => {
   if (!hadControllerAtPageLoad || updateNoticeShown) return;
   updateNoticeShown = true;
   pwaButton('Update ready — Reload', () => location.reload());
  });
 }

})();
