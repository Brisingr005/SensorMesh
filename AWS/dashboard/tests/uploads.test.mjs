import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {bindUpload, checkFile, uploadPage} from '../public/uploads.mjs';

test('file chooser accepts readings exports and rejects empty, oversized or unsupported files', () => {
  for (const name of ['run.CsV','report.json']) checkFile({name,size:524288});
  for (const f of [{name:'a.js',size:12},{name:'a.csv',size:0},{name:'a.json',size:524289}]) {
    assert.throws(() => checkFile(f));
  }
  assert.match(uploadPage(), /input id="readings-file" type="file"/);
});

test('submit sends selected content with user token; poll displays actual returned result', async t => {
  const items = Object.fromEntries(['form','picker','submit','info','progress','report','save'].map(k=>[k,{}]));
  const controls={'#upload-form':items.form,'#upload-message':items.info,'#upload-progress':items.progress,
    '#upload-report':items.report,'#save-evaluation':items.save,input:items.picker,button:items.submit};
  for (const item of Object.values(items)) item.querySelector = k => controls[k];
  items.report.replaceChildren=()=>{items.report.innerHTML='';};
  const timers=[];
  t.mock.method(globalThis,'setTimeout', (fn,ms)=>{if(ms===4000) timers.push(fn);return 1;});
  let stored='';
  const storage=Object.getOwnPropertyDescriptor(globalThis,'localStorage');
  Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{
    getItem:()=>stored,setItem:(_,v)=>{stored=v;},removeItem:()=>{stored='';}}});
  t.after(()=>{if(storage) Object.defineProperty(globalThis,'localStorage',storage);else delete globalThis.localStorage;});
  const content=await readFile(new URL('./fixtures/readings.csv',import.meta.url), 'utf8');
  const detail={at:'2026-01-01T12:00:00Z',status:'NORMAL',security:'NONE',fire:false,score:0,
    reasons:['Both sensors agree'],baseline:'NORMAL'};
  const report={strongest_security:detail,final:detail,first_fire:null,peak_score:0,rows:42,
    start:detail.at,end:detail.at,transitions:[detail],transition_count:1};
  const calls=[];
  t.mock.method(globalThis,'fetch', async (path, o)=>{
    calls.push(path);
    assert.equal(o.headers.Authorization,'Bearer token');
    if(o.method==='POST'){
      const body=JSON.parse(o.body);
      assert.equal(body.content,content);assert.equal(body.file_name,'readings.csv');
      assert.equal(body.job_id,stored);
      return {ok:true,json:async()=>({job_id:stored,file_name:'readings.csv',status:'queued'})};
    }
    return {ok:true,json:async()=>({job_id:stored,file_name:'readings.csv',status:'completed',result:report})};
  });
  const unmount=bindUpload(items.form,{enabled:true,accountKey:'test',accessToken:()=> 'token',download(){}});
  items.picker.files=[{name:'readings.csv',size:content.length,arrayBuffer:async()=>new TextEncoder().encode(content)}];
  items.picker.onchange();
  assert.equal(items.submit.disabled,false);
  await items.form.onsubmit({preventDefault(){}});
  assert.match(items.progress.textContent,/Queued/);
  await timers[0]();
  assert.deepEqual(calls,['/api/jobs','/api/jobs/'+stored]);
  assert.match(items.report.innerHTML,/Both sensors agree/);
  assert.match(items.progress.textContent,/Evaluated on the Pi/);
  unmount();
});
