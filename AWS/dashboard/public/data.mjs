export const scenarios={breach:'False-alarm injection',normal:'Normal operation',fire:'Physical flame event',warming:'Warming + flame mismatch',possible:'Possible breach',suppression:'Alarm suppression',offline:'Protected telemetry offline',combined:'Fire + temperature anomaly'};
export function makeDemo(scenario='breach',now=Date.now()){
 const end=Math.floor(now/5000)*5000, history=[];
 for(let i=0;i<61;i++){
  const t=end-(60-i)*5000,active=i>=(scenario==='possible'?59:34),noise=Math.sin(i*.6)*.12;
  let st=25.1+noise,bt=25+noise,sf=0,bf=0;
  if(active){if(['breach','combined'].includes(scenario)){bt=45;bf=1;}
   if(['fire','warming'].includes(scenario)){st+=(i-34)*.2;bt+=(i-34)*.2;sf=scenario==='fire'?1:0;bf=1;}
   if(scenario==='combined')sf=1;
   if(scenario==='possible')bf=1;
   if(scenario==='suppression'){sf=1;bf=0;}
  }
  history.push({time:t,secure:{temperature_c:+st.toFixed(1),humidity_percent:61,flame:sf},bait:{temperature_c:+bt.toFixed(1),humidity_percent:60,flame:bf}});
 }
 const latest=history.at(-1), status={breach:'BREACH_ALERT',normal:'NORMAL',fire:'FIRE_ALERT',warming:'FIRE_ALERT',possible:'POSSIBLE_BREACH',suppression:'BREACH_ALERT',offline:'DEVICE_HEALTH_ALERT',combined:'FIRE_AND_BREACH_ALERT'}[scenario];
 const reasons={breach:['Flame disagreement and persistent temperature disagreement','Temperature gap exceeds the 3 °C comparison threshold'],normal:['Both devices agree; no detection rule triggered'],fire:['Both sensors report flame; temperature rise is not required'],warming:['Flame disagreement with sustained temperature rise on both devices'],possible:['Flame mismatch is awaiting the persistence window'],suppression:['Protected sensor reports flame while bait reports no flame','Persistent disagreement without temperature confirmation'],offline:['Protected telemetry is stale; sensor comparison is unavailable'],combined:['Both sensors report flame','Persistent temperature disagreement also triggered a security alert']}[scenario];
 const devices={};for(const role of ['secure','bait']){const stale=scenario==='offline'&&role==='secure';devices[role]={latest:{...latest[role],sno:800+history.length,timestamp:(end-(stale?65000:0))/1000},fresh:!stale,age_seconds:stale?65:(now-end)/1000,trend:{state:stale?'UNKNOWN':['fire','warming'].includes(scenario)?'RISING':'NOT_RISING',rate_c_min:stale?null:['fire','warming'].includes(scenario)?2.4:0,delta_c:stale?null:['fire','warming'].includes(scenario)?1.2:0}};}
 // Shape follows Pi analyze(): devices[role].latest, not flattened device values.
 const snapshot={schema_version:1,computed_at:new Date(end).toISOString(),status,fire_alert:['fire','warming','combined'].includes(scenario),security_alert:['breach','suppression','combined'].includes(scenario)?'BREACH_ALERT':scenario==='possible'?'POSSIBLE_BREACH':'NONE',breach_confirmed:false,physical_warning:latest.secure.flame||latest.bait.flame?'FLAME_REPORTED':'NONE',health_alerts:scenario==='offline'?['secure: missing/stale telemetry']:[],reasons,devices,evidence:{flame_mismatch:latest.secure.flame!==latest.bait.flame,temperature_difference_c:+(latest.bait.temperature_c-latest.secure.temperature_c).toFixed(1),flame_mismatch_seconds:scenario==='possible'?8:130},attribution:{source_ip:null,request_details:null,reason:'Access-event collection not implemented'}};
 const active=scenario!=='normal';
 const incidents=[{id:'INC-014',time:end-130000,category:scenarios[scenario],device:['fire','warming','combined'].includes(scenario)?'Both':scenario==='offline'?'Protected':'Bait',status:active?'Active':'Resolved',kind:status,duration:active?130:142,reasons,snapshot},
 {id:'INC-013',time:end-900000,category:'Telemetry missing',device:'Protected',status:'Resolved',kind:'DEVICE_HEALTH_ALERT',duration:46,reasons:['Protected telemetry exceeded the freshness threshold','Telemetry resumed'],snapshot:null},
 {id:'INC-012',time:end-1800000,category:'Physical flame event',device:'Both',status:'Resolved',kind:'FIRE_ALERT',duration:32,reasons:['Both sensors reported flame','Both sensors returned to no flame'],snapshot:null},
 {id:'INC-011',time:end-3600000,category:'Temperature mismatch',device:'Bait',status:'Resolved',kind:'BREACH_ALERT',duration:61,reasons:['Temperature disagreement persisted','Readings returned to agreement'],snapshot:null}];
 return {snapshot,history,incidents,simulated:true};
}
export const escapeHtml=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function csv(rows){return rows.map(row=>row.map(value=>{let s=String(value??'');if(/^[=+@-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';}).join(',')).join('\r\n');}
export function filterIncidents(items,{query='',status='All',category='All',date=''}={}){return items.filter(x=>(status==='All'||x.status===status)&&(category==='All'||x.kind.includes(category))&&(!date||new Date(x.time).toISOString().slice(0,10)===date)&&`${x.id} ${x.category} ${x.device}`.toLowerCase().includes(query.toLowerCase()));}
export function reportFor(incident,history){return {schema_version:1,demo_data:true,incident_id:incident.id,started_at:new Date(incident.time).toISOString(),duration_seconds:incident.duration,status:incident.status,category:incident.category,affected_device:incident.device,breach_confirmed:false,attribution:{source_ip:null,request_details:null},evidence:incident.reasons,snapshot:incident.snapshot,response:'Demo observation only; no blocking performed',outcome:incident.status==='Resolved'?'Simulated return to normal':'Simulated condition ongoing',readings:history.filter(r=>r.time>=incident.time-30000&&r.time<=incident.time+incident.duration*1000+30000)};}
