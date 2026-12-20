import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
function part(from,to){
  const i=html.indexOf(from), j=html.indexOf(to,i+1);
  assert.ok(i>=0 && j>i,from);
  return html.slice(i,j);
}

const D={asof:'2026-12-18',built:'2026-12-19T14:14Z'};
const s={s:'NVDA',c:141.22,vol:377201600};
const bar={...s,d:[D.asof],cl:[s.c],o:[137],h:[142],l:[134],v:[s.vol],m50:[173],m200:[198]};
const calls=[];
const read=async (url,options)=>{
  calls.push([url,options.cache]);
  return {ok:true,json:async()=>({...bar,built:calls.length===1?'older':D.built})};
};
const bars=new Function('D','fetch','pageSym',
  part('let SD=null','function showStock(')+'\nreturn {compatibleBars,dailyBars}')(D,read,()=>s.s);
assert.ok(bars.compatibleBars(bar,s)); // saved pages before the first full build
assert.ok(!bars.compatibleBars({...bar,v:[375444553]},s));
assert.ok(!bars.compatibleBars({...bar,s:'AMD'},s));
assert.ok(!bars.compatibleBars({...bar,d:['2026-12-17']},s));
D.stockBuilt=D.built;
assert.ok(!bars.compatibleBars(bar,s));
assert.equal((await bars.dailyBars(s,0)).built,D.built);
assert.equal(calls.length,2);
assert.ok(calls[1][0].includes('retry=') && calls[1][1]==='no-store');
assert.equal(await bars.dailyBars(s,-1),undefined);
assert.equal(calls.length,2);
console.log('daily bars, legacy snapshots and retry isolation passed');

const tiles=[];
const el=(type,attrs)=>{
  if(attrs.class==='tile') tiles.push(attrs);
  return {getBBox:()=>({width:2,height:2}),remove(){},setAttribute(){},addEventListener(){}};
};
const heat=new Function('S','el','$', 'ZH','esc','cls','sgn','f',
  part('function squarify(', '// ---------- 今日有咩變咗')+'\nreturn {squarify,heat}')
  (['large','small'].map((sec,i)=>({ndx:true,sec,s:sec,mcap:i?1:9999,chg:1})),
   el,()=>({getBoundingClientRect:()=>({width:324}),setAttribute(){}}),{},String,String,String,String);
assert.deepEqual(heat.squarify([{v:1}],0,0,8,0),[]);
heat.heat();
assert.equal(tiles.length,2);
assert.ok(tiles.every(t=>t.width>0&&t.height>0&&Number.isFinite(t.width+t.height+t.x+t.y)));
console.log('compact heatmap sector passed');

const hints=new Function('D',part('const volNote=', 'const kvol =')+'return {volNote,staleDate,dateLabel}')(D);
assert.equal(hints.volNote({vol:0,volumeProvisional:true}),'（待核實）');
assert.equal(hints.volNote({vol:10,volumeProvisional:true}),'（初值）');
assert.equal(hints.volNote({vol:10}),'');
D.volumeReview={matched:['A']};
assert.equal(hints.volNote({s:'A',vol:10,volumeProvisional:true}),'（日線覆核）');
const saved={ederr:'2026-12-18',edchecked:'2026-12-07',econf:true};
assert.match(hints.dateLabel(saved),/待核實/);
assert.equal(hints.dateLabel({...saved,edchecked:'2026-12-19'}),'已排期');
assert.equal(hints.dateLabel({}),'預計');
const form=[['sym','AMD']];
const stamp=new Function('FormData','$','jEdit','jFills','jShots','jSessionManual',
  part('function journalDraft()', 'let journalLoading=')+'return journalDraft')(class {constructor(){return form}},()=>null,null,[],[],false);
const key=stamp();
assert.equal(stamp(),key);
form[0][1]='MSFT';
assert.notEqual(stamp(),key);

const api=new Function('account','WL','DB',`
  const AUTH_WAIT=false,WL_ERR=false,LocalDB=DB,wlMsg=()=>{},nyNow=()=>0,ymd=()=>'',authEpoch=1;
  ${part('const watchWrites=', 'async function wlToggle')}
  return {wlPut,watchWrites};
`);
const mem=new Map([['T',{id:'T',st:'watch',note:'',ls:['main']}]]);
let release, valid=true;
const writes=[];
const watch=api(()=>({valid:()=>valid,patch:async (_,id,fields)=>{
  writes.push(fields);
  if(writes.length===1) await new Promise(r=>release=r);
  if(fields.note==='fail')throw Error('offline');
},del:async()=>{}}),mem,{});
const a=watch.wlPut('T',{note:'new'}),b=watch.wlPut('T',{st:'hold'});
await Promise.resolve();
assert.equal(writes.length,1);
release();
assert.deepEqual(await Promise.all([a,b]),[true,true]);
assert.equal(mem.get('T').note,'new');
assert.equal(mem.get('T').st,'hold');
assert.ok(!('note' in writes[1])&&!('st' in writes[0]));
assert.equal(await watch.wlPut('T',{note:'fail'}),false);
assert.ok(await watch.wlPut('T',{st:'break'}));
assert.equal(mem.get('T').note,'new');
assert.equal(watch.watchWrites.size,0);
const stale=watch.wlPut('T',{note:'other'});
valid=false;
assert.equal(await stale,false);
valid=true;
await Promise.all([watch.wlPut('T',null),watch.wlPut('T',{st:'watch'})]);
assert.equal(mem.has('T'),false);
const verified=new Function(part('const staleDate=', 'const dateLabel=')+'return verifiedDate')();
assert.equal(verified(saved),false);
assert.equal(verified({...saved,edchecked:'2026-12-19'}),true);
assert.equal(verified({}),false);
console.log('serialized watch edits, account changes and confirmed dates passed');
