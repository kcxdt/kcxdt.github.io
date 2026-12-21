import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
const helpers=html.slice(html.indexOf('async function accessEmailHash('),html.indexOf('function previewDB('));
const make=new Function('ACCESS_PREVIEW','fetch','FB_CONFIG',helpers+
  'return {accessEmailHash,accessIdentity,sameAccessUser,loginApp}');
const config={projectId:'demo-test'};
const init=(options,name)=>({options,name});
const sdk={
  getAuth:app=>({app,standard:true}), initializeAuth:(app,settings)=>({app,...settings}),
  indexedDBLocalPersistence:'indexed', browserLocalPersistence:'local',
  browserSessionPersistence:'session', inMemoryPersistence:'memory',browserPopupRedirectResolver:'popup'
};
const email='test@example.org';
const hash=await make(true,null,config).accessEmailHash(email);

test('Old mirror resolves the Access identity from its own origin without caching',async()=>{
  const auth=make(true,async (path,opts)=>{
    assert.equal(path,'/cdn-cgi/access/get-identity');
    assert.equal(opts.credentials,'same-origin');
    assert.equal(opts.redirect,'manual');
    assert.equal(opts.cache,'no-store');
    return Response.json({email:'TEST@EXAMPLE.ORG'});
  },config);
  const id=await auth.accessIdentity();
  assert.equal(id,hash);
  assert.ok(await auth.sameAccessUser({email,emailVerified:true},id));
  assert.ok(!await auth.sameAccessUser({email,emailVerified:false},id));
  assert.ok(!await auth.sameAccessUser({email:'different@example.org',emailVerified:true},id));
});

test('Invalid Access responses never restore a default Firebase session',async()=>{
  for(const response of [Response.json({}),new Response('login'),Response.redirect('https://example.org/'),
    new Response(null,{status:403}),new Response(null,{status:503}),{type:'opaqueredirect'}]){
    const auth=make(true,async()=>response,config);
    const id=await auth.accessIdentity().catch(()=>'');
    assert.equal(id,'');
    assert.throws(()=>auth.loginApp(init,sdk,id),/Missing Access/);
  }
});

test('Private sessions persist per identity independently of write permissions',async()=>{
  const auth=make(true,null,config);
  const first=auth.loginApp(init,sdk,hash);
  assert.deepEqual(first.auth.persistence,['indexed','local','session','memory']);
  assert.equal(first.auth.popupRedirectResolver,'popup');
  const again=auth.loginApp(init,sdk,await auth.accessEmailHash(email.toUpperCase()));
  assert.equal(first.app.name,again.app.name);
  assert.notEqual(first.app.name,auth.loginApp(init,sdk,await auth.accessEmailHash('other@example.org')).app.name);
  assert.equal(first.app.options,config);
  assert.ok(!first.app.name.includes(email));
  assert.ok(!first.auth.standard);
});

test('Original site keeps the default Firebase app, persistence and account',()=>{
  const {auth,app}=make(false,null,config).loginApp(init,sdk,'');
  assert.equal(app.name,undefined);
  assert.equal(app.options,config);
  assert.equal(auth.standard,true);
});

test('A returning background tab rechecks the Access account and ignores transient network errors',async()=>{
  const part=html.slice(html.indexOf('async function initLogin(){'),html.indexOf('  setTimeout(authGiveUp, 15000)'));
  const start=new Function('ACCESS_USER_HASH','document','window','location','accessIdentity','$','wlMsg',`
    const ACCESS_PREVIEW=true, FB_CONFIG={}; let accessUser='';
    ${part}
    }
    return initLogin();
  `);
  const events={}, view={addEventListener:(key,fn)=>{events[key]=fn}};
  let reloads=0, calls=0, current=hash;
  const location={reload:()=>reloads++};
  const read=async()=>{calls++;if(current===null) throw Error('offline');return current};
  await start(hash,view,view,location,read);
  assert.equal(calls,0);
  await Promise.all([events.visibilitychange(),events.focus()]);
  assert.equal(calls,1);
  assert.equal(reloads,0);
  view.hidden=true;
  await events.visibilitychange();
  assert.equal(calls,1);
  view.hidden=false;
  current=null;
  await events.focus();
  assert.equal(reloads,0);
  current='changed';
  await events.visibilitychange();
  assert.equal(reloads,1);
  const retry={};
  await start('',view,view,location,async()=>'',()=>retry,()=>{});
  assert.equal(retry.hidden,false);
  assert.equal(typeof retry.onclick,'function');
});
