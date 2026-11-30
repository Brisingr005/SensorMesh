import {icon} from './icons.mjs';
import {escapeHtml as esc, deviceState, lastReading} from './data.mjs';

export const label = s => String(s ?? 'Unavailable').replaceAll('_',' ').toLowerCase();
export const dateTime = s => Number.isFinite(Date.parse(s)) ? new Date(s).toLocaleString() : 'Unavailable';
export const badge = (s,tone='muted') => `<span class="badge ${tone}">${esc(s)}</span>`;
const roles = [['secure','Protected'],['bait','Bait']];
const flame = n => n === 1 ? 'Detected' : n === 0 ? 'No flame' : 'Unavailable';
const value = (x,unit) => Number.isFinite(x) ? esc(x)+'<small>'+unit+'</small>' : '—';
const empty = s => `<section class="card empty"><p>${esc(s)}</p></section>`;
const stamp = s => `<time>${esc(dateTime(s))}</time>`;
const action = (text, name) => `<button type="button" class="button outline" data-act="${name}">${text}</button>`;
const reasonList = a => (a ?? []).map(r=>`<li>${esc(r)}</li>`).join('');

function connectionStatus(live, role) {
  const state = deviceState(live, role);
  return state === 'Reporting' || state === 'Fresh' ? 'Online' : 'Offline';
}

export function sidebarHealth(live) {
  return [['pi','Pi'],...roles].map(([key,name])=>{
    const state=connectionStatus(live,key);
    return `<span><i class="dot ${state==='Online'?'green':'gray'}"></i>${name} · ${state}</span>`;
  }).join('');
}

function chart(rows,field) {
  const isFlame = field === 'flame';
  const valid=rows.filter(r=>Number.isFinite(r[field]) && Number.isFinite(Date.parse(r.timestamp_utc)));
  if (!valid.length) return '<p class="muted">No recorded values.</p>';
  const times=valid.map(r=>Date.parse(r.timestamp_utc)), vals=valid.map(r=>r[field]);
  const start=Math.min(...times), end=Math.max(...times);
  const low=isFlame?0:Math.floor(Math.min(...vals))-1, high=isFlame?1:Math.ceil(Math.max(...vals))+1;
  const x=t=>48+635*(end===start?0.5:(t-start)/(end-start));
  const y=v=>130-112*(v-low)/(high-low);
  const ticks=isFlame?[0,1]:[low,(high+low)/2,high];
  const grid=ticks.map(n=>`<line x1="48" x2="683" y1="${y(n)}" y2="${y(n)}"/><text x="40" y="${y(n)+4}" text-anchor="end">${n}</text>`).join('');
  const traces=roles.map(([role])=>{
    const series=rows.filter(r=>r.device===role).sort((a,b)=>Date.parse(a.timestamp_utc)-Date.parse(b.timestamp_utc));
    let prev, path='',points='';
    for (const r of series) {
      const t=Date.parse(r.timestamp_utc),v=r[field];
      if(!Number.isFinite(v)||!Number.isFinite(t)){prev=undefined;continue;}
      const px=x(t).toFixed(1),py=y(v).toFixed(1);
      path += prev === undefined || t-prev>10000 ? ` M${px} ${py}` : isFlame ? ` H${px} V${py}` : ` L${px} ${py}`;
      points+=`<circle cx="${px}" cy="${py}" r="1.5"/>`;
      prev=t;
    }
    return `<g class="trace ${role}-trace"><path fill="none" d="${path}"/>${points}</g>`;
  }).join('');
  return `<svg class="chart" viewBox="0 0 710 155" role="img" aria-label="${isFlame?'Recorded flame states':'Measured temperatures'}"><g class="grid-lines">${grid}</g>${traces}</svg><div class="chart-caption">${stamp(new Date(start).toISOString())}${stamp(new Date(end).toISOString())}</div>`;
}

export function overview(data,live) {
  const final=data.final, isLive=data.source==='pi';
  const cards=roles.map(([role,name])=>{
    const row=lastReading(data,role);
    return `<section class="card sensor ${role}"><div class="card-heading"><h2>${icon(role)} ${name} ESP32</h2>${badge(isLive?connectionStatus(live,role):'Recorded')}</div>
      <div class="sensor-metrics"><div><strong>${value(row?.temperature_c,'°C')}</strong><span>Temperature</span></div><div><strong>${value(row?.humidity_percent,'%')}</strong><span>Humidity</span></div><div><strong class="flame-value">${flame(row?.flame)}</strong><span>Flame</span></div></div>
      <div class="sensor-foot">${stamp(row?.timestamp_utc)}</div></section>`;
  }).join('');
  const charts=[['temperature_c','Temperature comparison · °C'],['flame','Flame state']].map(([key,title])=>
    `<section class="card chart-card"><div class="card-heading"><h2>${title}</h2><span class="legend"><span><i class="teal-line"></i>Protected</span><span><i class="amber-line"></i>Bait</span></span></div>${chart(data.readings,key)}</section>`).join('');
  const old=isLive&&deviceState(live,'pi')==='Stale';
  return `<div class="alert-banner ${old?'amber':final.fire?'red':final.status==='NORMAL'?'teal':'amber'}">${icon('shield')}<div><strong>${old?'Last known verdict · ':''}${esc(label(final.status))}</strong><span>${esc(final.reasons?.[0])}</span></div></div>
    <div class="overview-grid"><div class="main-column"><div class="two-up">${cards}</div>${charts}</div>
    <section class="card incident-detail"><h2>Detection evidence</h2><dl class="details"><div><dt>Fire alert</dt><dd>${final.fire?'Triggered':'Clear'}</dd></div><div><dt>Integrity</dt><dd>${esc(label(final.security))}</dd></div><div><dt>Fuzzy score / 100</dt><dd>${esc(final.score??'Unavailable')}</dd></div></dl><ul class="evidence">${reasonList([...(final.reasons??[]),...(final.health??[])])}</ul><p>${stamp(final.at)}</p><a class="button outline" href="#incidents">View incidents</a></section></div>`;
}

