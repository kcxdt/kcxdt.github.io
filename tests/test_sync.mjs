import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
const part=(start,end)=>{const i=html.indexOf(start),j=html.indexOf(end,i+1);assert.ok(i>=0&&j>i,start);return html.slice(i,j)};
const D={asof:'2026-12-11',mhol:['2026-11-26']};
const BY={AAA:{c:100}};
const api=new Function('D','BY',[
  part('const pmSession=', '\n'),
  part('const lDay=', 'function liveCell'),
  part('const aboveMA=', 'const KCWHY='),
  'return {lChg,lBase,aboveMA,yest,quoteBaseDay}'
].join('\n'))(D,BY);
const quote={p:110,prev:109,prevDay:'2026-12-14',sess:'reg',at:Date.parse('2026-12-15T15:00Z')/1000};
assert.ok(Math.abs(api.lChg(quote,'AAA')-.91743119)<1e-6);
assert.equal(api.lBase({...quote,prevDay:null},'AAA'),null);
assert.equal(api.quoteBaseDay('2026-11-27','pre'),'2026-11-25');
assert.equal(api.quoteBaseDay('2026-11-30','pre'),'2026-11-27');
D.asof='2026-12-14';
assert.equal(api.lBase(quote,'AAA'),100);
assert.equal(api.lBase({...quote,prev:800},'AAA'),null);
const s={d50:0,pd50:0,above50:true,pabove50:false,pc:25};
assert.ok(api.aboveMA(s,50));
assert.ok(!api.aboveMA(api.yest(s),50));
console.log('quote dates and screen checks passed');

const quotes=new Function('D',[
  'const LQ={},LIVE_ERRORS=new Map(),drawn={};',
  part('const quoteRequests=', 'async function liveLoad'),
  part('const newNqVersion=', 'let checkingVersion='),
  part('function acceptNq(', 'async function refreshNq('),
  'return {acceptQuote,LQ,LIVE_ERRORS,quoteRequests,acceptNq,newNqVersion}'
].join('\n'))(D);
const list={},detail={};
quotes.quoteRequests.set('AAA',detail);
quotes.acceptQuote('AAA',{...quote,x:{vwap:106}},detail);
quotes.acceptQuote('AAA',quote,list);
quotes.acceptQuote('AAA',null,list);
assert.equal(quotes.LQ.AAA.x.vwap,106);
assert.ok(!quotes.LIVE_ERRORS.has('AAA'));
quotes.acceptQuote('AAA',null,detail);
quotes.acceptQuote('AAA',quote,list);
assert.ok(quotes.LIVE_ERRORS.has('AAA'));
quotes.acceptQuote('AAA',{...quote,at:quote.at+300},detail);
assert.equal(quotes.LQ.AAA.x,undefined);
quotes.acceptQuote('AAA',quote,list);
assert.equal(quotes.LQ.AAA.at,quote.at+300);
D.nq={day:'2026-12-15',at:'2026-12-15T13:00:00Z',last:100,partial:{},revision:1};
assert.ok(quotes.newNqVersion({nq_t:D.nq.at,nq_rev:2}));
assert.ok(quotes.acceptNq({...D.nq,last:101,revision:2}));
assert.ok(!quotes.acceptNq({...D.nq,last:100,revision:1}));
assert.equal(D.nq.last,101);
console.log('out of order responses and revisions passed');
