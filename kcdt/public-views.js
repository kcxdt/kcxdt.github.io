// Public pages use provider-hosted widgets and official releases. The personal views
// share the original account, storage keys and handlers in template.html.
const publicTicker = t => /^[A-Z0-9][A-Z0-9.^=-]{0,14}$/.test(t);
const issuerPages = {
  NVDA: 'https://investor.nvidia.com/events-and-presentations/events-and-presentations/default.aspx',
  AVGO: 'https://investors.broadcom.com/', TSLA: 'https://ir.tesla.com/', CRWV: 'https://investors.coreweave.com/'
};
// Each date is backed by the issuer's announcement of the release itself.
const announcedDates = {
  AVGO: {date:'2026-12-09',session:'盤後',url:'https://investors.broadcom.com/news-releases/news-release-details/broadcom-inc-announce-fourth-quarter-and-fiscal-year-2026'}
};
function nextEarnings(t){
  const event=announcedDates[t];
  if(event && event.date>=ymd(nyNow())) return officialLink(event.url,event.date+' 美東 '+event.session);
  return '下次日期待核實 · '+(Object.hasOwn(issuerPages,t)?officialLink(issuerPages[t],'公司公告'):filingLink(t));
}
function officialLink(url, label){
  return `<a target="_blank" rel="noopener noreferrer" href="${esc(url)}">${esc(label)} ↗</a>`;
}
function filingLink(t){
  const cik=D.directory?.[t]?.cik;
  return officialLink(cik?'https://www.sec.gov/edgar/browse/?CIK='+cik:'https://www.sec.gov/edgar/search/', 'SEC 已提交財報');
}
function quarterSummary(t){
  const company=D.directory?.[t]||{};
  return [['eps','季度攤薄 EPS（美元）'],['revenue','季度營收（美元）']].map(([key,label])=>{
    const entry=company[key];
    return entry?`<p>${label}　${esc(entry.value.toLocaleString('en-US'))} · 季度截至 ${esc(entry.end)} · SEC</p>`:'';
  }).join('');
}
function publicWatchRow(r, many){
  const t=r.id;
  const latest=(D.filings||[]).find(f=>f.ticker===t), company=D.directory?.[t]||{};
  const lists=many?`<td>${wlLs(r).map(id=>esc(WLISTS.find(l=>l.id===id)?.n||'')).join('、')}</td>`:'';
  const states=Object.entries(WST).map(([k,v])=>`<option value="${k}" ${r.st===k?'selected':''}>${v}</option>`).join('');
  return `<tr><td>${star(t)}${tk({s:t})}</td>${lists}<td><select data-st="${t}" aria-label="${t} 狀態">${states}</select></td>
    <td><a href="#s/${t}">睇圖</a></td><td>${nextEarnings(t)}</td>
    <td>${latest?officialLink(latest.url,latest.date+' · '+latest.form):'待核實'}</td><td>${factCell(company.eps)}</td><td>${factCell(company.revenue)}</td>
    <td><input data-note="${t}" value="${esc(r.note||'')}" aria-label="${t} 筆記"></td><td>${esc((r.added||'').slice(5))}</td></tr>`;
}
function setupPublicViews(){
  const row=$('wlbody').closest('table').tHead.rows[0];
  row.innerHTML='<th>代號</th><th id="wl-lh">清單</th><th>狀態</th><th>行情圖表</th><th>下次業績（美東）</th><th>最近申報</th><th>季度 EPS（美元）</th><th>季度營收（美元）</th><th>筆記</th><th>加入</th>';
  $('v-watch').querySelector('.note').textContent='撳代號睇圖，撳星號管理清單。筆記離開欄位時會自動儲存。';
  document.querySelector('footer').innerHTML='<p>行情由 TradingView 圖表提供；交易時段、交易所同延遲以圖中標示為準。</p>';
  const screen=document.createElement('main'); screen.id='v-public'; screen.className='view'; screen.hidden=true;
  document.querySelector('footer').before(screen);
  document.querySelectorAll('.themesw button').forEach(button=>button.addEventListener('click',()=>{
    if(!screen.hidden) route();
  }));
}
function publicWidget(kind, settings, id='public-widget'){
  const box=$(id);
  box.innerHTML='<div class="tradingview-widget-container" style="height:100%"><div class="tradingview-widget-container__widget" style="height:calc(100% - 32px)"></div><div class="tradingview-widget-copyright"><a href="https://www.tradingview.com/" rel="noopener nofollow" target="_blank"><span class="blue-text">Track all markets on TradingView</span></a></div></div>';
  const script=document.createElement('script');
  script.async=true; script.src='https://s3.tradingview.com/external-embedding/embed-widget-'+kind+'.js';
  const theme=document.documentElement.dataset.theme==='light'?'light':'dark';
  script.textContent=JSON.stringify({locale:'zh_TW',width:'100%',height:'100%',colorTheme:theme,...settings,theme});
  box.firstChild.append(script);
}
function calendarPanel(){
  const fmt=new Intl.DateTimeFormat('zh-HK',{timeZone:'Asia/Hong_Kong',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  const next=(D.releases||[]).filter(e=>Date.parse(e.at)>=Date.now());
  return '<h3>經濟日曆 · 香港時間</h3>'+next.map(e=>`<p>${esc(fmt.format(new Date(e.at)))} · ${esc(e.name)}</p>`).join('')+
    officialLink('https://www.bls.gov/schedule/','BLS 公布時間表')+
    (D.series||[]).map(s=>`<p>${esc(s.label)} · ${s.values.map(([d,v])=>esc(d)+'　'+esc(String(v))).join(' ／ ')}</p>`).join('');
}
const marketDay = stamp => new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(stamp);
const hkTime = at => new Intl.DateTimeFormat('zh-HK',{timeZone:'Asia/Hong_Kong',month:'long',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(at));
const eventName = e => /employment situation/i.test(e.name)?'美國非農就業報告':/consumer price index/i.test(e.name)?'美國消費物價指數 CPI':esc(e.name);
const upcoming = () => (D.releases||[]).filter(e=>Date.parse(e.at)>=Date.now()).sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
const tickerLink = t => `<a href="#s/${encodeURIComponent(t)}">${esc(t)}</a>`;
const section = (heading,body) => `<section class="panel research-section"><h3>${heading}</h3>${body}</section>`;
function factCell(entry){
  return entry?`<b class="num">${esc(entry.value.toLocaleString('en-US'))}</b><small>截至 ${esc(entry.end)}</small>`:'—';
}
function filingRows(rows, empty){
  return rows.length?rows.map(f=>`<div class="research-row">${tickerLink(f.ticker)} <span>${officialLink(f.url,{'10-Q':'季度財報','10-K':'年度財報','8-K':'業績公告'}[f.form]||f.form)}</span><small>${esc(f.date)}</small></div>`).join(''):`<p class="muted">${empty}</p>`;
}
function watchFocus(){
  const names=[...WL.keys()].filter(publicTicker);
  if(!names.length) return '<p>未有自選股。搜尋股票後撳 ☆ 就可以加入。</p>';
  return names.map(t=>{
    const filing=(D.filings||[]).find(f=>f.ticker===t);
    return `<div class="research-row">${tickerLink(t)}<span>${nextEarnings(t)}</span><small>${filing?officialLink(filing.url,filing.date+' · '+filing.form):'暫無已核實申報紀錄'}</small></div>`;
  }).join('');
}
function seriesCards(){
  return (D.series||[]).filter(s=>s.values.length).map(s=>{
    const [latest, prior]=s.values;
    const change=prior && s.id==='CES0000000001'?(latest[1]-prior[1])*1000:null;
    const delta=change==null?'':`<span>按月 ${change>0?'+':''}${esc(change.toLocaleString('en-US'))} 個職位</span>`;
    return `<article class="research-card"><span>${esc(s.label)}</span><strong>${esc(latest[1].toLocaleString('en-US'))}</strong>${delta}<small>${esc(latest[0])} · BLS${prior?'　上期 '+esc(prior[1].toLocaleString('en-US')):''}</small></article>`;
  }).join('');
}
function pausedMetrics(){
  return section('收市指標', '<div class="research-cards">'+['趨勢風險分','相對強度 RS','市場寬度'].map(x=>`<article class="research-card"><span>${x}</span><b>暫停更新</b></article>`).join('')+'</div><p class="muted">每日收市行情授權待確認，公開版暫無可核實讀數。</p>');
}
function researchPage(v){
  const today=marketDay(new Date()), events=upcoming(), next=events[0];
  const filings=D.filings||[], watch=section('自選股追蹤','<div id="research-focus">'+watchFocus()+'</div><a href="#watch">管理自選清單 →</a>');
  const calendar=section('公布時間表 · 香港時間',events.map(e=>`<div class="research-row"><b>${eventName(e)}</b><time>${hkTime(e.at)}</time></div>`).join('')||'<p>暫無已核實嘅未來時間。</p>');
  if(v==='history') return section('歷史快照','<p>歷史收市快照暫停公開，現時冇可核實嘅歷史讀數。</p><a href="#journal">開交易日誌 →</a>');
  if(v==='market') return pausedMetrics()+'<p>'+officialLink('https://www.cnn.com/markets/fear-and-greed','CNN 市場情緒')+'</p>';
  if(v==='close'){
    const todaysEvents=(D.releases||[]).filter(e=>marketDay(new Date(e.at))===today && Date.parse(e.at)<=Date.now());
    return section('美東 '+today+' · 當日申報',filingRows(filings.filter(f=>f.date===today),'今次資料未見當日申報。'))+
      section('當日經濟公布',todaysEvents.length?todaysEvents.map(e=>`<p>${eventName(e)} · 公布時間 ${hkTime(e.at)}（香港）</p>`).join(''):'<p>暫無已到公布時間嘅已核實項目。</p>')+
      section('最新可查經濟數字','<div class="research-cards">'+(seriesCards()||'暫無數字')+'</div>')+pausedMetrics();
  }
  const nextEarn=Object.entries(announcedDates).filter(([,e])=>e.date>=today).sort((a,b)=>a[1].date.localeCompare(b[1].date))[0];
  const cards=`<div class="research-cards"><article class="research-card"><span>下一項經濟公布</span><strong>${next?eventName(next):'待確認'}</strong><small>${next?hkTime(next.at)+' 香港時間':'等候 BLS 時間表'}</small></article>
    <article class="research-card"><span>下一項已核實業績</span><strong>${nextEarn?tickerLink(nextEarn[0]):'待確認'}</strong><small>${nextEarn?nextEarnings(nextEarn[0]):'等候公司公告'}</small></article></div>`;
  if(v==='pm') return cards+calendar+watch+section('最近公司申報',filingRows(filings.slice(0,4),'今次未取得申報。'));
  return cards+watch+section('經濟數據','<div class="research-cards">'+(seriesCards()||'暫無數字')+'</div>')+section('最近公司申報',filingRows(filings.slice(0,3),'今次未取得申報。'))+pausedMetrics();
}
const secFilters={query:'',positive:false,since:'',sort:'revenue',desc:true,limit:40};
function secTable(){
  return section('SEC 季度財務選股','<div class="controls"><label>搜尋 <input id="sec-query" placeholder="代號或公司名"></label><label><input id="sec-positive" type="checkbox"> EPS 大過 0</label><label>季度截止日起 <input id="sec-since" type="date"></label><label>排序 <select id="sec-sort"><option value="revenue">季度營收</option><option value="eps">攤薄 EPS</option><option value="end">季度截止日</option><option value="ticker">代號</option></select></label><button id="sec-order" class="tog"></button></div><p class="muted" id="sec-count"></p><div class="tablewrap"><table><thead><tr><th>代號／公司</th><th>攤薄 EPS（美元）</th><th>季度營收（美元）</th></tr></thead><tbody id="sec-rows"></tbody></table></div><button class="tog" id="sec-more">顯示更多</button>');
}
function bindSecTable(){
  const s=secFilters;
  function draw(){
    const query=s.query.trim().toUpperCase();
    const rows=Object.entries(D.directory||{}).filter(([t,c])=>(c.eps||c.revenue)&&(!s.since||[c.eps?.end,c.revenue?.end].some(d=>d && d>=s.since))&&(!s.positive||c.eps?.value>0)&&(!query||t.includes(query)||c.name.toUpperCase().includes(query)));
    const value=([t,c])=>s.sort==='ticker'?t:s.sort==='end'?[c.eps?.end||'',c.revenue?.end||''].sort().pop():c[s.sort]?.value;
    rows.sort((a,b)=>{
      const x=value(a),y=value(b);
      if(x==null || y==null) return Number(x==null)-Number(y==null)||a[0].localeCompare(b[0]);
      const cmp=typeof x==='string'?x.localeCompare(y):x-y;
      return (s.desc?-cmp:cmp)||a[0].localeCompare(b[0]);
    });
    $('sec-rows').innerHTML=rows.slice(0,s.limit).map(([t,c])=>`<tr><td>${tickerLink(t)}<small>${esc(c.name)}</small></td><td>${factCell(c.eps)}</td><td>${factCell(c.revenue)}</td></tr>`).join('');
    $('sec-count').textContent=`${rows.length.toLocaleString()} 個結果 · 每項數字下方係所屬季度截止日`;
    $('sec-more').hidden=s.limit>=rows.length; $('sec-order').textContent=s.desc?'降序 ↓':'升序 ↑';
  }
  $('sec-since').value=s.since; $('sec-since').onchange=e=>{s.since=e.target.value;s.limit=40;draw()};
  $('sec-query').value=s.query; $('sec-positive').checked=s.positive; $('sec-sort').value=s.sort;
  $('sec-query').oninput=e=>{s.query=e.target.value;s.limit=40;draw()};
  $('sec-positive').onchange=e=>{s.positive=e.target.checked;s.limit=40;draw()};
  $('sec-sort').onchange=e=>{s.sort=e.target.value;s.limit=40;draw()};
  $('sec-order').onclick=()=>{s.desc=!s.desc;draw()}; $('sec-more').onclick=()=>{s.limit+=40;draw()};draw();
}

function publicRoute(v, hash){
  const screen=$('v-public');
  document.querySelectorAll('.view').forEach(x=>x.hidden=x!==screen);
  document.querySelectorAll('nav.tabs a').forEach(a=>{if(a.dataset.v===v)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});
  navSheet(false); $('cmpbar').hidden=true;
  const title=document.querySelector('nav.tabs a[data-v="'+v+'"] span')?.textContent||'個股';
  const symbol=hash.slice(2).split('@')[0].toUpperCase();
  const stock=['stock','etf'].includes(v)&&publicTicker(symbol);
  const chart=['overview','market'].includes(v)||stock;
  const screening=['ideas','screener'].includes(v);
  const pending='KCDT 每日收市數據待取得公開展示授權，風險分、RS 同自訂訊號暫停更新。';
  let body='';
  if(stock) body=`<p>${star(symbol)} ${esc(D.directory?.[symbol]?.name||symbol)}　${filingLink(symbol)}　${nextEarnings(symbol)}</p>`;
  if(stock) body+=quarterSummary(symbol);
  if(v==='news') body+=calendarPanel();
  if(v==='earnings') body='<p>下次日期同盤前／盤後以公司公告為準。未核實嘅日子留空。</p>'+[...new Set([...WL.keys(),...Object.keys(issuerPages)])].filter(publicTicker).map(t=>`<p><a href="#s/${t}">${t}</a>　${nextEarnings(t)}</p>`).join('');
  if(['news','earnings'].includes(v) && D.filings?.length){
    body+='<h3>最近公司申報 · SEC</h3>'+D.filings.slice(0,5).map(f=>
      '<p>'+officialLink(f.url,f.date+' · '+f.ticker+' · '+f.form)+'</p>').join('');
  }
  if(v==='news') body+='<h3>公司公告</h3>'+Object.entries(issuerPages).map(([t,url])=>officialLink(url,t)).join('　');
  if(['market','pm','close','overview','history'].includes(v)) body=researchPage(v);
  if(screening) body=secTable();
  if(v==='about') body='<p>'+pending+'</p>'+calendarPanel()+'<p>'+officialLink('https://www.sec.gov/edgar/search/','SEC 公司財報')+'</p>';
  screen.innerHTML=`<section class="panel"><h2>${esc(stock?symbol:title)}</h2>${body}${chart||screening?`<h3>${screening?'TradingView 美股選股器':'市場走勢 · TradingView'}</h3><div id="public-widget" style="height:clamp(430px,65vh,780px)"></div>`:''}</section>`;
  if(chart) publicWidget('advanced-chart',{autosize:true,symbol:stock?tvSym(symbol):'NASDAQ:QQQ',interval:'D',timezone:'America/New_York',allow_symbol_change:true,withdateranges:true,support_host:'https://www.tradingview.com'});
  if(screening){
    bindSecTable();
    publicWidget('screener',{market:'america',defaultScreen:'general',defaultColumn:'overview',showToolbar:true});
    const button=document.createElement('button');
    button.className='tog'; button.textContent='管理 KCDT 選股條件同預設';
    button.onclick=()=>{
      DRAW.screener();
      screen.hidden=true;
      $('v-screener').hidden=false;
      $('scr-mini-n').textContent='自訂結果暫停更新 · 可以管理選股預設';
      $('scr-sec').classList.remove('condclosed');
      $('scr-mini-b').setAttribute('aria-expanded','true');
      window.scrollTo(0,0);
    };
    screen.querySelector('h2').after(button);
  }
  if(stock){
    const financials=document.createElement('details');
    financials.innerHTML='<summary>公司基本面 · TradingView</summary><div id="public-financials" style="height:460px"></div>';
    screen.querySelector('section').append(financials);
    financials.addEventListener('toggle',()=>{
      if(financials.open && !$('public-financials').childElementCount) publicWidget('financials',{symbol:tvSym(symbol),displayMode:'regular'},'public-financials');
    });
    const plan=document.createElement('button'); plan.textContent='＋ 交易計劃'; plan.className='tog';
    plan.onclick=()=>openTradePlan(symbol,null); screen.querySelector('h2').after(plan); wlStars();
  }
  window.scrollTo(0,0);
}
