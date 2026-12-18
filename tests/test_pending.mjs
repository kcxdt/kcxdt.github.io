import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const html=readFileSync(new URL('../kcdt/template.html',import.meta.url),'utf8');
function part(start,end){
  const a=html.indexOf(start), b=html.indexOf(end,a+1);
  assert.ok(a>=0 && b>a);
  return html.slice(a,b);
}
const state={earlyCloses:['2026-12-24']};
let clock='2026-12-18T09:29:00';
const {pendingDate,eNext}=new Function('D','nyNow','ymd',[
  part('const eDone =','const edcsv ='),part('const pendingDate =','function earnings()'),
  'return {pendingDate,eNext}'
].join('\n'))(state,()=>new Date(clock),()=>clock.slice(0,10));
const row={edate:'2026-12-18',etime:'bmo',erep:'2026-09-23'};
assert.equal(eNext(row),true);
assert.equal(pendingDate(row),null);
clock='2026-12-18T09:30:00';
assert.equal(eNext(row),false);
assert.equal(pendingDate(row),row.edate);
assert.equal(pendingDate({...row,erep:row.edate}),null);
assert.equal(pendingDate({...row,edend:'2026-12-21'}),null);
assert.equal(pendingDate({eold:'2026-12-17'}),'2026-12-17');
clock='2026-12-24T12:59:00';
assert.equal(pendingDate({eold:'2026-12-17',edate:'2027-03-19'}),'2026-12-17');
assert.equal(pendingDate({eold:'2026-12-17',edate:'2027-03-19',erep:'2026-12-18'}),null);
const half={edate:'2026-12-24',etime:'amc'};
assert.equal(pendingDate(half),null);
clock='2026-12-24T13:00:00';
assert.equal(pendingDate(half),half.edate);
const data={econ:[{hol:{}},{official:'BLS',checkedAt:'2026-12-16T21:51:19Z'}],econ_checked:'2026-12-18T16:00:00Z',econ_retained:1};
const calendar=new Function('D','hkFmt',part('function econSources','function econCheck')+'return {econStamp,econSources}')(data,x=>x);
assert.deepEqual(calendar.econSources(),['bls','nasdaq']);
assert.match(calendar.econStamp(),/2026-12-16.*2026-12-18.*沿用 1/);
console.log('Pending earnings, early close and calendar freshness passed');
