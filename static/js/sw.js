const CACHE='hospitality-shell-v12';
const STATIC=['/static/style.css','/static/tradescaleup-experience.css','/static/tradescaleup-theme.css','/static/js/main.js','/static/js/offline.js','/static/js/local-hub-client.js','/static/manifest.json','/static/icons/hospitalityscaleup-icon.svg'];
const DB='hospitalityscaleup-offline',STORE='orders',VERSION=1;
self.addEventListener('install',event=>event.waitUntil((async()=>{const c=await caches.open(CACHE);await Promise.all(STATIC.map(async u=>{try{await c.add(u)}catch(_){}}));await self.skipWaiting()})()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{for(const k of await caches.keys())if(k.startsWith('hospitality-shell-')&&k!==CACHE)await caches.delete(k);await self.clients.claim()})()));
function openDB(){return new Promise((resolve,reject)=>{const r=indexedDB.open(DB,VERSION);r.onupgradeneeded=()=>{if(!r.result.objectStoreNames.contains(STORE))r.result.createObjectStore(STORE,{keyPath:'id'})};r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)})}
function all(){return openDB().then(db=>new Promise((resolve,reject)=>{const tx=db.transaction(STORE,'readonly'),r=tx.objectStore(STORE).getAll();r.onsuccess=()=>resolve(r.result||[]);r.onerror=()=>reject(r.error);tx.oncomplete=()=>db.close();tx.onerror=()=>{db.close();reject(tx.error)}}))}
function remove(id){return openDB().then(db=>new Promise((resolve,reject)=>{const tx=db.transaction(STORE,'readwrite');tx.objectStore(STORE).delete(id);tx.oncomplete=()=>{db.close();resolve()};tx.onerror=()=>{db.close();reject(tx.error)}}))}
async function syncOrders(){
 const sr=await fetch('/offline/scope',{credentials:'same-origin',headers:{Accept:'application/json'}});
 if(!sr.ok)return;const sd=await sr.json();if(!sd.success||!sd.scope)return;
 for(const item of (await all()).filter(x=>x.scope===sd.scope)){
  try{const body=new FormData();item.entries.forEach(([k,v])=>body.append(k,v));
   const r=await fetch(item.url,{method:'POST',body,credentials:'same-origin',headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'}});
   if(r.url.includes('/gateway')||r.url.includes('/login')||!r.ok)break;
   const data=await r.json();if(!data||data.success!==true)break;await remove(item.id);
  }catch(_){break}
 }
 const tabs=await self.clients.matchAll({type:'window',includeUncontrolled:true});tabs.forEach(c=>c.postMessage({type:'HS_OFFLINE_SYNC'}));
}
self.addEventListener('sync',e=>{if(e.tag==='hospitality-orders')e.waitUntil(syncOrders())});
const ENTITLEMENT_KEY='/__hs_offline_entitlement__';
self.addEventListener('message',event=>{
 const data=event.data||{};
 if(data.type!=='HS_OFFLINE_ENTITLEMENT')return;
 event.waitUntil(caches.open(CACHE).then(cache=>cache.put(ENTITLEMENT_KEY,new Response(data.enabled?'enabled':'disabled',{headers:{'Content-Type':'text/plain'}}))));
});
async function offlineFallback(cache){
 const state=await cache.match(ENTITLEMENT_KEY);
 const value=state?await state.text():'unknown';
 let heading='Offline service unavailable';
 let detail='The app could not verify Offline Mode access or load a saved page. Reconnect and try again. Your saved orders remain on this device.';
 if(value==='disabled'){
  heading='Offline Mode is not included';
  detail='Offline access is not included in this workspace plan. Reconnect to continue using the app. App installation is still available.';
 }else if(value==='enabled'){
  heading='Offline page could not be loaded';
  detail='Offline Mode is included in this workspace, but this page is not available in the saved offline pages or the offline service failed. Reconnect and try again. Saved orders will synchronize when the connection returns.';
 }
 return new Response('<!doctype html><meta name="viewport" content="width=device-width"><title>'+heading+'</title><main style="font:16px system-ui;max-width:560px;margin:12vh auto;padding:24px"><h2>'+heading+'</h2><p>'+detail+'</p></main>',{headers:{'Content-Type':'text/html'},status:503});
}
self.addEventListener('fetch',event=>{
 const req=event.request;if(req.method!=='GET')return;const url=new URL(req.url);if(url.origin!==self.location.origin)return;
 if(req.mode==='navigate'){
  // When the device reports an active connection, do not intercept navigation at all.
  // Let Chrome perform a normal page request instead of ever showing a false offline screen.
  if(self.navigator.onLine)return;
  event.respondWith((async()=>{try{const res=await fetch(req);const type=(res.headers.get('content-type')||'').toLowerCase();if(res.ok&&type.includes('text/html')&&res.headers.get('X-HS-Offline-Cache')==='private'){const c=await caches.open(CACHE);await c.put(req,res.clone())}return res}catch(networkError){
  // Android browsers can report a transient navigation failure while still online.
  // Retry against the network before considering any cached offline response.
  if(self.navigator.onLine){
   try{return await fetch(req,{cache:'reload'})}catch(retryError){throw retryError}
  }
  const c=await caches.open(CACHE);
  return await c.match(req,{ignoreSearch:true})||await c.match('/'+url.pathname.split('/').filter(Boolean)[0],{ignoreSearch:true})||await offlineFallback(c)
 }})());
 }
 if(url.pathname.startsWith('/static/'))event.respondWith((async()=>{const c=await caches.open(CACHE),hit=await c.match(req,{ignoreSearch:true});if(hit)return hit;const res=await fetch(req);if(res.ok)await c.put(req,res.clone());return res})());
});
