const CACHE='hospitality-shell-v16';
const META_CACHE='hospitality-offline-meta-v16';
const META_KEY='/__hs_active_scope__';
const STATIC=['/static/style.css','/static/tradescaleup-experience.css','/static/tradescaleup-theme.css','/static/js/main.js','/static/js/offline.js','/static/js/local-hub-client.js','/static/manifest.json','/static/icons/hospitalityscaleup-icon.svg'];
const DB='hospitalityscaleup-offline',STORE='orders',VERSION=1;
self.addEventListener('install',event=>event.waitUntil((async()=>{const c=await caches.open(CACHE);await Promise.all(STATIC.map(async u=>{try{await c.add(u)}catch(_){}}));await self.skipWaiting()})()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{for(const k of await caches.keys())if(k.startsWith('hospitality-shell-')&&k!==CACHE)await caches.delete(k);for(const k of await caches.keys())if(k.startsWith('hospitality-offline-meta-')&&k!==META_CACHE)await caches.delete(k);await self.clients.claim()})()));
function scopeCacheName(scope){let h=2166136261;for(let i=0;i<scope.length;i++){h^=scope.charCodeAt(i);h=Math.imul(h,16777619)}return 'hospitality-pages-'+(h>>>0).toString(16)}
async function setActiveScope(scope){if(!scope)return;const c=await caches.open(META_CACHE);await c.put(META_KEY,new Response(scope,{headers:{'Content-Type':'text/plain'}}))}
async function getActiveScope(){try{const c=await caches.open(META_CACHE),r=await c.match(META_KEY);return r?await r.text():''}catch(_){return ''}}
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
self.addEventListener('message',event=>{
 const data=event.data||{};
 if(data.type==='HS_OFFLINE_CONTEXT'&&typeof data.scope==='string'){event.waitUntil(setActiveScope(data.scope));return}
 if(data.type==='HS_OFFLINE_ENTITLEMENT')return;
});
self.addEventListener('fetch',event=>{
 const req=event.request;if(req.method!=='GET')return;const url=new URL(req.url);if(url.origin!==self.location.origin)return;
 if(req.mode==='navigate'){
  event.respondWith((async()=>{
   try{
    const res=await fetch(req);
    const type=(res.headers.get('content-type')||'').toLowerCase();
    const scope=res.headers.get('X-HS-Offline-Scope')||'';
    if(res.ok&&type.includes('text/html')&&res.headers.get('X-HS-Offline-Cache')==='private'&&scope){
     await setActiveScope(scope);
     const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone());
    }
    return res;
   }catch(networkError){
    const scope=await getActiveScope();
    // Fail closed for management workspaces until the credential-verified
    // offline unlock flow is available. Cached admin/department HTML may
    // contain private business and staff data and must never be served merely
    // because this browser previously signed in.
    const scopeParts=String(scope||'').split(':');
    const role=(scopeParts[2]||'').toLowerCase();
    if(role==='admin'||role==='department'){
      return new Response(
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Management offline access locked</title><body style="font:16px system-ui;max-width:560px;margin:12vh auto;padding:24px;color:#172033"><h2>Management offline access is locked</h2><p>This device has not completed secure offline sign-in. Reconnect to the internet and sign in normally. Your saved customer orders remain stored for synchronization.</p></body></html>',
        {status:503,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}}
      );
    }
    if(scope){const c=await caches.open(scopeCacheName(scope));const saved=await c.match(req,{ignoreSearch:false});if(saved)return saved;}
    throw networkError;
   }
  })());return;
 }

 if((req.headers.get('Accept')||'').includes('text/html')){
  event.respondWith((async()=>{const res=await fetch(req);const scope=res.headers.get('X-HS-Offline-Scope')||'';const type=(res.headers.get('content-type')||'').toLowerCase();if(res.ok&&type.includes('text/html')&&res.headers.get('X-HS-Offline-Cache')==='private'&&scope){await setActiveScope(scope);const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone())}return res})());return;
 }

 if(url.pathname.startsWith('/static/')){
  event.respondWith((async()=>{try{const res=await fetch(req);if(res.ok){const c=await caches.open(CACHE);await c.put(req,res.clone())}return res}catch(_){const c=await caches.open(CACHE);const hit=await c.match(req,{ignoreSearch:true});if(hit)return hit;throw _}})());
 }
});
