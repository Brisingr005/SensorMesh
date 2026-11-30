"""Local AWS emulation. Run from the full repository with boto3, moto[dynamodb] and PyYAML."""
import json
import os
from pathlib import Path
import sys
import subprocess
import time
import types
import unittest
import uuid
import zlib
from unittest.mock import patch

import boto3
from moto import mock_aws
import yaml

DASH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DASH.parents[1]/'Pi'))
from pi_alert_engine import DEFAULTS
from pi_upload_worker import run_one
from upload_evaluator import evaluate


class TemplateLoader(yaml.SafeLoader):
    pass


TemplateLoader.add_multi_constructor('!', lambda loader, tag, node: node.value)


@mock_aws
class UploadFlowTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'AWS_DEFAULT_REGION':'us-east-1','JOBS_TABLE':'upload-jobs'})
        env.start()
        self.addCleanup(env.stop)
        resources = yaml.load((DASH/'infrastructure.yaml').read_text(encoding='utf-8'),
                              Loader=TemplateLoader)['Resources']
        props = resources['UploadJobs']['Properties']
        self.table = boto3.resource('dynamodb').create_table(
            TableName='upload-jobs', **{k:props[k] for k in ('AttributeDefinitions','KeySchema','BillingMode','GlobalSecondaryIndexes')})
        self.api = types.ModuleType('api')
        exec(compile(resources['UploadHandler']['Properties']['Code']['ZipFile'],'index.py','exec'),self.api.__dict__)
        self.ident = str(uuid.uuid4())
        self.content = (DASH/'tests/fixtures/readings.csv').read_text(encoding='utf-8')
        self.key = {'owner':'alice','job_id':self.ident}

    def call(self, method, who='alice', token='access', content=None, name='trial.csv'):
        event = {'routeKey':'POST /api/jobs' if method=='POST' else 'GET /api/jobs/{id}',
                 'pathParameters':{'id':self.ident},
                 'requestContext':{'authorizer':{'jwt':{'claims':{'sub':who,'token_use':token}}}}}
        if method == 'POST':
            event['body'] = json.dumps({'job_id':self.ident,'file_name':name,
                                        'content':self.content if content is None else content})
        response = self.api.handler(event, None)
        return response['statusCode'], json.loads(response['body'])

    def test_real_handler_worker_and_detector(self):
        status, created = self.call('POST')
        self.assertEqual(status,202)
        self.assertEqual(created['status'],'queued')
        self.assertNotIn('content',created)
        self.assertEqual(self.call('GET',who='second-user')[0],404)
        self.assertEqual(self.call('POST')[0],200)
        self.assertEqual(self.call('POST',content=self.content+'\n')[0],409)
        self.assertTrue(run_one(self.table,DEFAULTS))
        status, job = self.call('GET')
        self.assertEqual((status,job['status']),(200,'completed'))
        self.assertEqual(job['result']['strongest_security']['security'],'BREACH_ALERT')
        self.assertEqual(job['result']['final']['status'],'NORMAL')
        self.assertEqual(self.call('GET',who='second-user')[0],404)
        record=self.table.get_item(Key=self.key)['Item']
        for field in ('content','lease_token','queue','ready_at'):
            self.assertNotIn(field,record)
        self.assertFalse(run_one(self.table,DEFAULTS))
        self.assertEqual(len(job['result']['readings']),job['result']['rows'])
        normalized = self.api.canonical_csv('downloaded-evaluation.json',json.dumps(job['result']))
        replay = evaluate('readings.csv',normalized,DEFAULTS)
        self.assertEqual(replay['strongest_security'],job['result']['strongest_security'])
        # Re-submit the completed evaluation as a new job, as the dashboard does.
        self.ident = str(uuid.uuid4())
        downloaded = dict(job['result'], final={'status':'IGNORED_PRIOR_VERDICT'})
        self.assertEqual(self.call('POST',name='evaluation.json',content=json.dumps(downloaded))[0],202)
        self.assertTrue(run_one(self.table,DEFAULTS))
        second=self.call('GET')[1]['result']
        self.assertEqual({k:v for k,v in second.items() if k!='evaluated_at'},
                         {k:v for k,v in job['result'].items() if k!='evaluated_at'})

    def test_lease_recovery_and_bad_file(self):
        self.assertEqual(self.call('POST',content=self.content.replace(',25,60,', ',invalid,60,'))[0],202)
        now = int(time.time())
        self.table.update_item(Key=self.key,UpdateExpression='SET #s=:s,ready_at=:at,lease_token=:token',
                               ExpressionAttributeNames={'#s':'status'},
                               ExpressionAttributeValues={':s':'processing',':at':now+20,':token':'old'})
        self.assertFalse(run_one(self.table,DEFAULTS,clock=lambda:now))
        self.assertTrue(run_one(self.table,DEFAULTS,clock=lambda:now+21))
        _,job = self.call('GET')
        self.assertEqual(job['status'],'failed')
        self.assertIn('temperature',job['error'])

    def test_actual_dashboard_exports_round_trip(self):
        # Call the same JS serializers used by Readings, Reports and Incidents.
        script = """
        import {readFileSync} from 'node:fs';
        import {exportDocument,fromLive,documentCsv} from './public/data.mjs';
        const {readings}=JSON.parse(readFileSync('tests/fixtures/readings.json','utf8'));
        readings[0].temperature_c=-1.25;
        readings[1].temperature_c=readings[1].humidity_percent=null;
        const data=fromLive({snapshot:{computed_at:readings.at(-1).timestamp_utc,status:'NORMAL'},
          readings,incidents:[]});
        const doc=exportDocument(data);
        console.log(JSON.stringify({data:[documentCsv(doc),doc],incidents:[documentCsv(doc),doc],single:doc}));
        """
        docs=json.loads(subprocess.check_output(['node','--input-type=module','-e',script],cwd=DASH))
        for kind in ('data','incidents'):
            csv_text, doc = docs[kind]
            c = self.api.canonical_csv('export.csv',csv_text)
            j = self.api.canonical_csv('export.json',json.dumps(doc))
            self.assertEqual(evaluate('readings.csv',c,DEFAULTS), evaluate('readings.csv',j,DEFAULTS))
            self.assertEqual(self.api.replay_rows(zlib.compress(c.encode())),doc['readings'])
            self.assertEqual(len(doc['readings']),len({(r['device'],r['timestamp_utc']) for r in doc['readings']}))
            for name, wire in [('recording.csv',csv_text), ('recording.json',json.dumps(doc))]:
                self.ident=str(uuid.uuid4())
                status, _ = self.call('POST', content=wire, name=name)
                self.assertEqual(status,202)
                self.assertTrue(run_one(self.table,DEFAULTS))
                _,job=self.call('GET')
                self.assertEqual(job['file_name'],name)
                self.assertEqual(job['result']['readings'],doc['readings'])
                self.assertEqual(job['result']['strongest_security']['security'],'BREACH_ALERT')

        single = self.api.canonical_csv('incident.json',json.dumps(docs['single']))
        self.assertEqual(evaluate('readings.csv',single,DEFAULTS)['strongest_security']['security'],'BREACH_ALERT')
        for name in ('readings.csv','readings.json'):
            text=(DASH/'tests/fixtures'/name).read_text(encoding='utf-8')
            normalized=self.api.canonical_csv(name,text)
            self.assertEqual(evaluate('readings.csv',normalized,DEFAULTS)['rows'],42)

    def test_live_route_and_publisher(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pi_live import LivePublisher
        from pi_alert_engine import utc, analyze
        event={'routeKey':'GET /api/live','requestContext':{'authorizer':{'jwt':{'claims':
                {'sub':'alice','token_use':'access'}}}}}
        def read():
            response=self.api.handler(event,None)
            self.assertEqual(response['statusCode'],200)
            return json.loads(response['body'])['live']
        self.assertIsNone(read())
        now=int(time.time())-1
        history={role:[dict(sno=i+1,timestamp=now-40+i*2,temperature_c=25,humidity_percent=60,flame=0)
                       for i in range(21)] for role in ('secure','bait')}
        snapshot=analyze(history,now,DEFAULTS)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'alerts').mkdir()
            (root/'private').mkdir()
            (root/'private/receiver_config.json').write_text('{}')
            publisher=LivePublisher(root,DEFAULTS)
            (root/'alerts/latest_status.json').write_text(json.dumps(snapshot))
            with patch('pi_live.read_histories',return_value=history):
                publisher.publish(self.table)
        result=read()
        self.assertEqual(result['snapshot'],snapshot)
        self.assertEqual(len(result['readings']),42)
        self.assertEqual(result['readings'][-1]['timestamp_utc'],utc(now))
        self.assertEqual(result['incidents'],[])
        self.assertEqual(self.api.handler(dict(event,requestContext={}),None)['statusCode'],403)
        self.assertEqual(self.call('GET')[0],404)

    def test_historical_formats_and_summary_only(self):
        legacy_pair = {'time': 1800000000000,'secure':{'temperature_c':25,'humidity_percent':60,'flame':0},
                       'bait':{'temperature_c':25,'humidity_percent':61,'flame':1}}
        wrapped={'incidents':[{'readings':[legacy_pair]},{'readings':[legacy_pair]}]}
        csv_text=self.api.canonical_csv('old.json',json.dumps(wrapped))
        self.assertEqual(evaluate('r.csv',csv_text,DEFAULTS)['rows'],2)
        with self.assertRaisesRegex(ValueError,'no recorded measurements'):
            self.api.canonical_csv('empty.json','{"incidents":[{"readings":[]}]}')

    def test_invalid_auth_size_and_expiry(self):
        self.assertEqual(self.call('POST',token='id')[0],403)
        self.assertEqual(self.call('POST',content='x'*524289)[0],413)
        self.assertEqual(self.call('POST')[0],202)
        self.table.update_item(Key=self.key,UpdateExpression='SET expires_at=:e',
                               ExpressionAttributeValues={':e':int(time.time())-1})
        self.assertEqual(self.call('GET')[0],404)
        self.assertFalse(run_one(self.table,DEFAULTS))


if __name__ == '__main__':
    unittest.main()
