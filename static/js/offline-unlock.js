(()=>{
'use strict';
const form=document.getElementById('hsOfflineUnlock');if(!form)return;
const statusEl=document.getElementById('hsOfflineMessage');
const setStatus=text=>{if(statusEl)statusEl.textContent=text};
const b64u=s=>{s=s.replace(/-/g,'+').replace(/_/g,'/');while(s.length%4)s+='=';return Uint8Array.from(atob(s),c=>c.charCodeAt(0))};
const canonical=o=>JSON.stringify(Object.keys(o).sort().reduce((a,k)=>(a[k]=o[k],a),{}));
const equal=(a,b)=>{if(a.length!==b.length)return false;let x=0;for(let i=0;i<a.length;i++)x|=a[i]^b[i];return x===0};
const openDB=()=>new Promise((resolve,reject)=>{const r=indexedDB.open('hospitalityscaleup-management-auth',1);r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});
const ensureWorkerController=()=>new Promise(async(resolve,reject)=>{
 if(navigator.serviceWorker&&navigator.serviceWorker.controller)return resolve(navigator.serviceWorker.controller);
 if(!('serviceWorker'in navigator))return reject(new Error('This browser does not support offline verification.'));
 let settled=false;
 const finish=worker=>{if(settled)return;settled=true;navigator.serviceWorker.removeEventListener('controllerchange',changed);clearTimeout(timer);worker?resolve(worker):reject(new Error('Offline security worker did not take control. Reconnect and open Management once, then retry.'))};
 const changed=()=>{if(navigator.serviceWorker.controller)finish(navigator.serviceWorker.controller)};
 const timer=setTimeout(()=>finish(navigator.serviceWorker.controller),10000);
 navigator.serviceWorker.addEventListener('controllerchange',changed);
 try{await navigator.serviceWorker.register('/sw.js?v=45',{scope:'/',updateViaCache:'none'});await navigator.serviceWorker.ready;changed()}catch(_){finish(null)}
});
form.addEventListener('submit',async e=>{
 e.preventDefault();const button=form.querySelector('button[type="submit"]');button.disabled=true;setStatus('Verifying saved credentials…');
 const username=document.getElementById('hsOfflineUsername').value.trim();
 const password=document.getElementById('hsOfflinePassword').value;
 const role=document.getElementById('hsOfflineDestination').value;
 const tenant=(document.body.dataset.tenant||'').trim();
 try{
  if(!tenant||role!=='department')throw new Error('Offline destination information is missing. Reconnect and prepare this destination first.');
  const db=await openDB();
  const records=await new Promise((resolve,reject)=>{const tx=db.transaction('credentials','readonly'),r=tx.objectStore('credentials').getAll();r.onsuccess=()=>resolve(r.result||[]);r.onerror=()=>reject(r.error)});
  db.close();
  const record=records.find(x=>x.lease&&x.lease.username===username&&x.lease.tenant_id===tenant&&x.lease.role===role);
  if(!record)throw new Error('This destination has not been prepared for that username on this device. Sign in to this destination online once.');
  const lease=record.lease;
  const material=await crypto.subtle.importKey('raw',new TextEncoder().encode(password),'PBKDF2',false,['deriveBits']);
  const bits=await crypto.subtle.deriveBits({name:'PBKDF2',salt:b64u(lease.salt),iterations:600000,hash:'SHA-256'},material,256);
  if(!equal(new Uint8Array(bits),b64u(lease.verifier)))throw new Error('Incorrect username or password for the selected destination.');
  const publicKey=await crypto.subtle.importKey('raw',b64u(record.public_key),{name:'ECDSA',namedCurve:'P-256'},false,['verify']);
  const valid=await crypto.subtle.verify({name:'ECDSA',hash:'SHA-256'},publicKey,b64u(record.signature),new TextEncoder().encode(canonical(lease)));
  if(!valid)throw new Error('Offline authorization could not be verified. Reconnect and prepare this destination again.');
  const scope=[lease.tenant_id,lease.username,lease.role,lease.department||''].join(':');
  const worker=await ensureWorkerController();
  const channel=new MessageChannel();
  await new Promise((resolve,reject)=>{
   const timer=setTimeout(()=>reject(new Error('Offline verifier did not respond. Please reopen the app and retry.')),4000);
   channel.port1.onmessage=event=>{clearTimeout(timer);if(event.data&&event.data.ok)resolve();else reject(new Error(event.data&&event.data.error||'Could not save offline authorization.'))};
   worker.postMessage({type:'HS_OFFLINE_UNLOCKED',scope,expires_at:Date.now()+5*60*1000},[channel.port2]);
  });
  setStatus('Verified. Opening '+(role==='admin'?'Admin':'Departments')+'…');
  location.replace('/'+role+'/'+encodeURIComponent(tenant)+'/dashboard');
 }catch(err){setStatus(err.message||'Offline verification failed.');button.disabled=false;}
});
})();