import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import { Script } from 'node:vm';

const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
const section=(start,end)=>{
  const i=html.indexOf(start), j=html.indexOf(end,i+1);
  assert.ok(i>=0&&j>i,start);
  return html.slice(i,j);
};
new Script(section('const D = /*DATA*/','</script>').replace('/*DATA*/','{}'));
const core=[
  section('let DB = LocalDB','// true until Firebase'),
  section('let TR = []','const JSBY='),
  section('const futRoot =','let jMokNeed'),
  section('const p2 = n','// Pictures inside'),
  section('async function jReload()', '// (rows starting')
].join('\n');
const env=new Function('assert',`
  const LocalDB={}, BY={}, esc=x=>x, nyNow=()=>new Date(), ymd=d=>d.toISOString().slice(0,10);
  const $=()=>({classList:{toggle(){}}}), jCount=()=>{}, jRender=()=>{}, joLoad=async()=>{},loadErr=()=>{};
  let J_ERR=false, AUTH_WAIT=false;
  ${core}
  return {calc,jLedger,jxRow,jxNum,jxDate,maxDD,closedOrder,jInstant,
    reload:jReload, records:()=>TR, switch(db){DB=db;authEpoch++},account};
`)(assert);
const {calc,jLedger,jxRow,maxDD,closedOrder}=env;
const sample={id:'a',open:'2026-12-14',close:'2026-12-14',tz:'NY',otime:'09:30',ctime:'10:00',sym:'X',buy:100,sell:110,side:'L',qty:1};
const trade=x=>calc({...sample,...x});
const fill=(a,q,p,tm)=>({a,q,p,d:sample.open,tm});
const importTrade=(symbol,mult='')=>jxRow([symbol,'fut',sample.open,sample.close,100,110,1,mult],
  {sym:0,mkt:1,open:2,close:3,buy:4,sell:5,qty:6,mult:7},{},'NY');
for(const sym of ['MNQ','MNQ1!','/MNQ','MNQZ26','CME_MINI:MNQ1!'])
  assert.equal(calc(importTrade(sym)).pl,20,sym);
assert.equal(trade({mkt:'fut',sym:'MNQ',fee:2,side:'S'}).pl,-22);
assert.equal(calc(importTrade('NQ')).pl,200);
assert.ok(importTrade('MNQ',20).bad);
assert.ok(importTrade('UNKNOWN').bad);
assert.equal(trade({sym:'UNKNOWN',mkt:'fut'}).pl,null);
assert.equal(calc(importTrade('UNKNOWN',4)).pl,40);
const legs=[fill('in',2,100,'09:31'),fill('out',1,110,'09:35'),fill('in',1,120,'09:40')];
const partial=trade({fills:[...legs].reverse(),close:null,sell:null});
assert.deepEqual([partial.realized,partial.openQ,partial.pin],[10,2,110]);
assert.equal(trade({fills:[...legs,fill('out',2,115,'09:50')],fee:1}).pl,19);
assert.equal(jLedger([legs[1],legs[2]],false),null);
assert.equal(trade({fills:[fill('in',.1,10),fill('in',.2,10),fill('out',.3,11)]}).isOpen,false);
assert.equal(trade({qty:0}).pl,null);
for(const buy of [1,100]) assert.ok(trade({buy,sell:buy+.1,fee:.1}).pl===0);
const mixed=[{ctime:'09:45',pl:-100},{ctime:'10:30',pl:-100},{tz:'HK',ctime:'23:00',pl:150}].map(x=>({...sample,...x}));
assert.equal(maxDD(closedOrder(mixed)),100);
let finish;
env.switch({all:()=>new Promise(ok=>finish=ok)});
const old=env.reload(), request=env.account();
env.switch({all:async()=>[{id:'B'}]});
await env.reload();
finish([{id:'A'}]); await old;
assert.equal(env.records()[0].id,'B');
await assert.rejects(request.put('trades',sample),/account changed/);
console.log('journal logic and account isolation passed');
