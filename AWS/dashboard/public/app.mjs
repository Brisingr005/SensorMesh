import {icon} from './icons.mjs';
import {CognitoAuth} from './auth.mjs';
import {uploadPage,bindUpload} from './uploads.mjs';
import {escapeHtml as esc,fromLive,fromJob,exportDocument,documentCsv} from './data.mjs';
import {badge,dateTime,overview,readings,incidents,reports,status,sidebarHealth,waiting} from './views.mjs';

const app=document.querySelector('#app');
const titles={overview:'Monitoring overview',incidents:'Incidents',reports:'Reports',readings:'Sensor readings',upload:'Upload CSV/JSON',status:'System status'};
let config, auth, authenticated=false, username='', live=null, file=null, source='pi', error='';
let leaveUpload=()=>{}, epoch=0, livePending=false, page='overview', readPage=0, selected='', query='', saved=[];
const brand=()=>'<img src="assets/mark.svg" alt="" class="brand-mark"><span>SensorMesh</span>';
const account=()=>config.auth.clientId+'.'+username.toLowerCase();
function unmountUpload(){leaveUpload();leaveUpload=()=>{};}
function storage(key,value){
  try {
    const full='sensormesh.source.'+account()+'.'+key;
    if(value===undefined) return localStorage.getItem(full);
    if(value) localStorage.setItem(full,value); else localStorage.removeItem(full);
  } catch {}
}
function showLogin(error=''){
 unmountUpload();
 const newPassword=!!auth?.challenge;
 app.innerHTML=`<main class="login-page"><div class="mesh-decoration" aria-hidden="true"><svg viewBox="0 0 600 900"><g fill="none" stroke="currentColor"><path d="M0 90 140 160 30 290 230 390 70 520 270 660 90 820M140 160 360 220 230 390 440 520 270 660 500 790M0 440 70 520 0 720M30 290 0 90M360 220 440 520"/></g><g fill="currentColor">${[[140,160],[30,290],[230,390],[70,520],[270,660],[90,820],[360,220],[440,520]].map(([x,y])=>`<circle cx="${x}" cy="${y}" r="6"/>`).join('')}</g></svg></div><section class="login-card"><div class="brand">${brand()}</div><h1>${newPassword?'Set your password':'Welcome back'}</h1><p>${newPassword?'Your AWS administrator issued a temporary password.':'Sign in to your monitoring workspace'}</p><form id="login-form"><label for="username">Username</label><input id="username" name="username" autocomplete="username" required maxlength="128" value="${esc(username)}" ${newPassword?'readonly':''} placeholder="Enter your username"><label for="password">${newPassword?'New password':'Password'}</label><div class="password-field"><input id="password" name="password" type="password" autocomplete="${newPassword?'new-password':'current-password'}" required ${newPassword?'minlength="12"':''} placeholder="Enter your password"><button type="button" id="toggle-password" class="icon-button" aria-label="Show password">${icon('eye')}</button></div>${newPassword?'<small>At least 12 characters, including uppercase, lowercase, a number and a symbol.</small>':''}<div id="login-error" class="form-error" role="alert">${esc(error)}</div><button class="button primary login-submit" type="submit">${newPassword?'Set password and sign in':'Sign in'} ${icon('arrow')}</button></form><div class="login-note">Credentials are managed by your AWS administrator.</div></section><footer>SensorMesh <span>·</span> IoT security monitoring</footer></main>`;
 document.querySelector('#toggle-password').onclick=e=>{const input=document.querySelector('#password');input.type=input.type==='password'?'text':'password';e.currentTarget.setAttribute('aria-label',input.type==='password'?'Show password':'Hide password');};

 document.querySelector('#login-form').onsubmit=async event=>{event.preventDefault();username=event.target.username.value.trim();const password=event.target.password.value;const button=event.target.querySelector('[type=submit]');button.disabled=true;button.textContent='Signing in…';try{const state=newPassword?await auth.setInitialPassword(password):await auth.login(username,password);event.target.password.value='';if(state==='NEW_PASSWORD_REQUIRED'){showLogin();return;}startSession();}catch(error){showLogin(['NotAuthorizedException','UserNotFoundException'].includes(error.code)?'The username or password is incorrect.':error.message);}};
}

