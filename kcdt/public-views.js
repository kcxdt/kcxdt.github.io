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
  const lists=many?`<td>${wlLs(r).map(id=>esc(WLISTS.find(l=>l.id===id)?.n||'')).join('、')}</td>`:'';
  const states=Object.entries(WST).map(([k,v])=>`<option value="${k}" ${r.st===k?'selected':''}>${v}</option>`).join('');
  return `<tr><td>${star(t)}${tk({s:t})}</td>${lists}<td><select data-st="${t}" aria-label="${t} 狀態">${states}</select></td>
    <td><a href="#s/${t}">睇圖</a></td><td>${nextEarnings(t)}</td>
    <td><input data-note="${t}" value="${esc(r.note||'')}" aria-label="${t} 筆記"></td><td>${esc((r.added||'').slice(5))}</td></tr>`;
}
function setupPublicViews(){
  const row=$('wlbody').closest('table').tHead.rows[0];
  row.innerHTML='<th>代號</th><th id="wl-lh">清單</th><th>狀態</th><th>行情圖表</th><th>下次業績（美東）</th><th>筆記</th><th>加入</th>';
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
function publicRoute(v, hash){
  const screen=$('v-public');
  document.querySelectorAll('.view').forEach(x=>x.hidden=x!==screen);
  document.querySelectorAll('nav.tabs a').forEach(a=>{if(a.dataset.v===v)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});
  navSheet(false); $('cmpbar').hidden=true;
  const title=document.querySelector('nav.tabs a[data-v="'+v+'"] span')?.textContent||'個股';
  const symbol=hash.slice(2).split('@')[0].toUpperCase();
  const stock=['stock','etf'].includes(v)&&publicTicker(symbol);
  const chart=['overview','market','pm','close','history'].includes(v)||stock;
  const screening=['ideas','screener'].includes(v);
  const pending='KCDT 每日收市數據待取得公開展示授權，風險分、RS 同自訂訊號暫停更新。';
  let body='';
  if(stock) body=`<p>${star(symbol)} ${esc(D.directory?.[symbol]?.name||symbol)}　${filingLink(symbol)}　${nextEarnings(symbol)}</p>`;
  if(stock) body+=quarterSummary(symbol);
  if(chart&&!stock) body='<p>'+pending+'</p><p><a href="#watch">自選清單</a>　<a href="#journal">交易日誌</a>　'+officialLink('https://www.cnn.com/markets/fear-and-greed','CNN 市場情緒')+'</p>';
  if(['overview','pm','news'].includes(v)) body+=calendarPanel();
  if(v==='earnings') body='<p>下次日期同盤前／盤後以公司公告為準。未核實嘅日子留空。</p>'+[...new Set([...WL.keys(),...Object.keys(issuerPages)])].filter(publicTicker).map(t=>`<p><a href="#s/${t}">${t}</a>　${nextEarnings(t)}</p>`).join('');
  if(['overview','close','pm','news','earnings'].includes(v) && D.filings?.length){
    body+='<h3>最近公司申報 · SEC</h3>'+D.filings.slice(0,5).map(f=>
      '<p>'+officialLink(f.url,f.date+' · '+f.ticker+' · '+f.form)+'</p>').join('');
  }
  if(v==='news') body+='<h3>公司公告</h3>'+Object.entries(issuerPages).map(([t,url])=>officialLink(url,t)).join('　');
  if(screening) body='<p>'+pending+' 以下係 TradingView 美股選股器。</p>';
  if(v==='about') body='<p>'+pending+'</p>'+calendarPanel()+'<p>'+officialLink('https://www.sec.gov/edgar/search/','SEC 公司財報')+'</p>';
  screen.innerHTML=`<section class="panel"><h2>${esc(stock?symbol:title)}</h2>${body}${chart||screening?'<div id="public-widget" style="height:clamp(430px,65vh,780px)"></div>':''}</section>`;
  if(chart) publicWidget('advanced-chart',{autosize:true,symbol:stock?tvSym(symbol):'NASDAQ:QQQ',interval:'D',timezone:'America/New_York',allow_symbol_change:true,withdateranges:true,support_host:'https://www.tradingview.com'});
  if(screening){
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