export function readings(data, page) {
  const sorted=[...data.readings].sort((a,b)=>Date.parse(b.timestamp_utc)-Date.parse(a.timestamp_utc));
  const count=Math.max(...roles.map(([role])=>sorted.filter(r=>r.device===role).length));
  const last=Math.max(0,Math.ceil(count/12)-1),cur=Math.min(page,last);
  const tables=roles.map(([role,name])=>{
    const records=sorted.filter(r=>r.device===role).slice(cur*12,cur*12+12);
    return `<section class="card"><div class="card-heading"><h2>${icon(role)} ${name} ESP32</h2></div><div class="table-wrap"><table><thead><tr><th>Recorded</th><th>°C</th><th>Humidity %</th><th>Flame</th></tr></thead><tbody>
    ${records.map(r=>`<tr><td>${stamp(r.timestamp_utc)}</td><td>${esc(r.temperature_c??'—')}</td><td>${esc(r.humidity_percent??'—')}</td><td>${flame(r.flame)}</td></tr>`).join('')||'<tr><td colspan="4">No readings on this page</td></tr>'}</tbody></table></div></section>`;
  }).join('');
  return `<div class="filter-bar">${count?action('Export CSV','csv')+action('Export JSON','json'):''}</div><div class="two-up readings-tables">${tables}</div><div class="pagination"><button class="button subtle" data-act="prev" ${cur===0?'disabled':''}>Previous</button>Page ${cur+1} of ${last+1}<button class="button subtle" data-act="next" ${cur>=last?'disabled':''}>Next</button></div>`;
}

export function incidents(data,selected,query='') {
  const records=data.incidents.filter(x=>[x.id,x.category,x.status].some(v=>String(v).toLowerCase().includes(query.toLowerCase())));
  const event=records.find(i=>i.id===selected)??records[0];
  const heading=data.source==='upload'?'Alert transitions in recording':'Recent Pi incidents';
  return `<form id="incident-filter" class="filter-bar"><input aria-label="Filter incidents" name="query" value="${esc(query)}" placeholder="Filter by category or ID"><button class="button outline">Filter</button></form>
    <div class="incidents-layout"><section class="card table-wrap"><h2>${heading}</h2><table><thead><tr><th>Recorded</th><th>Category</th><th>Status</th></tr></thead><tbody>
    ${records.map(i=>`<tr><td><button class="table-link" data-event="${esc(i.id)}">${stamp(i.at)}</button></td><td>${esc(label(i.category))}</td><td>${esc(label(i.status))}</td></tr>`).join('')||'<tr><td colspan="3">No matching incidents.</td></tr>'}</tbody></table></section>
    ${event?`<section class="card incident-detail"><h2>${esc(label(event.category))}</h2><p>${stamp(event.at)}</p><ul class="evidence">${reasonList(event.reasons)}</ul><p>${esc(event.outcome)}</p><button class="button outline" data-download-event="${esc(event.id)}">Download incident JSON</button></section>`:''}</div>`;
}

export function reports(data,saved) {
  return `<div class="reports-layout"><section class="card"><h2>Generate report</h2><p>${esc(data.name)} · ${data.readings.length} recorded measurements</p>
    <form class="report-form" id="report-form"><label>Report<select name="type"><option value="evaluation">Detection report</option><option value="readings">Sensor readings</option></select></label>
    <label>Date (UTC, optional)<input type="date" name="date"></label><label>Format<select name="format"><option value="json">JSON</option><option value="csv">CSV · measurements</option><option value="pdf">Print / save PDF</option></select></label>
    <button class="button primary">Generate report</button></form></section><section class="card"><h2>Generated this session</h2>${saved.map((r,i)=>`<p><button class="table-link" data-saved="${i}">${esc(r.name)}</button></p>`).join('')||'<p>No reports generated yet.</p>'}</section></div>`;
}

export function status(live) {
  const nodes=[['secure','Protected ESP32'],['bait','Bait ESP32'],['pi','Raspberry Pi']];
  return `<section class="card"><h2>Device status</h2><p>Latest Pi observations</p><div class="table-wrap"><table><thead><tr><th>Device</th><th>Status</th><th>Last observation</th></tr></thead><tbody>${nodes.map(([key,name])=>{
    const state=connectionStatus(live,key);
    return `<tr><td>${icon(key)} ${name}</td><td>${badge(state,state==='Online'?'green':'muted')}</td><td>${stamp(key==='pi'?live?.at:lastReading(live,key)?.timestamp_utc)}</td></tr>`;
  }).join('')}</tbody></table></div></section>`;
}

export function waiting(error) {
  return empty(error || 'Waiting for Pi data. You can also upload a CSV or JSON recording for evaluation.')+
    '<a href="#upload" class="button outline">Upload CSV/JSON</a>';
}