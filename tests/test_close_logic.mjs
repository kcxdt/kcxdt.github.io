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
