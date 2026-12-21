import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const template=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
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
const blocked=new Function('Store',part('const LocalDB =','let DB = LocalDB')+'return LocalDB')(
  {get:()=>[{id:'A'}],set:()=>{}});
await assert.rejects(blocked.del('trades','A'),/delete failed/);
console.log('archive identity, retry, Gmail preview and migration checks passed');
