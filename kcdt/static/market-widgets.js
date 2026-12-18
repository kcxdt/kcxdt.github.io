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
      const locale = type === 'news' ? 'en' : 'zh_TW';
      const config = {colorTheme:theme, isTransparent:true, width:'100%', height:'100%',
        utm_source:location.hostname, utm_medium:'widget', utm_campaign:name};
      if (type === 'news') Object.assign(config,{feedMode:'market', market:'stock', displayMode:'regular'});
      else Object.assign(config,{importanceFilter:'0,1', countryFilter:'us'});
      // Only the provider's HTTPS origin runs scripts. A sandboxed srcdoc
      // inheriting this site's origin would expose local account storage.
      frame.sandbox.add('allow-same-origin');
      frame.src = 'https://www.tradingview-widget.com/embed-widget/' + name +
        '/?locale=' + locale + '#' + encodeURIComponent(JSON.stringify(config));
    }
    const link = document.createElement('a');
    link.href = url;
    link.textContent = title;
    if (type !== 'earnings') link.className = 'tradingview-widget-copyright';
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