function download(name,content,type){const url=URL.createObjectURL(new Blob([content],{type}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}

function printReport(report){const frame=document.createElement('iframe');frame.className='print-frame';frame.title='Printable report';document.body.append(frame);frame.contentDocument.open();frame.contentDocument.write(`<!doctype html><html><head><title>SensorMesh report</title><style>body{font:14px Arial;padding:32px;color:#13243a}h1{color:#087e78}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:11px monospace}small{color:#555}</style></head><body><h1>SensorMesh incident report</h1><small>SensorMesh · Pi evaluation</small><pre>${esc(JSON.stringify(report,null,2))}</pre></body></html>`);frame.contentDocument.close();frame.contentWindow.focus();frame.contentWindow.print();setTimeout(()=>frame.remove(),60000);}

function endSession(message=''){
  epoch++;authenticated=false;livePending=false;live=file=null;source='pi';saved=[];selected=query=error='';readPage=0;
  unmountUpload();auth.session=null;showLogin(message);
}
async function request(path){
  const res=await fetch(path,{headers:{Authorization:'Bearer '+auth.session.AccessToken},cache:'no-store',signal:AbortSignal.timeout(12000)});
  if(!res.ok){const err=new Error('Service unavailable ('+res.status+').');err.status=res.status;throw err;}
  return res.json();
}
async function refreshLive(){
  if(!authenticated||livePending)return;
  const session=epoch;livePending=true;
  try{
    const reply=await request('/api/live');
    if(session!==epoch)return;
    live=fromLive(reply.live);error='';
  }catch(e){
    if(session!==epoch)return;
    if(e.status===401){endSession('Your session expired. Sign in again.');return;}
    error='Could not refresh the Pi feed. Retrying…';
  }finally{
    if(session===epoch){livePending=false;updateLiveView();}
  }
}
function useFile(job,activate){
  const data=fromJob(job);if(!data)return;
  const changed=file?.jobId!==data.jobId;
  file=data;
  if(activate || changed){source='upload';readPage=0;selected='';storage('selected',data.jobId);}
}
async function startSession(){
  authenticated=true;const session=++epoch;
  const id=storage('selected');
  render();refreshLive();
  if(!/^[0-9a-f-]{36}$/.test(id||''))return;
  try{
    const job=await request('/api/jobs/'+encodeURIComponent(id));
    if(session===epoch&&storage('selected')===id&&job.status==='completed'){useFile(job,true);if(page!=='upload')render();}
  }catch(e){if(session===epoch&&e.status===404)storage('selected','');}
}
function updateLiveView(){
  const box=document.querySelector('#health');if(box)box.innerHTML=sidebarHealth(live);
  if(page==='upload')return;
  const tag=document.activeElement?.tagName;
  if(['SELECT','INPUT'].includes(tag)||page==='reports'&&document.querySelector('#report-form'))return;
  if(source==='pi' || page==='status') paint();
}
function active(){return source==='upload'?file:live;}
function reportFile(r){
  if(r.format==='pdf')return printReport(r.doc);
  if(r.format==='csv')download(r.name,documentCsv(r.doc),'text/csv;charset=utf-8');
  else download(r.name,JSON.stringify(r.doc,null,2),'application/json');
}
function paint(){
  const data=active(),content=document.querySelector('#page-content');
  if(!content)return;
  const summary=document.querySelector('#source-info');
  summary.textContent=page==='upload'?'':page==='status'?'Live Pi':data ? (data.source==='pi'?'Live Pi':'Uploaded · '+data.name)+' · '+dateTime(data.at):'Waiting for Pi data';
  document.querySelector('#feed-warning').textContent=page!=='upload'&&(source==='pi'||page==='status')?error:'';
  const contentFor=()=>{switch(page){
    case 'status':return status(live);
    case 'upload':return uploadPage();
    default:if(!data)return waiting(error);
    switch(page){
      case 'overview':return overview(data,live);
      case 'incidents':return incidents(data,selected,query);
      case 'readings':return readings(data,readPage);
      case 'reports':return reports(data,saved);
    }
  }};
  content.innerHTML=contentFor();
}
function render(){
  unmountUpload();if(!authenticated){showLogin();return;}
  const key=location.hash.slice(1);page=Object.hasOwn(titles,key)?key:'overview';
  const nav=k=>k==='upload'?titles[k]:k[0].toUpperCase()+k.slice(1);
  app.innerHTML=`<div class="workspace"><aside class="sidebar"><a class="brand" href="#overview">${brand()}</a><nav aria-label="Main navigation">${Object.keys(titles).filter(k=>k!=='status').map(k=>`<a href="#${k}" class="nav-item ${page===k?'active':''}">${icon(k)}<span>${nav(k)}</span></a>`).join('')}</nav>
  <a href="#status" class="sidebar-status ${page==='status'?'active':''}"><div class="eyebrow">Device status</div><div id="health">${sidebarHealth(live)}</div></a><button class="logout" id="logout">${icon('logout')}Sign out</button></aside>
  <main class="main"><header class="topbar"><button id="menu" class="icon-button mobile-menu" aria-label="Toggle navigation">${icon('menu')}</button><span class="breadcrumb">Workspace / ${nav(page)}</span><div class="topbar-right"><span class="user-name">${esc(username)}</span></div></header>
  <div class="content"><div class="page-heading"><h1>${titles[page]}</h1><span id="source-info" class="last-update"></span></div>
  ${file&&!['status','upload'].includes(page)?`<div class="filter-bar"><button class="button outline" data-act="source">${source==='upload'?'Return to live Pi':'View uploaded recording'}</button></div>`:''}
  <p id="feed-warning" role="status"></p><div id="page-content"></div></div></main></div>`;
  paint();
  if(page==='upload')leaveUpload=bindUpload(document.querySelector('#page-content'),{
    enabled:config.uploadsEnabled===true,accountKey:account(),accessToken:()=>auth.session?.AccessToken,download,
    onCompleted:job=>useFile(job,false),onView:job=>{useFile(job,true);location.hash='overview';}});
  document.querySelector('#menu').onclick=()=>document.querySelector('.sidebar').classList.toggle('open');
  document.querySelector('#logout').onclick=()=>{const signout=auth.logout();endSession();return signout;};
}
app.addEventListener('click',e=>{
  if(!authenticated)return;
  const b=e.target.closest('button');if(!b)return;
  const data=active();
  if(b.dataset.event){selected=b.dataset.event;paint();return;}
  if(b.dataset.downloadEvent){
    const incident=data.incidents.find(i=>i.id===b.dataset.downloadEvent);
    const {readings:observations,...info}=incident;
    const doc={schema_version:1,source:data.source,incident:info,readings:observations};
    download('sensormesh-incident.json',JSON.stringify(doc,null,2),'application/json');return;
  }
  if(b.dataset.saved!==undefined){reportFile(saved[Number(b.dataset.saved)]);return;}
  switch(b.dataset.act){
    case 'source':source=source==='pi'?'upload':'pi';storage('selected',source==='upload'?file.jobId:'');readPage=0;selected='';render();break;
    case 'prev':readPage=Math.max(0,readPage-1);paint();break;
    case 'next':readPage++;paint();break;
    case 'csv':case 'json':reportFile({name:'sensormesh-readings.'+b.dataset.act,format:b.dataset.act,doc:{readings:data.readings}});break;
  }
});
app.addEventListener('submit',e=>{
  if(!authenticated)return;
  if(e.target.id==='incident-filter'){e.preventDefault();query=new FormData(e.target).get('query');paint();}
  if(e.target.id!=='report-form')return;
  e.preventDefault();
  const f=new FormData(e.target),data=active(),format=f.get('format'),type=f.get('type');
  const doc=type==='readings'?{schema_version:1,source:data.source,readings:data.readings}:exportDocument(data);
  const date=f.get('date');
  if(date){
    // Filter source data using UTC record time. A recording verdict describes the full recording.
    if(type==='evaluation' && date!==new Date(data.at).toISOString().slice(0,10)){
      document.querySelector('#feed-warning').textContent='This verdict was recorded on '+new Date(data.at).toISOString().slice(0,10)+' UTC.';return;
    }
    if(type==='readings')doc.readings=doc.readings.filter(r=>new Date(r.timestamp_utc).toISOString().startsWith(date));
  }
  if(!doc.readings.length && (type==='readings'||format==='csv')){
    document.querySelector('#feed-warning').textContent='No measurements are available for this export.';return;
  }
  const name='SensorMesh-'+type+'-'+(saved.length+1)+'.'+format;
  const r={doc,name,format};saved.unshift(r);reportFile(r);paint();
});
window.addEventListener('hashchange',()=>{if(authenticated)render();});
setInterval(()=>{
  if(!authenticated)return;
  if(Date.now()>=auth.session.expiresAt){endSession('Your session expired. Sign in again.');return;}
  if(!document.hidden)refreshLive();
},5000);
try{
  const response=await fetch('./config.json',{cache:'no-store'});
  if(!response.ok)throw new Error('Configuration could not be loaded.');
  config=await response.json();auth=new CognitoAuth(config.auth||{});showLogin();
}catch(e){app.innerHTML='<main class="boot"><h1>SensorMesh</h1><p>'+esc(e.message)+'</p></main>';}
