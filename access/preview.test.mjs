import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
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
const run=(req,send,config=env)=>preview(req,config,url=>{assert.equal(url,issuer);return publicKey},send);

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

test('Only selected public files and quotes use a fixed upstream with no user credentials',async()=>{
  const calls=[];
  const send=async(url,opts)=>{
    calls.push(url);
    assert.equal(opts.redirect,'manual');
    assert.deepEqual(opts.headers,{'Cache-Control':'no-cache'});
    return new Response('{}',{headers:{'Content-Type':'application/json','Set-Cookie':'must not forward'}});
  };
  for(const path of ['/s/BRK-B.json?v=123&email=secret','/quotes?s=NVDA,TSLA&x=1&email=secret']){
    const res=await run(request(path),send);
    assert.equal(res.status,200);
    assert.equal(res.headers.get('set-cookie'),null);
    assert.match(res.headers.get('cache-control'),/no-store/);
  }
  assert.deepEqual(calls,['https://kcxdt.github.io/s/BRK-B.json?v=123',
    'https://kcdt-timer.chovy723.workers.dev/quotes?s=NVDA%2CTSLA&x=1']);
  for(const path of ['/other','/quotes?s=','/quotes?s=NVDA%26x','/h/test.json']){
    assert.equal((await run(request(path),send)).status,404);
  }
  assert.equal((await run(request('/',token,'POST'),send)).status,405);
  assert.equal(calls.length,2);
});

test('Staging never loads an unmarked, write-enabled or redirected page',async()=>{
  const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
  const origin=text=>async()=>new Response(text,{headers:{'Content-Type':'text/html'}});
  for(const page of ['unrelated',html+html]){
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
  assert.equal(result.matching,true);
  assert.equal(result.cutoverReady,false);
  files['/updates.json'].nq.revision=0;
  assert.equal((await check()).matching,false);
  assert.equal((await run(request('/_check'),async()=>new Response('no',{status:404}))).status,503);
});
