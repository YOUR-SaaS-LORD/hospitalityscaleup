const CACHE='hospitality-shell-v19';
const META_CACHE='hospitality-offline-meta-v19';
const META_KEY='/__hs_active_scope__';
const MANAGEMENT_SCOPE_KEY='/__hs_management_scope__';
const MANAGEMENT_URL_KEY='/__hs_management_url__';
const STATIC=['/static/style.css','/static/tradescaleup-experience.css','/static/tradescaleup-theme.css','/static/js/main.js','/static/js/offline.js','/static/js/local-hub-client.js','/static/js/offline-unlock.js','/static/manifest.json','/static/icons/hospitalityscaleup-icon.svg'];
const DB='hospitalityscaleup-offline',STORE='orders',VERSION=1;
self.addEventListener('install',event=>event.waitUntil((async()=>{const c=await caches.open(CACHE);await Promise.all(STATIC.map(async u=>{try{await c.add(u)}catch(_){}}));await self.skipWaiting()})()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{for(const k of await caches.keys())if(k.startsWith('hospitality-shell-')&&k!==CACHE)await caches.delete(k);for(const k of await caches.keys())if(k.startsWith('hospitality-offline-meta-')&&k!==META_CACHE)await caches.delete(k);await self.clients.claim()})()));
let unlockedManagementScope='';let managementUnlockExpires=0;
function scopeCacheName(scope){let h=2166136261;for(let i=0;i<scope.length;i++){h^=scope.charCodeAt(i);h=Math.imul(h,16777619)}return 'hospitality-pages-'+(h>>>0).toString(16)}
async function setActiveScope(scope){if(!scope)return;const c=await caches.open(META_CACHE);await c.put(META_KEY,new Response(scope,{headers:{'Content-Type':'text/plain'}}))}
async function getActiveScope(){try{const c=await caches.open(META_CACHE),r=await c.match(META_KEY);return r?await r.text():''}catch(_){return ''}}
async function setManagementContext(scope,url){if(!scope||!url)return;const c=await caches.open(META_CACHE);await c.put(MANAGEMENT_SCOPE_KEY,new Response(scope));await c.put(MANAGEMENT_URL_KEY,new Response(url))}
async function getManagementContext(){try{const c=await caches.open(META_CACHE),s=await c.match(MANAGEMENT_SCOPE_KEY),u=await c.match(MANAGEMENT_URL_KEY);return s&&u?{scope:await s.text(),url:await u.text()}:null}catch(_){return null}}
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
 if(data.type==='HS_OFFLINE_MANAGEMENT_CONTEXT'&&typeof data.scope==='string'&&typeof data.url==='string'){event.waitUntil(setManagementContext(data.scope,data.url));return}
 if(data.type==='HS_OFFLINE_UNLOCKED'&&typeof data.scope==='string'&&Number.isFinite(data.expires_at)&&data.expires_at>Date.now()){
  unlockedManagementScope=data.scope;managementUnlockExpires=data.expires_at;return;
 }
 if(data.type==='HS_OFFLINE_LOCK'){unlockedManagementScope='';managementUnlockExpires=0;return;}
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
     const parts=scope.split(':');
     if(['admin','department'].includes((parts[2]||'').toLowerCase()))await setManagementContext(scope,url.pathname+url.search);
     const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone());
    }
    return res;
   }catch(networkError){
    const scope=await getActiveScope();
    const management=await getManagementContext();
    const scopeParts=String(scope||'').split(':');
    const role=(scopeParts[2]||'').toLowerCase();
    const managementScope=management&&management.scope;
    const managementRole=String(managementScope||'').split(':')[2]||'';
    if(role==='admin'||role==='department'||['admin','department'].includes(managementRole.toLowerCase())){
      const requiredScope=(role==='admin'||role==='department')?scope:managementScope;
      if(unlockedManagementScope===requiredScope&&managementUnlockExpires>Date.now()){
        const c=await caches.open(scopeCacheName(requiredScope));
        const saved=await c.match(req,{ignoreSearch:false});
        if(saved)return saved;
        if(management&&management.url){const dashboard=await c.match(management.url);if(dashboard)return dashboard;}
      }
      const returnTo=(management&&management.url)||url.pathname+url.search;
      const page='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#102033"><title>Management offline sign-in</title></head><body data-return-to="'+returnTo.replace(/&/g,'&amp;').replace(/"/g,'&quot;')+'" style="font:16px system-ui;max-width:520px;margin:10vh auto;padding:24px;color:#172033"><h2>Management offline sign-in</h2><p>Enter the same username and password you use for management. Offline access is limited to the authorization period on this device.</p><form id="hsOfflineUnlock"><label for="hsOfflineUsername">Username</label><input id="hsOfflineUsername" autocomplete="username" required style="display:block;width:100%;padding:12px;margin:8px 0 16px;box-sizing:border-box"><label for="hsOfflinePassword">Password</label><input id="hsOfflinePassword" type="password" autocomplete="current-password" required style="display:block;width:100%;padding:12px;margin:8px 0 16px;box-sizing:border-box"><button type="submit" style="padding:12px 18px">Unlock management</button></form><p id="hsOfflineMessage" role="status"></p><script src="/static/js/offline-unlock.js?v=1"></script></body></html>';
      return new Response(page,{status:200,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}});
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
