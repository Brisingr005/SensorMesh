import test from 'node:test';
import assert from 'node:assert/strict';
import {fromJob,fromLive,deviceState,documentCsv,exportDocument} from '../public/data.mjs';
import {waiting,overview,status} from '../public/views.mjs';
import {CognitoAuth} from '../public/auth.mjs';

const iso='2026-03-08T06:20:00Z',now=Date.parse(iso);
const rows=[{timestamp_utc:iso,device:'secure',temperature_c:-1.5,humidity_percent:55,flame:0}];
const snapshot={computed_at:iso,status:'NORMAL',security_alert:'NONE',fire_alert:false,integrity:{score:0},
  devices:{secure:{fresh:true,latest:{timestamp:now/1000,temperature_c:-1.5,humidity_percent:55,flame:0}}}};
test('missing data, old data and an absent device stay distinguishable',()=>{
  assert.equal(fromLive(null),null);
  assert.equal(fromJob({status:'queued'}),null);
  assert.match(waiting(''),/Waiting for Pi/);
  assert.equal(deviceState(null,'pi',now),'Unknown');
  const live=fromLive({snapshot,readings:rows});
  assert.equal(deviceState(live,'secure',now),'Fresh');
  assert.equal(deviceState(live,'secure',now+11000),'Stale');
  assert.equal(deviceState(live,'pi',now+21000),'Stale');
  assert.equal(deviceState(live,'bait',now),'No reading');
  assert.equal((status(null).match(/>Offline</g) ?? []).length, 3);
  const recent = new Date().toISOString();
  const current = fromLive({snapshot:{...snapshot, computed_at:recent, devices:{secure:{
    fresh:true, latest:{timestamp:Date.parse(recent)/1000,temperature_c:null,humidity_percent:null,flame:0}
  }}}});
  assert.equal((status(current).match(/>Online</g) ?? []).length, 2);
  assert.equal((status(current).match(/>Offline</g) ?? []).length, 1);
  assert.match(overview(live,live),/-1.5/);
  assert.deepEqual(exportDocument(live).readings,rows);
});
test('completed historical recordings supply the displayed measurement and verdict',()=>{
  const final={at:iso,status:'FIRE_ALERT',fire:true,security:'NONE',reasons:['Detector evidence'],score:0};
  const result={end:iso,final,first_fire:final,transitions:[final],readings:rows};
  const file=fromJob({status:'completed',job_id:'abc',file_name:'trial.csv',result});
  assert.equal(file.final,final);
  assert.equal(file.incidents.length,1);
  assert.deepEqual(exportDocument(file).readings,rows);
  assert.match(overview(file,null),/Detector evidence/);
  assert.match(documentCsv({readings:rows}),/"-1.5"/);
  assert.match(documentCsv({readings:rows,incidents:file.incidents}),/"incident"/);
});
test('Cognito requires username/password and completes the initial password challenge',async()=>{
  const a=new CognitoAuth({region:'us-east-1',clientId:'1234567890abcdef'});let call;
  a.request=async(action,payload)=>{call=payload;return {ChallengeName:'NEW_PASSWORD_REQUIRED',Session:'challenge'};};
  assert.equal(await a.login('alice','example'),'NEW_PASSWORD_REQUIRED');
  assert.equal(call.AuthParameters.USERNAME,'alice');assert.equal(a.session,null);
  a.request=async()=>({AuthenticationResult:{AccessToken:'token',ExpiresIn:3600}});
  assert.equal(await a.setInitialPassword('replacement'),'SIGNED_IN');
});