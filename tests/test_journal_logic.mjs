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
  section('const JX_F=','// Pictures inside'),
  section('let jSessionManual=', 'function jFillsDerive'),
  section('function jxParse()', 'function jxDraw()'),
  section('function jxMerge(', 'function jxInit()'),
  section('async function jReload()', '// (rows starting')
].join('\n');
const env=new Function('assert',`
  const Store=new Map(), LocalDB={}, BY={}, esc=x=>x, nyNow=()=>new Date(), ymd=d=>d.toISOString().slice(0,10);
  const inputs={open:{value:'2026-12-14'},otime:{value:'09:45'},osess:{value:''}};
  const $=()=>({classList:{toggle(){}},elements:inputs,value:'NY'}), jCount=()=>{}, jRender=()=>{}, joLoad=async()=>{},loadErr=()=>{};
  let J_ERR=false, AUTH_WAIT=false;
  ${core}
  function exported(trades){
    let captured;
    const TR=trades, csvDownload=(name,lines)=>captured=lines;
    const click=${section("    $('j-csv').onclick=","    $('j-bak').onclick").split('onclick=')[1]};
    click();
    return captured;
  }
  function roundTrip(trades){
    const rows=exported(trades);
    JX={rows,map:jxAutoMap(rows[0]),r0:0,hrow:0,img:{}};
    return jxParse();
  }
  return {migrationAllowed,jxMerge,calc,jLedger,jxRow,jxNum,jxDate,maxDD,closedOrder,jInstant,holdLabel,meanHold,jToday,jProblem,backupTrades,
    roundTrip,inputs,derive(manual){jSessionManual=manual;jDeriveSession()},
    reload:jReload, records:()=>TR, switch(db){DB=db;authEpoch++},account};
`)(assert);
const {calc,jLedger,jxRow,maxDD,closedOrder}=env;
assert.ok(env.migrationAllowed('A'));
assert.ok(!env.migrationAllowed('B'));
assert.ok(env.migrationAllowed('A'));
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

assert.equal(env.jToday('HK',new Date('2026-12-14T17:00:00Z')),'2026-12-15');
assert.equal(env.jToday('NY',new Date('2026-12-14T17:00:00Z')),'2026-12-14');
assert.equal(trade({open:'2026-03-08',close:'2026-03-08',otime:'01:30',ctime:'03:30'}).holdTxt,'1 小時');
assert.equal(trade({open:'2026-11-01',close:'2026-11-01',otime:'01:30',ctime:'03:30'}).holdTxt,'3 小時');
assert.ok(Number.isNaN(env.jInstant('2026-03-08','02:30','NY')));
const brief=trade({open:'2026-12-13',otime:'23:50',ctime:'00:10'});
assert.equal(env.holdLabel(brief.holdD*1440),'20 分鐘');
const undated=trade({otime:'',ctime:''}), zeroMinutes=trade({ctime:'09:30'});
assert.equal(env.meanHold([undated]),'—');
assert.equal(env.meanHold([undated,brief]),'20 分鐘');
assert.equal(env.meanHold([undated,brief,zeroMinutes]),'10 分鐘');
env.derive(false);
assert.equal(env.inputs.osess.value,'reg');
env.inputs.otime.value='08:01';
env.derive(false);
assert.equal(env.inputs.osess.value,'pre');
env.inputs.osess.value='post';
env.derive(true);
assert.equal(env.inputs.osess.value,'post');
assert.equal(env.jxDate('2026-02-31',true),null);
assert.equal(env.jxDate('2024-02-29',true).d,'2024-02-29');
assert.equal(env.jxNum('1e3'),1000);
assert.equal(env.jxNum('x2.5x4'),null);
assert.equal(env.jxNum('($1,234.50)'),-1234.5);
assert.equal(env.jxNum('1,23'),null);
assert.ok(env.jProblem({...sample,ctime:'08:30'}));
assert.ok(env.jProblem({...sample,fills:[...legs,{a:'out',q:5,p:11}]}));
assert.equal(env.backupTrades([sample,sample,{...sample,id:'x',buy:null},{...sample,id:'z',mkt:'fut',mult:0},null]).length,1);
const sheet=[{...sample,sym:'MNQ',mkt:'fut',mult:2,cm:'Z26',fee:2,buy:100.1234},
  {...sample,id:'b',tz:'HK',sell:null,close:null,ctime:'',qty:3,fills:legs},
  {...sample,id:'c',plan:true,qty:null,close:null,sell:null,ctime:''}];
const parsed=env.roundTrip(sheet);
assert.deepEqual(parsed.bad,[]);
const rows=parsed.ok.map(([,t])=>t);
assert.equal(rows.length,3);
assert.deepEqual(rows.map(t=>calc(t).pl),sheet.map(t=>calc(t).pl));
assert.equal(rows[0].mult,2);
assert.equal(rows[0].cm,'Z26');
assert.equal(rows[1].tz,'HK');
assert.deepEqual(rows[1].fills,legs);
assert.equal(rows[2].plan,true);
const blank=importTrade('MNQ');
assert.equal(env.jxMerge({fee:4,shots:['keep']},blank).fee,4);
assert.equal(env.jxMerge({fee:4},{...blank,fee:0}).fee,0);
assert.equal(env.backupTrades([{...sample,mkt:'fut',sym:'MNQ',mult:20}]).length,0);
console.log('timezone, validation and CSV round trip passed');
