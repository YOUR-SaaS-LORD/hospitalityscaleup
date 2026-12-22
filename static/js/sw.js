const CACHE='hospitality-shell-v49';\n// v49 refreshes the corrected Department logout template and related offline assets.
const PAGE_CACHE_PREFIX='hospitality-pages-';
const IMAGE_CACHE='hospitality-customer-images-v1';
const META_CACHE='hospitality-offline-meta-v32';
const META_KEY='/__hs_active_scope__';
const MANAGEMENT_SCOPE_KEY='/__hs_management_scope__';
const MANAGEMENT_AUTH_SCOPE_KEY='/__hs_management_auth_scope__';
const managementAuthKey=role=>MANAGEMENT_AUTH_SCOPE_KEY+'/'+role;
const MANAGEMENT_URL_KEY='/__hs_management_url__';
const UNLOCK_SCOPE_KEY='/__hs_unlock_scope__';
const UNLOCK_EXPIRY_KEY='/__hs_unlock_expiry__';
const STATIC=['/static/style.css','/static/tradescaleup-experience.css','/static/tradescaleup-theme.css','/static/js/main.js','/static/js/offline.js','/static/js/local-hub-client.js','/static/js/offline-unlock.js','/static/manifest.json','/static/icons/hospitalityscaleup-icon.svg'];
const DB='hospitalityscaleup-offline',STORE='orders',VERSION=2;
self.addEventListener('install',event=>event.waitUntil((async()=>{const c=await caches.open(CACHE);await Promise.all(STATIC.map(async u=>{try{await c.add(u)}catch(_){}}));await self.skipWaiting()})()));
async function purgeAdminOfflineData(){
 for(const name of await caches.keys()){
  if(!name.startsWith(PAGE_CACHE_PREFIX))continue;
  const cache=await caches.open(name);
  for(const request of await cache.keys()){
   const response=await cache.match(request);
   const scope=response&&response.headers.get('X-HS-Offline-Scope')||'';
   const role=scope.split(':')[2]||'';
   const path=new URL(request.url).pathname;
   if(role.toLowerCase()==='admin'||path.startsWith('/admin/'))await cache.delete(request);
  }
 }
 try{await new Promise((resolve,reject)=>{
  const request=indexedDB.open('hospitalityscaleup-management-auth',1);
  request.onupgradeneeded=()=>{if(!request.result.objectStoreNames.contains('credentials'))request.result.createObjectStore('credentials',{keyPath:'id'})};
  request.onerror=()=>reject(request.error);
  request.onsuccess=()=>{
   const db=request.result;
   if(!db.objectStoreNames.contains('credentials')){db.close();resolve();return;}
   const tx=db.transaction('credentials','readwrite'),cursor=tx.objectStore('credentials').openCursor();
   cursor.onsuccess=()=>{const item=cursor.result;if(!item)return;const lease=item.value&&item.value.lease;if(lease&&String(lease.role||'').toLowerCase()==='admin')item.delete();item.continue()};
   tx.oncomplete=()=>{db.close();resolve()};tx.onerror=()=>{db.close();reject(tx.error)};
  };
 })}catch(_){}
}
self.addEventListener('activate',event=>event.waitUntil((async()=>{
 const keys=[META_KEY,MANAGEMENT_SCOPE_KEY,MANAGEMENT_AUTH_SCOPE_KEY,managementAuthKey('admin'),managementAuthKey('department'),MANAGEMENT_URL_KEY,UNLOCK_SCOPE_KEY,UNLOCK_EXPIRY_KEY];
 for(const oldName of await caches.keys()){
  if(oldName.startsWith('hospitality-offline-meta-')&&oldName!==META_CACHE){
   try{const oldCache=await caches.open(oldName),newCache=await caches.open(META_CACHE);
    for(const key of keys){const value=await oldCache.match(key);if(value&&!await newCache.match(key))await newCache.put(key,value);}
   }catch(_){}
  }
 }
 // A previous offline unlock must never authorize a later Management visit.
 const freshMeta=await caches.open(META_CACHE);await freshMeta.delete(UNLOCK_SCOPE_KEY);await freshMeta.delete(UNLOCK_EXPIRY_KEY);
 unlockedManagementScope='';managementUnlockExpires=0;
 for(const k of await caches.keys())if(k.startsWith('hospitality-shell-')&&k!==CACHE)await caches.delete(k);
 for(const k of await caches.keys())if(k.startsWith('hospitality-offline-meta-')&&k!==META_CACHE)await caches.delete(k);
 await self.clients.claim();
})()));
let unlockedManagementScope='';let managementUnlockExpires=0;
function scopeCacheName(scope){let h=2166136261;for(let i=0;i<scope.length;i++){h^=scope.charCodeAt(i);h=Math.imul(h,16777619)}return PAGE_CACHE_PREFIX+(h>>>0).toString(16)}
async function setActiveScope(scope){if(!scope)return;const c=await caches.open(META_CACHE);await c.put(META_KEY,new Response(scope,{headers:{'Content-Type':'text/plain'}}))}
async function getActiveScope(){try{const c=await caches.open(META_CACHE),r=await c.match(META_KEY);return r?await r.text():''}catch(_){return ''}}
async function setManagementContext(scope,url){if(!scope||!url)return;const c=await caches.open(META_CACHE);await c.put(MANAGEMENT_SCOPE_KEY,new Response(scope));await c.put(MANAGEMENT_URL_KEY,new Response(url))}
async function setManagementAuthContext(scope,url){if(!scope||!url)return;const c=await caches.open(META_CACHE);const role=(scope.split(':')[2]||'').toLowerCase();if(role==='admin'||role==='department')await c.put(managementAuthKey(role),new Response(scope));await c.put(MANAGEMENT_AUTH_SCOPE_KEY,new Response(scope));await c.put(MANAGEMENT_SCOPE_KEY,new Response(scope));await c.put(MANAGEMENT_URL_KEY,new Response(url))}
async function getManagementAuthScope(role){try{const c=await caches.open(META_CACHE),r=await c.match(managementAuthKey(role))||await c.match(MANAGEMENT_AUTH_SCOPE_KEY);return r?await r.text():''}catch(_){return ''}}
async function getManagementContext(){try{const c=await caches.open(META_CACHE),s=await c.match(MANAGEMENT_SCOPE_KEY),u=await c.match(MANAGEMENT_URL_KEY);return s&&u?{scope:await s.text(),url:await u.text()}:null}catch(_){return null}}
async function cacheAdminResponse(cache,request,response,scope){
 const headers=new Headers(response.headers);
 headers.set('X-HS-Offline-Cache','private');
 headers.set('X-HS-Offline-Scope',scope);
 const stored=new Response(response.clone().body,{status:response.status,statusText:response.statusText,headers});
 await cache.put(request,stored);
}
async function setUnlockedManagement(scope,expires){const c=await caches.open(META_CACHE);await c.put(UNLOCK_SCOPE_KEY,new Response(scope));await c.put(UNLOCK_EXPIRY_KEY,new Response(String(expires)));unlockedManagementScope=scope;managementUnlockExpires=expires}
async function getUnlockedManagement(){try{const c=await caches.open(META_CACHE),s=await c.match(UNLOCK_SCOPE_KEY),e=await c.match(UNLOCK_EXPIRY_KEY);if(!s||!e)return null;const scope=await s.text(),expires=Number(await e.text());if(!Number.isFinite(expires)||expires<=Date.now())return null;return {scope,expires}}catch(_){return null}}
async function clearUnlockedManagement(){const c=await caches.open(META_CACHE);await c.delete(UNLOCK_SCOPE_KEY);await c.delete(UNLOCK_EXPIRY_KEY);unlockedManagementScope='';managementUnlockExpires=0}
function openDB(){return new Promise((resolve,reject)=>{const r=indexedDB.open(DB,VERSION);r.onupgradeneeded=()=>{if(!r.result.objectStoreNames.contains(STORE))r.result.createObjectStore(STORE,{keyPath:'id'});if(!r.result.objectStoreNames.contains('management_actions'))r.result.createObjectStore('management_actions',{keyPath:'id'})};r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)})}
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
 if(data.type==='HS_OFFLINE_MANAGEMENT_CONTEXT'&&typeof data.scope==='string'&&typeof data.url==='string'){event.waitUntil(setManagementAuthContext(data.scope,data.url));return}
 if(data.type==='HS_OFFLINE_UNLOCKED'&&typeof data.scope==='string'&&Number.isFinite(data.expires_at)&&data.expires_at>Date.now()){
  const reply=event.ports&&event.ports[0];
  event.waitUntil(setUnlockedManagement(data.scope,data.expires_at).then(()=>{if(reply)reply.postMessage({ok:true})}).catch(error=>{if(reply)reply.postMessage({ok:false,error:'Could not save offline authorization.'});throw error}));return;
 }
 if(data.type==='HS_OFFLINE_LOCK'){event.waitUntil(clearUnlockedManagement());return;}
 if(data.type==='HS_OFFLINE_ENTITLEMENT')return;
});
self.addEventListener('fetch',event=>{
 const req=event.request;if(req.method!=='GET')return;const url=new URL(req.url);
  // Product and business photos can be hosted on a separate image/CDN origin.
  // Handle image requests before the same-origin restriction so they are saved
  // for offline customer menus too. Opaque no-cors image responses are cacheable.
  if(req.destination==='image'||(req.headers.get('Accept')||'').includes('image/')){
   event.respondWith((async()=>{
    const images=await caches.open(IMAGE_CACHE);
    try{
     const response=await fetch(req);
     if(response.ok||response.type==='opaque'){
      try{await images.put(req,response.clone())}catch(_){}
     }
     return response;
    }catch(error){
     const saved=await images.match(req,{ignoreSearch:false})||await images.match(req,{ignoreSearch:true});
     if(saved)return saved;
     throw error;
    }
   })());return;
  }
  if(url.origin!==self.location.origin)return;
 if(req.mode==='navigate'){
  event.respondWith((async()=>{
   // Offline logout must be handled locally; never send the browser to the
   // network-only Flask /logout route when the device has no connection.
   if(url.pathname==='/logout'&&(self.navigator&&self.navigator.onLine===false)){
    await clearUnlockedManagement();
    const management=await getManagementContext();
    const savedPath=management&&management.url?new URL(management.url,self.location.origin).pathname:'';
    const parts=savedPath.split('/').filter(Boolean);
    const tenantId=(parts[0]==='admin'||parts[0]==='department')?parts[1]:'';
    const customerUrl=tenantId?new URL('/'+encodeURIComponent(tenantId),self.location.origin).href:'';
    if(customerUrl){
     for(const name of await caches.keys()){
      if(!name.startsWith(PAGE_CACHE_PREFIX))continue;
      const pageCache=await caches.open(name);
      const customerPage=await pageCache.match(customerUrl,{ignoreSearch:true});
      if(customerPage)return customerPage;
     }
    }
    return new Response('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Signed out</title></head><body style="font:16px system-ui;padding:24px"><h2>Management signed out</h2><p>Offline access is locked on this device. Reconnect to finish server sign-out.</p></body></html>',{status:200,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}});
   }
   try{
    if(self.navigator&&self.navigator.onLine===false)throw new Error('Browser reports offline');
    const controller=new AbortController();
    const networkRequest=fetch(new Request(req,{signal:controller.signal,cache:'no-store'}));
    let timeoutId;
    const timeout=new Promise((_,reject)=>{timeoutId=setTimeout(()=>{controller.abort();reject(new Error('Navigation network timeout'))},300)});
    let res;
    try{res=await Promise.race([networkRequest,timeout])}finally{clearTimeout(timeoutId)}
    const type=(res.headers.get('content-type')||'').toLowerCase();
    const scope=res.headers.get('X-HS-Offline-Scope')||'';
    const adminContext=await getManagementContext();
    if(url.pathname.startsWith('/admin/')&&adminContext){
     const contextParts=adminContext.scope.split(':');
     const tenantPart=url.pathname.split('/')[2]||'';
     if(contextParts[0]===tenantPart&&contextParts[2]==='admin'&&new URL(res.url).pathname.startsWith('/admin/'+tenantPart+'/')){
      await setManagementContext(adminContext.scope,url.pathname+url.search);
      const adminCache=await caches.open(scopeCacheName(adminContext.scope));
      try{await cacheAdminResponse(adminCache,req,res,adminContext.scope)}catch(_){}
     }
    }
    if(res.ok&&type.includes('text/html')&&res.headers.get('X-HS-Offline-Cache')==='private'&&scope){
     await setActiveScope(scope);
     const parts=scope.split(':');
     const role=(parts[2]||'').toLowerCase();
     if(role==='department'||role==='admin'){
      await setManagementContext(scope,url.pathname+url.search);
      const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone());
     }else{
      const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone());
     }
     if(/^\/[A-Za-z0-9_-]+\/?$/.test(url.pathname)){
      for(const name of await caches.keys()){
       if(!name.startsWith(PAGE_CACHE_PREFIX)||name===scopeCacheName(scope))continue;
       const previous=await caches.open(name);await previous.delete(req,{ignoreSearch:true});
      }
     }
    }
    return res;
   }catch(networkError){
    if(url.pathname==='/logout'){
     await clearUnlockedManagement();
     const management=await getManagementContext();
     const savedPath=management&&management.url?new URL(management.url,self.location.origin).pathname:'';
     const pathParts=savedPath.split('/').filter(Boolean);
     const tenantId=(pathParts[0]==='admin'||pathParts[0]==='department')?pathParts[1]:'';
     const customerUrl=tenantId?new URL('/'+encodeURIComponent(tenantId),self.location.origin).href:'';
     if(customerUrl){
      for(const name of await caches.keys()){
       if(!name.startsWith(PAGE_CACHE_PREFIX))continue;
       const pageCache=await caches.open(name);
       const customerPage=await pageCache.match(customerUrl,{ignoreSearch:true});
       if(customerPage)return customerPage;
      }
     }
     return new Response('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Management locked</title></head><body style="font:16px system-ui;padding:24px"><h2>Management locked</h2><p>You are signed out of offline Management. Reconnect to complete server sign-out.</p><p>The customer page is not cached on this device.</p></body></html>',{status:200,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}});
    }
    const scope=await getActiveScope();
    const management=await getManagementContext();
    const managementParts=url.pathname.split('/');
    const isManagementPath=/^\/(?:admin|department)\/[^/]+(?:\/.*)?$/.test(url.pathname);
    // Legacy gateway links may omit destination=management. If management
    // was enrolled on this device, an offline gateway visit must show verifier.
    // Every offline visit to the management gateway must show the local
    // verifier, never the online username/password login panel.
    const isManagementEntry=url.pathname==='/gateway';
    const isManagement=isManagementPath||isManagementEntry;
    if(isManagement){
      // Admin and department destinations require a signed local credential.
      const permit=await getUnlockedManagement();
      const permitParts=permit&&typeof permit.scope==='string'?permit.scope.split(':'):[];
      const requiredScope=permit&&permit.scope;
      const savedParts=management&&management.scope?management.scope.split(':'):[];
      const managementRole=isManagementEntry?((savedParts[2]||permitParts[2]||'department').toLowerCase()):managementParts[1];
      const managementTenant=isManagementEntry?(url.searchParams.get('tenant_id')||savedParts[0]||permitParts[0]||''):managementParts[2];
      const permitMatchesDestination=permitParts[0]===managementTenant&&permitParts[2]===managementRole&&(managementRole==='department'||managementRole==='admin');
      if(permit&&requiredScope&&permitMatchesDestination&&permit.expires>Date.now()){
        let saved=null;
        const targetUrl=isManagementEntry
          ? new URL('/'+managementRole+'/'+encodeURIComponent(managementTenant)+'/dashboard',self.location.origin)
          : url;
        for(const name of await caches.keys()){
          if(!name.startsWith(PAGE_CACHE_PREFIX))continue;
          const candidateCache=await caches.open(name);
          const candidate=await candidateCache.match(targetUrl.href,{ignoreSearch:false})||await candidateCache.match(targetUrl.pathname,{ignoreSearch:true});
          if(!candidate)continue;
          const cachedScope=candidate.headers.get('X-HS-Offline-Scope')||'';
          if(cachedScope===requiredScope){saved=candidate;break;}
        }
        if(saved)return saved;
      }      await clearUnlockedManagement();
      const verifierTenant=(management&&management.scope.split(':')[0])||url.searchParams.get('tenant_id')||((managementParts[1]==='department'||managementParts[1]==='admin')?managementParts[2]:'')||'';
      const safeTenant=verifierTenant.replace(/[^A-Za-z0-9_-]/g,'');
      const page='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#102033"><title>Offline access verifier</title><style>*{box-sizing:border-box}html,body{min-height:100%;margin:0}body{font:16px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f3f6fb;color:#172033;display:grid;place-items:center;padding:20px}.verify-card{width:min(100%,500px);background:#fff;border:1px solid #e1e7f0;border-radius:18px;padding:clamp(20px,5vw,34px);box-shadow:0 10px 30px rgba(16,32,51,.09)}h2{font-size:clamp(24px,5vw,32px);line-height:1.2;margin:0 0 12px}p{margin:0 0 18px;color:#475569}label{display:block;font-weight:650;margin:14px 0 7px}input,select{display:block;width:100%;min-height:50px;padding:11px 13px;border:1px solid #b9c4d2;border-radius:9px;background:#fff;color:#172033;font:inherit}button{width:100%;min-height:50px;margin-top:20px;padding:12px 18px;border:0;border-radius:9px;background:#1d4ed8;color:#fff;font:700 16px system-ui;cursor:pointer}#hsOfflineMessage{min-height:24px;margin:14px 0 0;color:#334155}input:focus-visible,select:focus-visible,button:focus-visible{outline:3px solid #93c5fd;outline-offset:2px}</style></head><body data-tenant="'+safeTenant+'"><main class="verify-card"><h2>Offline access verifier</h2><p>Choose Admin or a department, then verify your saved credentials.</p><form id="hsOfflineUnlock"><label for="hsOfflineRole">Destination</label><select id="hsOfflineRole" required><option value="admin">Admin</option><option value="department" selected>Department</option></select><label id="hsOfflineDepartmentLabel" for="hsOfflineDepartment">Department</label><select id="hsOfflineDepartment" required><option value="">Choose department</option></select><label for="hsOfflineUsername">Username</label><input id="hsOfflineUsername" autocomplete="username" autocapitalize="none" required><label for="hsOfflinePassword">Password</label><input id="hsOfflinePassword" type="password" autocomplete="current-password" required><button type="submit">Verify access</button></form><p id="hsOfflineMessage" role="status" aria-live="polite"></p></main><script src="/static/js/offline-unlock.js?v=5"></script></body></html>';
      return new Response(page,{status:200,headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}});
    }
    if(scope){const cache=await caches.open(scopeCacheName(scope));const saved=await cache.match(req,{ignoreSearch:false});if(saved)return saved;}
    // Customer pages may have been cached before Management became the active scope.
    // Search exact tenant URL across private page caches so Management activity cannot
    // hide the customer's offline landing page.
    if(/^\/[A-Za-z0-9_-]+\/?$/.test(url.pathname)){
     for(const name of await caches.keys()){
      if(!name.startsWith(PAGE_CACHE_PREFIX))continue;
      const pageCache=await caches.open(name);
      const customerPage=await pageCache.match(req,{ignoreSearch:false})||await pageCache.match(url.pathname,{ignoreSearch:true});
      if(customerPage)return customerPage;
     }
    }
    throw networkError;
   }
  })());return;
 }

 if(url.pathname.startsWith('/admin/')){
  event.respondWith((async()=>{
   const context=await getManagementContext();
   const parts=context&&context.scope?context.scope.split(':'):[];
   const tenantPart=url.pathname.split('/')[2]||'';
   const permitted=parts[0]===tenantPart&&parts[2]==='admin';
   const cache=permitted?await caches.open(scopeCacheName(context.scope)):null;
   try{
    const response=await fetch(req);
    if(permitted&&response.ok&&new URL(response.url).pathname.startsWith('/admin/'+tenantPart+'/')){try{await cacheAdminResponse(cache,req,response,context.scope)}catch(_){}}
    return response;
   }catch(error){
    if(permitted){const saved=await cache.match(req,{ignoreSearch:false});if(saved)return saved;}
    throw error;
   }
  })());return;
 }
 if((req.headers.get('Accept')||'').includes('text/html')){
  event.respondWith((async()=>{const res=await fetch(req);const scope=res.headers.get('X-HS-Offline-Scope')||'';const type=(res.headers.get('content-type')||'').toLowerCase();if(res.ok&&type.includes('text/html')&&res.headers.get('X-HS-Offline-Cache')==='private'&&scope){
   const role=(scope.split(':')[2]||'').toLowerCase();
   if(role==='admin'||role==='department'){
    await setActiveScope(scope);await setManagementContext(scope,url.pathname+url.search);
    const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone());
   }else{
    await setActiveScope(scope);const c=await caches.open(scopeCacheName(scope));await c.put(req,res.clone());
   }
  }return res})());return;
 }

 if(url.pathname.startsWith('/static/')){
  event.respondWith((async()=>{try{const res=await fetch(req);if(res.ok){const c=await caches.open(CACHE);await c.put(req,res.clone())}return res}catch(_){const c=await caches.open(CACHE);const hit=await c.match(req,{ignoreSearch:true});if(hit)return hit;throw _}})());
 }
});
