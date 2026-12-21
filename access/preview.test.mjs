import {test} from 'node:test';
import assert from 'node:assert/strict';
import {existsSync, readFileSync, readdirSync} from 'node:fs';
import {SignJWT, generateKeyPair} from 'jose';
import {preview} from './worker.mjs';

const env = {TEAM_DOMAIN:'team.cloudflareaccess.com', ACCESS_AUD:'preview-id',
  PREVIEW_HOST:'preview.example.com', ALLOWED_EMAILS:'owner@example.org'};
const {publicKey, privateKey}=await generateKeyPair('RS256');
const issuer='https://'+env.TEAM_DOMAIN;
const sign=(claims={},key=privateKey)=>new SignJWT({iss:issuer,aud:[env.ACCESS_AUD],sub:'test-user',
  exp:Math.floor(Date.now()/1000)+300,email:'Owner@example.org',...claims})
  .setProtectedHeader({alg:'RS256'}).sign(key);
const token=await sign();
const request=(path,t=token,method='GET')=>new Request('https://'+env.PREVIEW_HOST+path,{method,headers:{
  'Cf-Access-Jwt-Assertion':t, 'Cf-Access-Authenticated-User-Email':'owner@example.org',
  Cookie:'private-cookie',Authorization:'private-header'}});
const run=(req,send,config=env)=>preview(req,{
  ASSETS:{fetch:r=>send(r.url,r)}, ...config
},url=>{assert.equal(url,issuer);return publicKey});

test('All routes require a signed, current application token and exact allowlisted email',async()=>{
  const other=await generateKeyPair('RS256');
  let hits=0;
  const blocked=async r=>{const res=await run(r,()=>{hits++});assert.equal(res.status,403)};
  for (const path of ['/','/_check','/data.json','/pm/index.json','/h/2026-12-18.json','/s/NVDA.json','/quotes?s=NVDA']){
    await blocked(request(path,''));
    await blocked(request(path,await sign({email:'other@example.org'})));
  }
  for(const bad of [{exp:1},{exp:undefined},{iss:'https://other.cloudflareaccess.com'},{aud:['other']},
    {email:undefined},{email:'owner@example.org.test'},{nbf:4102444800}]){
    await blocked(request('/',await sign(bad)));
  }
  await blocked(request('/',await sign({},other.privateKey)));
  for(const k of Object.keys(env)){
    assert.equal((await run(request('/'),()=>{hits++},{...env,[k]:''})).status,403);
  }
  assert.equal(hits,0);
});

test('Only selected files and quotes reach their respective bindings, with no user credentials',async()=>{
  const calls=[];
  const send=async(url,opts)=>{
    calls.push(url);
    assert.equal(opts.redirect,'manual');
    assert.deepEqual([...opts.headers.keys()],url.includes('/quotes?')?['cache-control']:[]);
    return new Response('{}',{headers:{'Content-Type':'application/json','Set-Cookie':'must not forward'}});
  };
  for(const path of ['/s/BRK-B.json?v=123&email=secret','/quotes?s=NVDA,TSLA&x=1&email=secret']){
    const res=await run(request(path),send,{...env,KCDT_QUOTES:{fetch:r=>send(r.url,r)}});
    assert.equal(res.status,200);
    assert.equal(res.headers.get('set-cookie'),null);
    assert.match(res.headers.get('cache-control'),/no-store/);
  }
  assert.deepEqual(calls,['https://preview.example.com/s/BRK-B.json',
    'https://kcdt-timer.chovy723.workers.dev/quotes?s=NVDA%2CTSLA&x=1']);
  for(const path of ['/other','/quotes?s=','/quotes?s=NVDA%26x','/h/test.json']){
    assert.equal((await run(request(path),send,{...env,KCDT_QUOTES:{fetch:send}})).status,404);
  }
  assert.equal((await run(request('/',token,'POST'),send)).status,405);
  assert.equal(calls.length,2);
});

test('Missing private bindings and invalid quote responses fail closed',async()=>{
  const quote=request('/quotes?s=NVDA');
  assert.equal((await run(quote,()=>Response.json({}))).status,503);
  for(const path of ['/','/data.json','/_check']){
    assert.equal((await run(request(path),null,{...env,ASSETS:null})).status,503);
  }
  for(const res of [new Response('login'),Response.redirect('https://example.org/')]){
    assert.equal((await run(quote,null,{...env,KCDT_QUOTES:{fetch:()=>res}})).status,502);
  }
});

