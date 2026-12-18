// Read-only external views. No stocks, account or journal state is sent to the frames.
(() => {
  const providers = {
    earnings: ['Earnings calendar by ATLAS', 'https://www.atlas-stocks.com/calendar'],
    news: ['Top stories by TradingView', 'https://www.tradingview.com/news/'],
    calendar: ['Economic calendar by TradingView', 'https://www.tradingview.com/economic-calendar/']
  };
  function mount(box) {
    const type = box.dataset.marketWidget;
    if (!Object.hasOwn(providers, type)) return;
    const host = box.querySelector('[data-frame]');
    if (!box.open) { host.replaceChildren(); return; }
    const theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
    if (host.firstElementChild?.dataset.theme === theme) return;
    const [title, url] = providers[type];
    const frame = document.createElement('iframe');
    frame.title = title;
    frame.dataset.theme = theme;
    frame.referrerPolicy = 'no-referrer';
    frame.sandbox = 'allow-scripts allow-popups allow-popups-to-escape-sandbox';
    frame.style.cssText = 'width:100%;border:0;display:block;height:480px';
    if (type === 'earnings') {
      frame.src = 'https://www.atlas-stocks.com/embed/earnings/week?market=US&lang=en&theme=' + theme + '&rows=6';
    } else {
      const name = type === 'news' ? 'timeline' : 'events';
      const config = {width:'100%', height:434, locale:'zh_TW', colorTheme:theme, isTransparent:true};
      if (type === 'news') Object.assign(config,{feedMode:'market', market:'stock', displayMode:'regular'});
      else Object.assign(config,{importanceFilter:'0,1', countryFilter:'us'});
      frame.srcdoc = '<!doctype html><html><head><meta charset="utf-8"><meta name="referrer" content="no-referrer"></head>' +
        '<body style="margin:0"><div class="tradingview-widget-container">' +
        '<div class="tradingview-widget-container__widget"></div>' +
        '<div class="tradingview-widget-copyright"><a href="' + url + '" rel="noopener nofollow" target="_blank">' +
        '<span class="blue-text">' + title + '</span></a></div>' +
        '<script async src="https://s3.tradingview.com/external-embedding/embed-widget-' + name + '.js">' +
        JSON.stringify(config) + '</script></div></body></html>';
    }
    const link = document.createElement('a');
    link.href = url;
    link.textContent = title + ' ↗';
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    host.replaceChildren(frame, link);
  }
  const boxes = [...document.querySelectorAll('details[data-market-widget]')];
  for (const box of boxes) {
    box.addEventListener('toggle', () => mount(box));
    if (box.open) mount(box);
  }
  new MutationObserver(() => boxes.filter(b => b.open).forEach(mount))
    .observe(document.documentElement, {attributes:true, attributeFilter:['data-theme']});
})();
