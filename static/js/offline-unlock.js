(()=>{
'use strict';
const form=document.getElementById('hsOfflineUnlock');
if(!form)return;
const statusEl=document.getElementById('hsOfflineMessage');
const setStatus=text=>{if(statusEl)statusEl.textContent=text};
const b64u=s=>{s=s.replace(/-/g,'+').replace(/_/g,'/');while(s.length%4)s+='=';return Uint8Array.from(atob(s),c=>c.charCodeAt(0))};
const canonical=o=>JSON.stringify(Object.keys(o).sort().reduce((a,k)=>(a[k]=o[k],a),{}));
const equal=(a,b)=>{if(a.length!==b.length)return false;let x=0;for(let i=0;i<a.length;i++)x|=a[i]^b[i];return x===0};
const openDB=()=>new Promise((resolve,reject)=>{const r=indexedDB.open('hospitalityscaleup-management-auth',1);r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});
form.addEventListener('submit',async e=>{
 e.preventDefault();setStatus('Checking credentials…');
 const username=document.getElementById('hsOfflineUsername').value.trim();
 const password=document.getElementById('hsOfflinePassword').value;
 try{
  const db=await openDB();
  const records=await new Promise((resolve,reject)=>{const tx=db.transaction('credentials','readonly'),r=tx.objectStore('credentials').getAll();r.onsuccess=()=>resolve(r.result||[]);r.onerror=()=>reject(r.error)});
  db.close();
  const record=records.find(x=>x.lease&&x.lease.username===username);
  if(!record)throw new Error('No offline access is prepared for this username on this device. Sign in online first.');
  const lease=record.lease;
  if(lease.expires_at*1000<=Date.now())throw new Error('Offline authorization has expired. Reconnect and sign in online.');
  const salt=b64u(lease.salt);
  const material=await crypto.subtle.importKey('raw',new TextEncoder().encode(password),'PBKDF2',false,['deriveBits']);
  const bits=await crypto.subtle.deriveBits({name:'PBKDF2',salt,iterations:600000,hash:'SHA-256'},material,256);
  if(!equal(new Uint8Array(bits),b64u(lease.verifier)))throw new Error('Incorrect username or password.');
  const publicKey=await crypto.subtle.importKey('raw',b64u(record.public_key),{name:'ECDSA',namedCurve:'P-256'},false,['verify']);
  const valid=await crypto.subtle.verify({name:'ECDSA',hash:'SHA-256'},publicKey,b64u(record.signature),new TextEncoder().encode(canonical(lease)));
  if(!valid)throw new Error('Offline authorization could not be verified. Reconnect and sign in again.');
  const scope=[lease.tenant_id,lease.username,lease.role,lease.department||''].join(':');
  const worker=navigator.serviceWorker&&navigator.serviceWorker.controller;
  if(!worker)throw new Error('Offline security service is not ready. Close and reopen the app while online first.');
  const channel=new MessageChannel();
  await new Promise((resolve,reject)=>{
   const timer=setTimeout(()=>reject(new Error('Offline security service did not confirm the unlock. Please try again.')),10000);
   channel.port1.onmessage=event=>{clearTimeout(timer);if(event.data&&event.data.ok)resolve();else reject(new Error(event.data&&event.data.error||'Could not save offline authorization.'))};
   worker.postMessage({type:'HS_OFFLINE_UNLOCKED',scope,expires_at:lease.expires_at*1000},[channel.port2]);
  });
  setStatus('Access verified. Opening management…');
  const target=document.body.dataset.returnTo||'/';
  location.replace(target);
 }catch(err){setStatus(err.message||'Could not unlock management.');}
});
})();