test('Private cloud writes need an explicit mode and the same verified Google account',async()=>{
  const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
  const allowed=new Function(html.slice(html.indexOf('async function accessEmailHash'),html.indexOf('function previewDB('))+
    'return sameAccessUser')();
  for(const [mode,address,enabled] of [[undefined,'',false],['yes','',false],['test','',false],
      ['test','other@example.org',false],['test','OWNER@example.org',true],['enabled','',true]]){
    const config={...env,KCDT_SYNC:mode,SYNC_TEST_EMAIL:address};
    const response=await run(request('/'),()=>new Response(html,{headers:{'Content-Type':'text/html'}}),config);
    const page=await response.text();
    const identity=page.match(/const ACCESS_USER_HASH='([0-9a-f]{64})';/)[1];
    const hash=page.match(/const ACCESS_SYNC_HASH='([0-9a-f]*)';/)[1];
    assert.equal(await allowed({email:'OWNER@example.org',emailVerified:true},identity),true);
    assert.equal(hash,enabled?identity:'');
    assert.ok(!page.toLowerCase().includes('owner@example.org'));
    assert.equal(await allowed({email:'OWNER@example.org',emailVerified:true},hash),enabled);
    assert.equal(await allowed({email:'owner@example.org',emailVerified:false},hash),false);
    assert.equal(await allowed({email:'other@example.org',emailVerified:true},hash),false);
  }
});

test('Staging never loads an unmarked, write-enabled or redirected page',async()=>{
  const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
  const origin=text=>async()=>new Response(text,{headers:{'Content-Type':'text/html'}});
  for(const page of ['unrelated',html+html,html.replace("const ACCESS_USER_HASH='';",'')]){
    assert.equal((await run(request('/'),origin(page))).status,503);
  }
  const response=await run(request('/'),origin(html));
  assert.equal(response.status,200);
  const s=await response.text();
  assert.match(s,/const ACCESS_PREVIEW=true;/);
  assert.doesNotMatch(s,/const ACCESS_PREVIEW=false;/);
  assert.equal((await run(request('/'),async()=>Response.redirect('https://example.com/'))).status,502);
  assert.equal((await run(request('/stocks.js'),origin(html))).status,502);
});

test('Snapshot check detects a mixed build and never authorizes a cutover',async()=>{
  const day='2026-12-18', version={built:'close',pm_t:'morning',review_n:0,earn_t:null,
    nq_t:'time',nq_rev:1,econ_checked:'time',news_checked:'time'};
  const files={'/version.json':version,'/updates.json':{...version,nq:{at:'time',revision:1},econ:[{}],news:[{}]},
    '/h/index.json':[day],'/pm/index.json':[day],['/h/'+day+'.json']:{d:day,built:'close',kc:[]},
    ['/pm/'+day+'.json']:{d:day,t:'morning'}};
  const check=async()=> (await run(request('/_check'),async url=>Response.json(files[new URL(url).pathname]))).json();
  const result=await check();
  assert.equal(result.publicOrigin,false);
  assert.equal(result.sync,false);
  assert.equal(result.quotesBound,false);
  assert.equal(result.matching,true);
  assert.equal(result.cutoverReady,false);
  files['/updates.json'].nq.revision=0;
  assert.equal((await check()).matching,false);
  assert.equal((await run(request('/_check'),async()=>new Response('no',{status:404}))).status,503);
});

const saved=new URL('../site/',import.meta.url);
test('Signed private site serves the full snapshot with Pages offline',{skip:!existsSync(saved)},async()=>{
  const asset=async url=>{
    const name=new URL(url).pathname.slice(1);
    const type=name.endsWith('.html')?'text/html':name.endsWith('.json')?'application/json':'application/octet-stream';
    return new Response(readFileSync(new URL(name,saved)),{headers:{'content-type':type}});
  };
  const home=await run(request('/'),asset);
  assert.equal(home.status,200);
  assert.match(await home.text(),/const ACCESS_PREVIEW=true;/);
  const check=await (await run(request('/_check'),asset)).json();
  assert.equal(check.publicOrigin,false);
  assert.equal(check.matching,true);
  let count=0;
  for(const entry of readdirSync(saved,{recursive:true,withFileTypes:true})){
    if(!entry.isFile()) continue;
    const dir=entry.parentPath.replaceAll('\\','/').split('/').filter(Boolean).at(-1);
    const path='/'+(dir==='site'?'':dir+'/')+entry.name;
    const res=await run(request(path+'?v=test'),asset);
    assert.equal(res.status,200,path);
    assert.match(res.headers.get('cache-control'),/private, no-store/);
    assert.ok((await res.arrayBuffer()).byteLength>0,path);
    count++;
  }
  assert.ok(count>1000);
  console.log('Protected files verified:',count);
});
