import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const page=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8').replaceAll('\r\n','\n');
function part(start,end){
  const i=page.indexOf(start), j=page.indexOf(end,i+1);
  assert.ok(i>=0&&j>i,start);
  return page.slice(i,j);
}
const core=[
  part('let DB = LocalDB','// true until Firebase'),
  part('let TR = []','function calc(t)'),
  part('const futRoot =','let jMokNeed'),
  part('const JX_MULT =','function jxHash('),
  part("    $('j-bak').onclick=",'    jxInit(); jReset();')
].join('\n');

// Run both actual file handlers. Simulate server transactions, downloads and re-login in memory.
function browser(){
  const store=new Map(), controls={'j-bak':{},'j-imp':{}};
  const state={store,controls,reads:[],messages:[],downloads:[],confirm:true};
  const F={
    doc:(col,id)=>col+'/'+id,
    runTransaction:async(_,fn)=>{
      const staged=new Map();
      const result=await fn({
        get:async key=>{
          if(state.beforeGet) state.beforeGet(key);
          if(state.fail===key) throw Error('offline');
          return {exists:()=>store.has(key),data:()=>store.get(key)};
        },
        set:(key,row)=>staged.set(key,row)
      });
      for(const [key,row] of staged)store.set(key,row);
      return result;
    }
  };
  const db={
    where:'test account',
    async all(key){
      state.reads.push(key);
      if(state.fail===key) throw Error('offline');
      return Array.from(store).filter(([k])=>k.startsWith(key+'/')).map(([,v])=>structuredClone(v));
    },
    async put(key,row){store.set(key+'/'+row.id,row)},
    restore:(rows,valid)=>state.api.restoreGroup(F,null,k=>k,rows,valid)
  };
  state.api=new Function('s','LocalDB',[
    "const $=k=>s.controls[k], jMsg=m=>s.messages.push(m), confirm=()=>s.confirm;",
    "const URL={createObjectURL:b=>b,revokeObjectURL:()=>{}}, setTimeout=fn=>fn();",
    "const document={createElement:()=>({click(){s.downloads.push(this.href)}})}, nyNow=()=>0,ymd=()=>'2026-12-28';",
    "const AUTH_WAIT=false,J_ERR=false,WL_ERR=false,WL=new Map(),PRE_MAX=20,WL_MAX=100,J_MAX=100,journalSaving=null;",
    "const pbSigned=()=>DB!==LocalDB,drawn={playbook:true},DRAW={screener:{}},jReload=async()=>{},wlReload=()=>{};",
    "let PB=[];const PBIMG_CLEAR=()=>s.cleared=true,pbDraw=()=>s.redrawn=PB===null;",
    core,
    "return {restoreGroup,checkImport,login:d=>{DB=d;authEpoch++}};"
  ].join('\n'))(state,{all:db.all,put:db.put});
  state.login=(options={})=>state.api.login({...db,...options});
  state.backup=async()=>{
    const n=state.downloads.length;
    await controls['j-bak'].onclick();
    if(n<state.downloads.length) return JSON.parse(await state.downloads.at(-1).text());
  };
  state.restore=b=>controls['j-imp'].onchange({target:{files:[{text:async()=>JSON.stringify(b)}]}});
  return state;
}

