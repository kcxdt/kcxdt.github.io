// No credentials for GitHub, the timer or Firebase.
import {createRemoteJWKSet, jwtVerify} from 'jose';

const quotes = 'https://kcdt-timer.chovy723.workers.dev/quotes';
const files = new Set(['/', '/index.html', '/stocks.js', '/market-widgets.js', '/xlsx.full.min.js',
  '/version.json', '/updates.json', '/data.json', '/icon-180.png', '/icon-192.png', '/icon-512.png',
  '/og.png', '/manifest.webmanifest']);
const common = {'Cache-Control':'private, no-store', 'Referrer-Policy':'no-referrer',
  'X-Robots-Tag':'noindex, nofollow', 'X-Content-Type-Options':'nosniff', 'X-Frame-Options':'DENY'};
const deny = status => new Response(null, {status, headers:common});
let keys, keyUrl;
function signingKeys(issuer) {
  const url = issuer + '/cdn-cgi/access/certs';
  if (keyUrl !== url) {
    keys = createRemoteJWKSet(new URL(url), {timeoutDuration:4000});
    keyUrl = url;
  }
  return keys;
}

function upstream(url) {
  if (url.pathname === '/quotes') {
    const symbols = url.searchParams.get('s') || '';
    if (!/^[A-Z0-9.^=-]{1,12}(,[A-Z0-9.^=-]{1,12}){0,24}$/.test(symbols)) return;
    const target = new URL(quotes);
    target.searchParams.set('s', symbols);
    if (url.searchParams.get('x') === '1') target.searchParams.set('x', '1');
    return target;
  }
  if (!files.has(url.pathname) && !/^\/(pm|h)\/(index|\d{4}-\d{2}-\d{2})\.json$/.test(url.pathname)
      && !/^\/s\/[A-Za-z0-9.^=-]{1,24}\.json$/.test(url.pathname)) return;
  // A Worker version and its static assets are published together. Never fall back to Pages.
  return new URL(url.pathname === '/' ? '/index.html' : url.pathname, url.origin);
}

// Owner-facing, read-only cutover check. Use the same routes as a browser, never a service token.
async function check(readAsset, sync, quotesBound) {
  const read=async path=>{
    const response=await readAsset(path);
    if(response.status!==200) throw Error('Unavailable');
    return response.json();
  };
  const [version,feed,closes,briefs]=await Promise.all(
    ['/version.json','/updates.json','/h/index.json','/pm/index.json'].map(read));
  const last=days=>{
    if(!Array.isArray(days) || !days.length || !days.every((d,i)=>/^20\d\d-\d\d-\d\d$/.test(d) && (!i||d>days[i-1])))
      throw Error('Invalid archive');
    return days.at(-1);
  };
  const close=last(closes), brief=last(briefs);
  const [h,p,after]=await Promise.all([read('/h/'+close+'.json'),read('/pm/'+brief+'.json'),read('/version.json')]);
  const checks={
    versions:!!version.built && Object.keys(version).every(k=>version[k]===feed[k]&&version[k]===after[k]),
    daily:h.d===close && h.built===version.built && Array.isArray(h.kc),
    premarket:p.d===brief && !!p.t && p.t===version.pm_t,
    volume:Array.isArray(feed.volumeReview?.checked??[]) && (feed.volumeReview?.checked?.length??0)===version.review_n,
    earnings:(feed.earn_live?.t??null)===version.earn_t,
    nq:!!feed.nq?.at && feed.nq.at===version.nq_t && (feed.nq.revision??0)===version.nq_rev,
    calendar:Array.isArray(feed.econ) && feed.econ.length>0 && !!version.econ_checked,
    news:Array.isArray(feed.news) && feed.news.length>0 && !!version.news_checked
  };
  return Response.json({mode:'private assets',matching:Object.values(checks).every(Boolean),checks,
    close,brief,version,publicOrigin:false,quotesBound,sync,cutoverReady:false},{headers:common});
}

export async function preview(request, env, resolveKeys = signingKeys) {
  const url = new URL(request.url);
  if (url.protocol !== 'https:' || url.host !== env.PREVIEW_HOST || !env.PREVIEW_HOST
      || !/^[a-z0-9-]+\.cloudflareaccess\.com$/.test(env.TEAM_DOMAIN || '')
      || !env.ACCESS_AUD || !env.ALLOWED_EMAILS) return deny(403);
  if (!['HEAD','GET'].includes(request.method)) return deny(405);
  const token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (!token) return deny(403);
  const issuer = 'https://' + env.TEAM_DOMAIN;
  let email;
  try {
    const {payload} = await jwtVerify(token, resolveKeys(issuer), {
      algorithms:['RS256'], issuer, audience:env.ACCESS_AUD, requiredClaims:['exp','sub','email']
    });
    const allowed = env.ALLOWED_EMAILS.split(',').map(s=>s.trim().toLowerCase()).filter(Boolean);
    if (typeof payload.email !== 'string' || !allowed.includes(payload.email.toLowerCase())) return deny(403);
    email = payload.email.toLowerCase();
  } catch { return deny(403); }

  const quotesBound = typeof env.KCDT_QUOTES?.fetch === 'function';
  const isQuote = url.pathname === '/quotes';
  if (isQuote ? !quotesBound : typeof env.ASSETS?.fetch !== 'function') return deny(503);
  const readAsset = path => env.ASSETS.fetch(new Request(new URL(path,url.origin),{redirect:'manual'}));
  const sync = env.KCDT_SYNC === 'enabled' ||
    (env.KCDT_SYNC === 'test' && email === env.SYNC_TEST_EMAIL?.trim().toLowerCase());
  if (url.pathname === '/_check' && request.method==='GET') {
    try {return await check(readAsset,sync,quotesBound)} catch {return deny(503)}
  }
  const target = upstream(url);
  if (!target) return deny(404);
  try {
    // Never copy Access, Cookie, Authorization, arbitrary queries or redirects to the origin.
    const res = isQuote
      ? await env.KCDT_QUOTES.fetch(new Request(target,{redirect:'manual',headers:{'Cache-Control':'no-cache'}}))
      : await readAsset(target.pathname);
    if (res.status !== 200) return deny(res.status === 404 ? 404 : 502);
    const type = res.headers.get('content-type') || '';
    if ((isQuote || target.pathname.endsWith('.json')) && !/^application\/json(?:\s*;|$)/i.test(type)) return deny(502);
    const main = url.pathname === '/' || url.pathname === '/index.html';
    if (main !== /^text\/html\b/i.test(type)) return deny(502);
    let body = res.body;
    if (main) {
      const html = await res.text();
      const marker = 'const ACCESS_PREVIEW=false;';
      const userMarker = "const ACCESS_USER_HASH='';";
      const syncMarker = "const ACCESS_SYNC_HASH='';";
      if ([marker,userMarker,syncMarker].some(m=>html.split(m).length !== 2)) return deny(503);
      // Scope remembered sign-ins to the verified visitor, independently of write permission.
      const hash = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(email));
      const id = Array.from(new Uint8Array(hash), b=>b.toString(16).padStart(2,'0')).join('');
      body = html.replace(marker, 'const ACCESS_PREVIEW=true;')
        .replace(userMarker, "const ACCESS_USER_HASH='"+id+"';");
      if (sync) body = body.replace(syncMarker, "const ACCESS_SYNC_HASH='"+id+"';");
    }
    return new Response(request.method === 'HEAD' ? null : body, {headers:{...common,'Content-Type':type}});
  } catch { return deny(502); }
}

export default {fetch(request, env) { return preview(request, env); }};
