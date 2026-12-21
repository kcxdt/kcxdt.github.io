import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const template=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8').replaceAll('\r\n','\n');
function part(a,b){
  const start=template.indexOf(a),end=template.indexOf(b,start+1);
  assert.ok(start>=0&&end>start);
  return template.slice(start,end);
}
const D={asof:'2026-12-18',built:'2026-12-18T21:50Z',pm_d:'2026-12-18',pm_t:'2026-12-18T11:00Z'};
let calls=0;
const close={d:D.asof,built:D.built,kc:[],breadth:{usa:{n:10}}};
const brief={d:D.pm_d,t:D.pm_t,idx:[]};
const fake=async path=>{
  calls++;
  if(path.startsWith('h/index')) return Response.json(['2026-12-17',D.asof,'2026-12-21']);
  if(path.startsWith('pm/')) return Response.json({...brief,t:'old'});
  return Response.json(path.includes('?retry=')?close:{...close,d:'2026-12-17'});
};
const archive=new Function('D','fetch',part('function validArchive(', 'async function reportDates(')+
  'return {validArchive,reportJSON}')(D,fake);
for(const bad of [[D.asof,D.asof],['2026-12-19',D.asof],['2026-11-31',D.asof],[],[123]]){
  assert.equal(archive.validArchive('pm/index.json',bad),false);
}
assert.equal(archive.validArchive('h/2026-12-18.json',{...close,built:'2026-12-18T21:30Z'}),false);
assert.deepEqual(await archive.reportJSON('h/2026-12-18.json'),close);
assert.equal(calls,2);
await assert.rejects(archive.reportJSON('pm/2026-12-18.json'),/Inconsistent/);
assert.equal(calls,4);
assert.deepEqual(await archive.reportJSON('h/index.json'),['2026-12-17',D.asof]);

const {previewDB,migrationConfirmed}=new Function(part('function previewDB(', 'function migrationAllowed(')+
  'return {previewDB,migrationConfirmed}')();
const db=previewDB({getDocsFromServer:async()=>({docs:[{data:()=>({id:1})}]}),
  getDocFromServer:async()=>({exists:()=>false}),doc:()=>({})},x=>x);
assert.deepEqual(await db.all('watch'),[{id:1}]);
assert.equal(await db.get('pbimg','test'),null);
for(const method of ['del','patch','put']) await assert.rejects(db[method](),/read-only/);
assert.ok(migrationConfirmed({id:1,upd:2},{id:1,upd:1}));
assert.ok(migrationConfirmed({id:1,upd:1,legs:[{a:2,b:3}]},{legs:[{b:3,a:2}],upd:1,id:1}));
assert.ok(!migrationConfirmed({id:1,upd:2,note:'local'},{id:1,upd:2,note:'cloud'}));
const local=new Function('Store','ACCESS_PREVIEW','accessUser',
  'const AUTH_WAIT=false;'+part('function localRecordKey(', 'let DB = LocalDB')+'return LocalDB');
const blocked=local({get:()=>[{id:'A'}],set:()=>{}},false);
await assert.rejects(blocked.del('trades','A'),/delete failed/);
const disk=new Map([['trades',[{id:'old'}]]]);
const store={get:(k,d)=>structuredClone(disk.get(k)??d),set:(k,v)=>disk.set(k,structuredClone(v))};
const localA=local(store,true,'a'),localB=local(store,true,'b');
await assert.rejects(local(store,true,'').all('trades'),/identity unavailable/);
await localA.put('trades',{id:'demo'});
await localA.patch('trades','demo',{note:'A'});
assert.deepEqual(await localB.all('trades'),[]);
assert.deepEqual(await localA.all('trades'),[{id:'demo',note:'A'}]);
assert.deepEqual(await local(store,false).all('trades'),[{id:'old'}]);

// Exercise the actual Firebase login callback in memory, without Firebase SDK or real records.
const cloud=new Map(), writes=[];
const F={
  collection:(_,p,uid,c)=>[p,uid,c].join('/'),doc:(path,id)=>path+'/'+id,
  getDocsFromServer:async path=>({docs:[...cloud].filter(([k])=>k.startsWith(path+'/')).map(([,v])=>({data:()=>v}))}),
  getDocFromServer:async key=>({exists:()=>cloud.has(key),data:()=>cloud.get(key)}),
  setDoc:async (key,v)=>{writes.push(key);cloud.set(key,v)},
  updateDoc:async (key,v)=>{writes.push(key);cloud.set(key,{...cloud.get(key),...v})},
  deleteDoc:async key=>{writes.push(key);cloud.delete(key)}
};
const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode('test@example.org'));
const hash=Buffer.from(digest).toString('hex');
const makeSession=new Function('F','ACCESS_SYNC_HASH','accessUser',`
  const ACCESS_PREVIEW=true, LocalDB={all(){throw Error('Unexpected browser migration')}};
  const Store={get(){throw Error('Unexpected local read')},set(){throw Error('Unexpected local write')}};
  let DB=LocalDB, authEpoch=0, AUTH_WAIT=false, TR, WL, WLISTS, PRE, PB, JO_OK, JX, JO;
  const drawn={}, DRAW={journal:{},screener:{}}, btn={}, fs={}, watchNotes=new Map(), WL_DEF=[];
  const $=()=>({classList:{add(){},remove(){}}}), authSignedOut=()=>{}, wlStars=()=>{}, wlReload=()=>{};
  const JO_DEF={strat:[],mood:[]}, auth={}, wlMsg=()=>{}, A={
    onAuthStateChanged(_,fn){this.login=fn},async signOut(){auth.currentUser=null;await this.login(null)}
  };
  ${part('async function accessEmailHash(', '// true until Firebase')}
  ${part('A.onAuthStateChanged(auth, async user=>{','\n}\nconst CFG=')}
  return {login:user=>{auth.currentUser=user;return A.login(user)},account,db:()=>DB,local:()=>DB===LocalDB};
`);
const session=makeSession(F,hash,hash);
const user={uid:'u1',email:'test@example.org',emailVerified:true};
await session.login(user);
assert.deepEqual(writes,[]);
for(const c of ['trades','presets','watch','playbook','pbimg']){
  const ctx=session.account();
  await ctx.put(c,{id:'demo',value:1});
  await ctx.patch(c,'demo',{value:2});
  assert.deepEqual(await ctx.all(c),[{id:'demo',value:2}]);
  assert.equal((await session.db().get(c,'demo')).value,2);
}
const before=writes.length, old=session.account();
await session.login({...user,uid:'u2',email:'other@example.org'});
assert.equal(session.local(),true);
await assert.rejects(old.del('trades','demo'),/account changed/);
await session.login({...user,emailVerified:false});
assert.equal(session.local(),true);
const reader=makeSession(F,'',hash);
await reader.login(user);
assert.equal((await reader.account().all('trades')).length,1);
await assert.rejects(reader.account().put('watch',{id:'demo'}),/read-only/);
const stale=session.login(user);
await session.login(null);
await stale;
assert.equal(session.local(),true);
await session.login(user);
assert.equal(writes.length,before);
assert.equal((await session.account().all('trades')).length,1);
assert.ok(writes.every(key=>key.startsWith('users/u1/')));
console.log('archive identity, retry, Gmail preview and migration checks passed');