const pic='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2vQAAAAASUVORK5CYII=';
const day='2026-12-24';
function seed(){
  const b=browser();
  b.login();
  b.store.set('trades/t1',{id:'t1',sym:'NQ',mkt:'fut',mult:20,buy:100,qty:1,open:day,review:'測試',shots:[pic]});
  b.store.set('presets/p1',{id:'p1',name:'demo'});
  b.store.set('watch/_jo',{id:'_jo',strat:['demo']});
  b.store.set('watch/NVDA',{id:'NVDA',note:'測試'});
  b.store.set('playbook/'+day,{id:day,mode:'live',np:1,nr:1,pnl:0,tags:['S1'],pre:['a'],res:['b']});
  for(const id of [day+'-pre1',day+'-res1']) b.store.set('pbimg/'+id,{id,src:pic});
  return b;
}
test('read-only cloud backup restores five collections, both image types and embedded Journal photos',async()=>{
  const source=seed(), dest=browser();
  source.login({readOnly:true,restore:undefined});
  const b=await source.backup();
  assert.equal(b.v,3);
  assert.deepEqual(b.counts,{trades:1,presets:1,watch:2,playbook:1,pbimg:2});
  assert.equal(b.trades[0].shots[0],pic);
  await dest.restore(b);
  dest.login({readOnly:true,restore:undefined});
  await dest.restore(b);
  dest.login();
  dest.confirm=false;
  await dest.restore(b);
  assert.equal(dest.store.size,0);
  dest.confirm=true;
  await dest.restore(b);
  assert.deepEqual(dest.store,source.store);
  assert.ok(dest.cleared&&dest.redrawn);
  await dest.restore(b);
  assert.match(dest.messages.at(-1),/新增 0/);
  assert.deepEqual(dest.store,source.store);
});
test('missing, invalid, duplicate or modified records are rejected before any write',async()=>{
  const b=await seed().backup(), dest=browser();
  dest.login();
  for(const change of [
    x=>x.pbimg.pop(),x=>x.pbimg[0].src='broken',x=>x.pbimg[1].id=x.pbimg[0].id,
    x=>x.playbook[0].nr=12,x=>x.playbook[0].id='2026-02-29',x=>x.playbook[0].tags=null,
    x=>x.watch[1].note='edited',x=>x.trades[0].qty=0,x=>x.presets[0].id='../bad',
    x=>x.v=2,x=>x.v=4,x=>x.digest=null
  ]){
    const bad=structuredClone(b);
    change(bad);
    await dest.restore(bad);
    assert.match(dest.messages.at(-1),/未有匯入/);
    assert.equal(dest.store.size,0);
  }
});
test('a failed collection read, missing photo or account switch cannot produce a partial download',async()=>{
  const source=seed();
  source.fail='pbimg';
  await source.backup();
  source.fail=null;
  const pending=source.backup();
  source.login();
  await pending;
  source.store.delete('pbimg/'+day+'-res1');
  await source.backup();
  assert.equal(source.downloads.length,0);
  assert.equal(source.controls['j-bak'].disabled,false);
});
test('empty cloud, text-only days, unlinked photos and a full month survive round trips',async()=>{
  const s=browser(),dest=browser();
  s.login();
  dest.login();
  const empty=await s.backup();
  assert.equal(empty.counts.pbimg,0);
  await dest.restore(empty);
  assert.equal(dest.store.size,0);
  for(let i=0;i<36;i++){
    const id=new Date(Date.UTC(2026,10,1+i)).toISOString().slice(0,10);
    const day={id,pnl:-1.5,tags:[],pre:[],res:[],mode:'bt'};
    if(i) Object.assign(day,{np:1,nr:1});
    s.store.set('playbook/'+id,day);
    if(i) for(const kind of ['pre1','res1']){
      const p=id+'-'+kind;
      s.store.set('pbimg/'+p,{id:p,src:pic});
    }
  }
  const extra='2026-10-01-pre1';
  s.store.set('pbimg/'+extra,{id:extra,src:pic});
  const b=await s.backup();
  assert.equal(b.counts.pbimg,71);
  await dest.restore(b);
  assert.deepEqual(dest.store,s.store);
  assert.equal((await dest.backup()).digest,b.digest);
  s.store.set('trades/t1',{...seed().store.get('trades/t1'),shots:['truncated']});
  assert.equal(await s.backup(),undefined);
});
test('a concurrent edit wins, including the entire Playbook day when an image differs',async()=>{
  const b=await seed().backup(), dest=browser();
  dest.login();
  dest.beforeGet=key=>{
    if(key==='trades/t1') dest.store.set(key,{id:'t1',review:'newer'});
    if(key==='pbimg/'+day+'-res1') dest.store.set(key,{id:day+'-res1',src:'newer'});
  };
  await dest.restore(b);
  assert.equal(dest.store.get('trades/t1').review,'newer');
  assert.equal(dest.store.get('pbimg/'+day+'-res1').src,'newer');
  assert.ok(!dest.store.has('playbook/'+day)&&!dest.store.has('pbimg/'+day+'-pre1'));
  assert.match(dest.messages.at(-1),/2 組版本衝突/);
});
test('a disconnected restore is safe to repeat, and login changes abort a transaction',async()=>{
  const source=seed(), b=await source.backup(), dest=browser();
  dest.login();
  dest.beforeGet=()=>dest.login();
  await dest.restore(b);
  assert.equal(dest.store.size,0);
  dest.beforeGet=null;
  dest.fail='pbimg/'+day+'-res1';
  await dest.restore(b);
  assert.match(dest.messages.at(-1),/中斷/);
  assert.equal(dest.store.size,4);
  dest.fail=null;
  await dest.restore(b);
  assert.deepEqual(dest.store,source.store);
});
test('local backups stay local and legacy files still import after confirmation',async()=>{
  const dest=browser();
  const b=await dest.backup();
  assert.equal(b.v,2);
  assert.deepEqual(dest.reads,['trades','presets','watch']);
  b.trades=(await seed().backup()).trades;
  dest.confirm=false;
  await dest.restore(b);
  assert.equal(dest.store.size,0);
  dest.confirm=true;
  await dest.restore(b);
  assert.deepEqual(dest.store.get('trades/t1'),b.trades[0]);
  await dest.restore({app:'KCDT',trades:b.trades});
  assert.equal(dest.store.size,1);
});
