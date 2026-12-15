const CACHE='hospitality-shell-v9';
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
self.addEventListener('fetch',event=>{
 const req=event.request;if(req.method!=='GET')return;const url=new URL(req.url);if(url.origin!==self.location.origin)return;
 if(req.mode==='navigate')event.respondWith((async()=>{try{const res=await fetch(req);const type=(res.headers.get('content-type')||'').toLowerCase();if(res.ok&&type.includes('text/html')&&res.headers.get('X-HS-Offline-Cache')==='private'){const c=await caches.open(CACHE);await c.put(req,res.clone())}return res}catch(_){const c=await caches.open(CACHE);return await c.match(req,{ignoreSearch:true})||await c.match('/'+url.pathname.split('/').filter(Boolean)[0],{ignoreSearch:true})||new Response('<!doctype html><meta name="viewport" content="width=device-width"><h2>You are offline</h2><p>Reconnect to load this page. Saved orders will synchronize when the connection returns.</p>',{headers:{'Content-Type':'text/html'},status:503})}})());
 if(url.pathname.startsWith('/static/'))event.respondWith((async()=>{const c=await caches.open(CACHE),hit=await c.match(req,{ignoreSearch:true});if(hit)return hit;const res=await fetch(req);if(res.ok)await c.put(req,res.clone());return res})());
});
