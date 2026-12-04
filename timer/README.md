# KCDT timer

The public Pages build now runs through `.github/workflows/public-pages.yml`.
Deploy this version of `worker.js` to the **existing** Cloudflare Worker to retire its
old public Yahoo quote endpoint and legacy workflow dispatches. A GitHub Pages deployment
does not update an independently deployed Worker. After deploying, GET /quotes?s=AAPL
must return HTTP 410. The replacement Worker requires no secrets or cron triggers.
