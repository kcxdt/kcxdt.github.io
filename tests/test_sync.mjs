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

const views={news:{},newscat:{querySelectorAll:()=>[]},newsnote:{}};
const page={news:[],news_t:'2026-12-18T01:00Z'};
const news=new Function('D','$',[
  part('const newsProviders=', 'let fcovTxt'),
  part('const hkFmt =','let FTS ='),
  part('const esc=t=>','\n'),
  part('const unent=t=>','\n'),
  "let newsCat='all';",
  part('const NEWSCAT=', 'DRAW.news ='),
  'return {acceptNews,newsSources,newsState,show(cat){newsCat=cat;drawNews()}}'
].join('\n'))(page,id=>views[id]);
const item={cat:'Markets',via:'nasdaq',title:'a < b',link:'https://www.nasdaq.com/news',src:'Nasdaq',t:'2026-12-17T22:00:00Z'};
const kept={news:[{...item,saved:true,at:page.news_t}],news_t:page.news_t,news_checked:'2026-12-18T02:00:00Z'};
news.acceptNews(kept);
news.show('all');
assert.match(views.news.innerHTML,/沿用 12-18 09:00/);
assert.match(views.news.innerHTML,/a &lt; b/);
assert.match(views.newsnote.textContent,/沿用上次資料/);
const filing={...item,cat:'Earnings',via:'edgar',src:'SEC EDGAR',t:'2026-12-15',at:page.news_t};
news.acceptNews({...kept,news:[filing],news_checked:'2026-12-18T02:01:00Z'});
news.show('Earnings');
assert.match(views.news.innerHTML,/2026-12-15 美東業績日/);
assert.deepEqual(news.newsSources(),['edgar']);
assert.match(views.newsnote.textContent,/暫時只有業績文件/);
news.show('Technology');
assert.match(views.newsnote.textContent,/未有近期資料/);
news.acceptNews({news:['Markets','Technology','Earnings'].map(cat=>({...item,cat})),news_t:'2026-12-18T02:05:00Z',news_checked:'2026-12-18T02:05:00Z'});
news.acceptNews(kept);
news.show('all');
assert.deepEqual(news.newsSources(),['nasdaq']);
assert.equal(news.newsState(),'');
assert.ok(!views.newsnote.textContent.includes('沿用'));
news.acceptNews({news:[],news_t:null,news_checked:'2026-12-26T02:05:00Z'});
assert.equal(news.newsState(),'未有近期資料');
console.log('news timestamps, fallback labels, filters and recovery passed');

const version={built:'2026-12-18T22:00Z',pm_t:'2026-12-18T11:00Z',review_n:1,earn_t:'2026-12-18T22:30Z',
  nq_t:'2026-12-18T21:00Z',nq_rev:3,news_checked:'2026-12-18T22:02Z'};
const feed={...version,volumeReview:{checked:['NVDA'],matched:['NVDA']},reports:{NVDA:{edate:null,erep:'2026-12-18',econf:null}},
  nq:{day:'2026-12-18',last:1200,at:version.nq_t,revision:version.nq_rev},earn_live:{t:version.earn_t,rows:[]}};
const rows={NVDA:{edate:'2026-12-18',econf:true,c:141}};
let count=0, broken=true;
const simulate=async path=>{
  if(path.startsWith('version'))return version;
  count++;
  return broken||count===4?{...feed,pm_t:'stale'}:feed;
};
const sync=new Function('D','BY','reportJSON','setTimeout',
  part('const newNqVersion=', 'function refreshResearch(')+'return {feedMatches,publishedFeed,applyReportRows}')(
    {built:version.built,pm_t:version.pm_t},rows,simulate,fn=>fn());
for(const bad of [{built:'old'},{pm_t:'old'},{nq:{...feed.nq,revision:2}},{volumeReview:null},{earn_live:null},{review_n:0},{news_checked:'old'}]){
  assert.equal(sync.feedMatches(version,{...feed,...bad}),false);
}
assert.equal(sync.feedMatches(version,{...feed,earn_live:{...feed.earn_live,d:'2026-12-18',rows:[{s:'UNKNOWN',rep:0}]}}),false);
await assert.rejects(sync.publishedFeed(),/Inconsistent/);
assert.equal(count,3);
broken=false;
const packet=await sync.publishedFeed();
assert.equal(count,5);
sync.applyReportRows(packet.feed.reports);
assert.deepEqual(rows.NVDA,{c:141,erep:'2026-12-18'});
sync.applyReportRows({NVDA:{erep:'2026-12-10',edate:'stale'}});
assert.equal(rows.NVDA.edate,undefined);
console.log('mixed manifest rejection, retry and live earnings patches passed');
