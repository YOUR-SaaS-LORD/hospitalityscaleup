/* HospitalityScaleUp offline order outbox (IndexedDB). */
(()=>{
 'use strict';
 const DB='hospitalityscaleup-offline',STORE='orders',MGMT_STORE='management_actions',VERSION=2;
 const openDB=()=>new Promise((resolve,reject)=>{
  const req=indexedDB.open(DB,VERSION);
  req.onupgradeneeded=()=>{if(!req.result.objectStoreNames.contains(STORE))req.result.createObjectStore(STORE,{keyPath:'id'});if(!req.result.objectStoreNames.contains(MGMT_STORE))req.result.createObjectStore(MGMT_STORE,{keyPath:'id'})};
  req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);
 });
 const transaction=(mode,fn,store=STORE)=>openDB().then(db=>new Promise((resolve,reject)=>{
  const tx=db.transaction(store,mode);let result;
  try{result=fn(tx.objectStore(store))}catch(e){db.close();reject(e);return}
  tx.oncomplete=()=>{db.close();resolve(result)};
  tx.onerror=()=>{db.close();reject(tx.error)};
  tx.onabort=()=>{db.close();reject(tx.error)};
 }));
 const put=x=>transaction('readwrite',s=>s.put(x));
 const del=id=>transaction('readwrite',s=>s.delete(id));
 const putManagement=x=>transaction('readwrite',s=>s.put(x),MGMT_STORE);
 const getManagement=()=>openDB().then(db=>new Promise((resolve,reject)=>{const tx=db.transaction(MGMT_STORE,'readonly'),r=tx.objectStore(MGMT_STORE).getAll();r.onsuccess=()=>resolve(r.result||[]);r.onerror=()=>reject(r.error);tx.oncomplete=()=>db.close();tx.onerror=()=>{db.close();reject(tx.error)}}));
 const delManagement=id=>transaction('readwrite',s=>s.delete(id),MGMT_STORE);
 const getAll=()=>openDB().then(db=>new Promise((resolve,reject)=>{
  const tx=db.transaction(STORE,'readonly'),r=tx.objectStore(STORE).getAll();
  r.onsuccess=()=>resolve(r.result||[]);r.onerror=()=>reject(r.error);
  tx.oncomplete=()=>db.close();tx.onerror=()=>{db.close();reject(tx.error)};
 }));
 const scope=()=>window.HS_OFFLINE_SCOPE||(function(){try{return sessionStorage.getItem('HS_OFFLINE_SCOPE')||''}catch(_){return ''}})();
 let messageTimer=null;
 const planFeatures=window.HS_PLAN_FEATURES||{};
 const offlineAllowed=planFeatures.offline_mode===true;
 const desktopAllowed=true; // PWA installation is available to every workspace; not a subscription feature.
 const publishOfflineEntitlement=registration=>{const worker=registration&&(registration.active||registration.waiting||registration.installing);if(worker){worker.postMessage({type:'HS_OFFLINE_ENTITLEMENT',enabled:offlineAllowed});worker.postMessage({type:'HS_OFFLINE_CONTEXT',scope:scope()});}};
 const message=(txt,timeout=6000)=>{let el=document.getElementById('hs-offline-status');if(!el){el=document.createElement('div');el.id='hs-offline-status';el.setAttribute('role','status');el.setAttribute('aria-live','polite');el.style.cssText='position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:99999;max-width:calc(100% - 24px);padding:12px 18px;border-radius:12px;background:#e8f8ef;color:#14532d;text-align:center;font-weight:600;box-shadow:0 8px 28px rgba(0,0,0,.16)';document.body.append(el)}el.textContent=txt;el.hidden=false;if(messageTimer)clearTimeout(messageTimer);messageTimer=setTimeout(()=>{el.hidden=true;},timeout)};
 const isManagementDashboard=()=>/^\/(?:admin|department)\/[^/]+\/dashboard\/?$/.test(location.pathname);
 const isSafeManagementAction=url=>url.origin===location.origin&&!/\/(?:login|logout)(?:\/|$)/i.test(url.pathname);
 async function queueManagementForm(form){
  const url=new URL(form.action||location.href,location.href);
  if(String(form.method||'post').toLowerCase()!=='post'||!isSafeManagementAction(url))return false;
  const entries=Array.from(new FormData(form).entries());
  if(!scope())throw new Error('Business workspace is not identified.');
  const id=crypto.randomUUID?crypto.randomUUID():Date.now()+'-'+Math.random().toString(16).slice(2);
  entries.push(['_hs_offline_event_id',id]);
  await putManagement({id,scope:scope(),url:url.href,entries,createdAt:new Date().toISOString()});
  return true;
 }
 async function queueDepartmentFetch(input,init){
  const url=new URL(typeof input==='string'?input:input.url,location.href);
  const method=String((init&&init.method)||(typeof input!=='string'&&input.method)||'GET').toUpperCase();
  if(navigator.onLine||!/^\/(?:department|admin)\/[^/]+(?:\/|$)/.test(location.pathname)||method!=='POST'||url.origin!==location.origin||/\/(?:login|logout)(?:\/|$)/i.test(url.pathname))return null;
  const id=crypto.randomUUID?crypto.randomUUID():Date.now()+'-'+Math.random().toString(16).slice(2);
  const headers=new Headers((init&&init.headers)||(typeof input!=='string'&&input.headers)||{});
  let body=init&&Object.prototype.hasOwnProperty.call(init,'body')?init.body:null;
  if(body===null&&typeof Request!=='undefined'&&input instanceof Request&&method!=='GET'){
   try{body=await input.clone().formData()}catch(_){try{body=await input.clone().text()}catch(__){}}
  }
  let bodyType='empty',payload=null,entries=null;
  if(body instanceof FormData||body instanceof URLSearchParams){bodyType='form';entries=Array.from(body.entries());entries.push(['_hs_offline_event_id',id]);}
  else if(typeof body==='string'){
   if((headers.get('content-type')||'').toLowerCase().includes('application/json')){bodyType='json';try{payload=JSON.parse(body)}catch(_){payload={raw_body:body}};if(payload&&typeof payload==='object'&&!Array.isArray(payload))payload._hs_offline_event_id=id;}
   else{bodyType='text';payload=body;}
  }else if(body instanceof Blob){bodyType='blob';payload=body;}
  else if(body!==null&&body!==undefined){bodyType='text';payload=String(body);}
  if(!scope())throw new Error('Business workspace is not identified.');
  await putManagement({id,scope:scope(),url:url.href,fetchRequest:true,method,bodyType,payload,entries,headers:Array.from(headers.entries()).filter(([k])=>!['cookie','authorization','content-length'].includes(k.toLowerCase())),createdAt:new Date().toISOString()});
  return new Response(JSON.stringify({success:true,offline_queued:true,message:'Saved on this device; pending synchronization.'}),{status:202,headers:{'Content-Type':'application/json'}});
 }
 const nativeFetch=window.fetch.bind(window);
 window.fetch=async function(input,init){
  try{const queued=await queueDepartmentFetch(input,init);if(queued)return queued}catch(error){message('Could not save this department action offline: '+(error.message||'storage error'));throw error}
  return nativeFetch(input,init);
 };
 async function syncManagement(){
  if(!navigator.onLine||!scope())return;
  const items=await getManagement().catch(()=>[]);
  for(const item of items.filter(x=>x.scope===scope()).sort((a,b)=>a.createdAt.localeCompare(b.createdAt))){
   try{
    let body,method=item.method||'POST',headers=new Headers(item.headers||[]);
    if(item.fetchRequest&&item.bodyType==='json'){body=JSON.stringify(item.payload);if(!headers.has('content-type'))headers.set('Content-Type','application/json');}
    else if(item.fetchRequest&&item.bodyType==='text'){body=item.payload;}
    else if(item.fetchRequest&&item.bodyType==='blob'){body=item.payload;}
    else{body=new FormData();(item.entries||[]).forEach(([k,v])=>body.append(k,v));}
    headers.set('X-HS-Offline-Event-ID',item.id);headers.set('X-Requested-With','XMLHttpRequest');
    const response=await fetch(item.url,{method,body,credentials:'same-origin',redirect:'follow',headers});
    if(response.url.includes('/login')||response.url.includes('/gateway')){message('Sign in online to synchronize saved Management changes. They remain on this device.');return;}
    if(!response.ok){message('A saved Management change needs attention. It remains on this device.');return;}
    await delManagement(item.id);
   }catch(_){message('Management changes remain saved on this device and will sync when internet returns.');return;}
  }
  const remaining=(await getManagement().catch(()=>[])).filter(x=>x.scope===scope()).length;
  if(!remaining)message('Saved Management changes have synchronized.');
 }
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
  if(!remaining&&syncedCount>0)message('All saved orders are synchronized.');
 }

 async function warmLinkedPages(){
  if(!offlineAllowed||!navigator.onLine)return;
  const urls=[...document.querySelectorAll('a[href]')].map(a=>a.href).filter(href=>{
   try{const u=new URL(href,location.href);return u.origin===location.origin&&!u.hash&&!/\/(logout|delete|remove|cancel)(\/|$)/i.test(u.pathname)&&!/^javascript:/i.test(href)}
   catch(_){return false}
  });
  const unique=[...new Set(urls)].slice(0,100);
  for(const href of unique){
   if(!navigator.onLine)break;
   try{await fetch(href,{method:'GET',credentials:'same-origin',headers:{Accept:'text/html'}})}catch(_){}
  }
 }
 async function warmPageImages(){
  if(!offlineAllowed||!navigator.onLine)return;
  const urls=new Set();
  document.querySelectorAll('img').forEach(img=>{
   [img.currentSrc,img.src].forEach(value=>{if(value)urls.add(value)});
   const srcset=img.getAttribute('srcset')||'';
   srcset.split(',').forEach(part=>{const value=part.trim().split(/\\s+/)[0];if(value)urls.add(new URL(value,location.href).href)});
  });
  document.querySelectorAll('picture source[srcset]').forEach(source=>{
   (source.getAttribute('srcset')||'').split(',').forEach(part=>{const value=part.trim().split(/\\s+/)[0];if(value)urls.add(new URL(value,location.href).href)});
  });
  for(const href of urls){
   if(!navigator.onLine)break;
   try{const u=new URL(href,location.href);if(u.origin===location.origin)await fetch(u.href,{method:'GET',credentials:'same-origin',headers:{Accept:'image/*'}})}catch(_){}
  }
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
 if(offlineAllowed){
 document.addEventListener('submit',async event=>{
  const form=event.target;
  if(!form||navigator.onLine)return;
  if(form.id==='orderForm'){
   event.preventDefault();
   event.stopImmediatePropagation();
   try{
    if(window.HospitalityLocalHub&&window.HospitalityLocalHub.isPaired()){
     try{
      const accepted=await window.HospitalityLocalHub.submitForm(form);
      if(accepted){
       message('Order received by the business Local Hub. Departments on the business network can see it now; cloud confirmation will follow when internet returns.');
       form.reset();
       if(window.HS_CLEAR_CART)window.HS_CLEAR_CART();
       return;
      }
     }catch(hubError){
      message('Local Hub unavailable. Saving this order on this device until a connection is available.');
     }
    }
    await queueForm(form);
   }catch(error){
    message('Could not save order offline: '+(error.message||'storage error')+'. Your entries have been kept.',10000);
   }
   return;
  }
  if(String(form.method||'get').toLowerCase()!=='post')return;
  if(location.pathname.indexOf('/department/')===0||location.pathname.indexOf('/admin/')===0){
   event.preventDefault();
   event.stopImmediatePropagation();
   try{
    const queued=await queueManagementForm(form);
    if(queued)message('Department action saved on this device. It will sync when internet returns.',9000);
    else message('This department action could not be queued. Your entries are still on screen; reconnect and submit again.',10000);
   }catch(error){
    message('Could not save this department action offline: '+(error.message||'storage error')+'. Your entries are still on screen.',10000);
   }
   return;
  }
 },true);
 window.addEventListener('online',()=>{sync();syncManagement();warmLinkedPages();warmPageImages()});
 document.addEventListener('DOMContentLoaded',()=>{
  if('serviceWorker'in navigator){
   let updateGate=null;
   const showUpdateGate=()=>{
    if(updateGate||!navigator.onLine)return;
    updateGate=document.createElement('div');
    updateGate.id='hs-app-update-gate';
    updateGate.style.cssText='position:fixed;inset:0;z-index:2147483647;display:grid;place-items:center;padding:24px;background:#f3f6fb;color:#172033;font:600 16px system-ui;text-align:center';
    updateGate.textContent='Checking for app updates…';
    (document.body||document.documentElement).appendChild(updateGate);
   };
   const hideUpdateGate=()=>{if(updateGate){updateGate.remove();updateGate=null;}};
   navigator.serviceWorker.addEventListener('controllerchange',()=>{
    if(!navigator.onLine)return;
    try{if(sessionStorage.getItem('hs_sw_update_reloaded')==='1'){sessionStorage.removeItem('hs_sw_update_reloaded');return;}sessionStorage.setItem('hs_sw_update_reloaded','1');}catch(_){}
    location.reload();
   });
   navigator.serviceWorker.register('/sw.js?v=50',{scope:'/',updateViaCache:'none'}).then(async reg=>{
    publishOfflineEntitlement(reg);registerBackgroundSync();
    if(!navigator.onLine)return;
    showUpdateGate();
    try{
     await reg.update();
     const worker=reg.installing;
     if(worker){
      await new Promise(resolve=>{
       const finish=()=>{if(worker.state==='activated'||worker.state==='redundant')resolve();};
       worker.addEventListener('statechange',finish);finish();
       setTimeout(resolve,12000);
      });
     }
     if(reg.waiting){try{reg.waiting.postMessage({type:'HS_SKIP_WAITING'})}catch(_){}}
    }catch(_){}finally{hideUpdateGate();}
   }).catch(()=>message(offlineAllowed?'Offline Mode is included, but its offline service could not start. Reconnect and try again.':'Offline Mode is not included in this workspace plan. Reconnect to continue; app installation is still available.',12000));
  }
  if(navigator.storage&&navigator.storage.persist)navigator.storage.persist().catch(()=>{});
  if(navigator.onLine){sync();syncManagement();warmLinkedPages();warmPageImages();}
 });
 if('serviceWorker'in navigator){navigator.serviceWorker.addEventListener('message',e=>{if(e.data&&e.data.type==='HS_OFFLINE_SYNC')sync()});navigator.serviceWorker.ready.then(publishOfflineEntitlement).catch(()=>{});}
 window.HospitalityOffline={sync,queueForm,syncManagement,queueManagementForm};
 }
 if(desktopAllowed&&!offlineAllowed){document.addEventListener('DOMContentLoaded',()=>{if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js?v=50',{updateViaCache:'none'}).then(publishOfflineEntitlement).catch(()=>{});});}

 window.addEventListener('offline',()=>{
  if(!offlineAllowed)message('Offline Mode is not included in this workspace plan. Reconnect to continue; app installation is still available.',12000);
  else message('Offline Mode is included, but the connection is unavailable. If this page was not saved for offline use, it may not open until you reconnect.',12000);
 });


 // Prepare a device-local verifier after a normal online management sign-in.
 // The password is never written to storage; only a PBKDF2-derived verifier is retained.
 async function enrollManagementOfflineCredential(){
  // Both Admin and department workspaces receive signed offline credentials.
  if(!offlineAllowed||!navigator.onLine||!/^\/(?:department|admin)\/[^/]+\/dashboard\/?$/.test(location.pathname))return;
  const pending=sessionStorage.getItem('hs_offline_pending_credential');
  if(!pending)return;
  sessionStorage.removeItem('hs_offline_pending_credential');
  let credential;try{credential=JSON.parse(pending)}catch(_){return}
  try{
   const response=await fetch('/offline/management/lease',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify(credential)});
   const result=await response.json();
   if(!response.ok||!result.success)throw new Error(result.error||'Offline access could not be prepared.');
   const db=await new Promise((resolve,reject)=>{const req=indexedDB.open('hospitalityscaleup-management-auth',1);req.onupgradeneeded=()=>{if(!req.result.objectStoreNames.contains('credentials'))req.result.createObjectStore('credentials',{keyPath:'id'})};req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error)});
   await new Promise((resolve,reject)=>{const tx=db.transaction('credentials','readwrite');tx.objectStore('credentials').put({id:result.lease.tenant_id+':'+result.lease.username+':'+result.lease.role+':'+result.lease.department,lease:result.lease,signature:result.signature,public_key:result.public_key,created_at:Date.now()});tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error)});
   db.close();
   // Persist the management workspace destination independently of the last customer page.
   try{const reg=await navigator.serviceWorker.ready;const worker=navigator.serviceWorker.controller||reg.active;if(worker)worker.postMessage({type:'HS_OFFLINE_MANAGEMENT_CONTEXT',scope:[result.lease.tenant_id,result.lease.username,result.lease.role,result.lease.department||''].join(':'),url:location.pathname+location.search});}catch(_){}
   message('Secure offline sign-in is prepared on this device for the next 24 hours.');
  }catch(error){message(error.message||'Secure offline sign-in could not be prepared.');}
 }
 enrollManagementOfflineCredential();

 // Cross-platform PWA installation and safe, user-controlled updates.
 let installPrompt = null;
 function isInstalledPWA() {
  return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
 }
 // Installation is available only from the Admin Management sidebar.
 // Never inject an Install App button into the customer-facing menu page.
 const sidebarInstallButton = document.getElementById('hs-pwa-action');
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
 if (sidebarInstallButton && !isInstalledPWA()) {
  sidebarInstallButton.onclick = async () => {
   if (installPrompt) {
    installPrompt.prompt();
    await installPrompt.userChoice;
    installPrompt = null;
   } else if (/iPad|iPhone|iPod/.test(navigator.userAgent)) {
    message('In Safari, tap Share, then choose “Add to Home Screen”.');
   } else {
    message('Your browser has not made its direct installation prompt available yet. Open this app in a supported browser (for example, Chrome) and try again.');
   }
  };
 }
 window.addEventListener('beforeinstallprompt', event => {
  // Only expose installation from the authenticated admin sidebar.
  // Customer-facing menu pages must not show an install prompt or button.
  if (!sidebarInstallButton) return;
  event.preventDefault();
  installPrompt = event;
 });
 window.addEventListener('appinstalled', () => {
  installPrompt = null;
  if (sidebarInstallButton) sidebarInstallButton.hidden = true;
  message('This business app is installed on this device.');
 });

})();
