export const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g,
  c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
export const readingFields = ['timestamp_utc', 'device', 'temperature_c', 'humidity_percent', 'flame'];

export function documentCsv(doc) {
  const rows = [readingFields, ...doc.readings.map(row => readingFields.map(key => row[key]))];
  if (doc.incidents) {
    const extra = ['record_type','incident_id','started_at','category','affected_device','incident_status','duration_seconds'];
    rows[0] = [...readingFields,...extra];
    for (const row of rows.slice(1)) row.push('reading','','','','','','');
    for (const event of doc.incidents)
      rows.push(['','','','','','incident',event.id,event.at,event.category,'',event.status,event.duration_seconds]);
  }
  return rows.map(row => row.map(value => {
    let text = String(value ?? '');
    if (typeof value === 'string' && /^[=+@-]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"','""') + '"';
  }).join(',')).join('\r\n');
}

export function fromLive(packet) {
  if (!packet?.snapshot) return null;
  const s = packet.snapshot;
  return {source:'pi', name:'Live Pi', at:s.computed_at, readings:packet.readings ?? [],
    final:{at:s.computed_at, status:s.status, security:s.security_alert, fire:s.fire_alert,
      score:s.integrity?.score ?? null, reasons:s.reasons ?? [], health:s.health_alerts ?? []},
    incidents:packet.incidents ?? [], original:s, staleSeconds:packet.stale_seconds ?? 10};
}

export function fromJob(job) {
  if (job?.status !== 'completed' || !job.result?.final) return null;
  const r = job.result;
  const transitions = r.transitions ?? [];
  const byInstant = new Map();
  for (const t of [...transitions,r.strongest_security,r.first_fire,r.final].filter(Boolean)) {
    byInstant.set(t.at+'|'+t.status,t);
  }
  const events = [...byInstant.values()].sort((a,b)=>Date.parse(a.at)-Date.parse(b.at)).filter(t => !['NORMAL','COLLECTING_TREND'].includes(t.status));
  const incidents = events.map(t => {
    const detail = [r.strongest_security,r.first_fire,r.final].find(v => v?.at === t.at && v.status === t.status);
    return {id:job.job_id + '/' + t.at, at:t.at, status:t.status, category:detail?.category ?? t.status,
      reasons:detail?.reasons ?? [], readings:r.readings ?? []};
  });
  return {source:'upload', name:job.file_name, at:r.end ?? r.final.at, final:r.final,
    incidents, readings:r.readings ?? [], original:r, jobId:job.job_id};
}

export function lastReading(data, device) {
  const sample = data?.original?.devices?.[device]?.latest;
  if (data?.source === 'pi' && sample) return {...sample, timestamp_utc:new Date(sample.timestamp*1000).toISOString()};
  return data?.readings.filter(row=>row.device===device)
    .reduce((last,row)=>!last || Date.parse(row.timestamp_utc)>Date.parse(last.timestamp_utc)?row:last,null);
}

export function ageSeconds(stamp, now=Date.now()) {
  const age = (now-Date.parse(stamp))/1000;
  return Number.isFinite(age) && age >= -2 ? Math.max(0,age) : Infinity;
}

export function deviceState(live, role, now=Date.now()) {
  if (!live) return 'Unknown';
  if (ageSeconds(live.at,now)>20) return 'Stale';
  if (role==='pi') return 'Reporting';
  const d = live.original.devices?.[role];
  if (!d?.latest) return 'No reading';
  return d.fresh && ageSeconds(new Date(d.latest.timestamp*1000).toISOString(),now)<=live.staleSeconds ? 'Fresh':'Stale';
}

export function exportDocument(data) {
  if (data.source==='upload') return {...data.original,source_name:data.name,readings:data.readings};
  const observations = new Map();
  const include = row => observations.set(row.timestamp_utc + '/' + row.device,row);
  const incidents = data.incidents.map(({readings,...summary})=>{
    for (const row of readings ?? []) include(row);
    return summary;
  });
  data.readings.forEach(include);
  return {schema_version:1,source:'pi',snapshot:data.original,incidents,
    readings:[...observations.values()].sort((a,b)=>Date.parse(a.timestamp_utc)-Date.parse(b.timestamp_utc))};
}
