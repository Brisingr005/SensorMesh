"""Poll the SensorMesh upload queue over outbound TLS and run file evaluations on the Pi."""
import argparse
import json
import logging
from pathlib import Path
import time
import uuid

from pi_alert_engine import load_rules
from upload_evaluator import evaluate

BASE = Path(__file__).resolve().parent
LEASE = 180


def conditional_conflict(exc):
    return getattr(exc, 'response', {}).get('Error', {}).get('Code') == 'ConditionalCheckFailedException'


def run_one(table, rules, clock=time.time):
    """Leases recover abandoned jobs. A stale worker cannot overwrite a newer result."""
    from boto3.dynamodb.conditions import Key
    from botocore.exceptions import ClientError

    now = int(clock())
    query = dict(IndexName='ready', KeyConditionExpression=Key('queue').eq('uploads') & Key('ready_at').lte(now),
                 Limit=10, ProjectionExpression='#o,job_id', ExpressionAttributeNames={'#o': 'owner'})
    while True:
        page = table.query(**query)
        for key in page.get('Items', []):
            token = uuid.uuid4().hex
            now = int(clock())
            try:
                job = table.update_item(Key=key, ConditionExpression=(
                    '#q = :q AND ready_at <= :now AND expires_at > :now AND (#s = :queued OR #s = :work)'),
                    UpdateExpression='SET #s = :work, ready_at = :lease, lease_token = :token',
                    ExpressionAttributeNames={'#s': 'status', '#q': 'queue'},
                    ExpressionAttributeValues={':q': 'uploads', ':now': now, ':queued': 'queued',
                                               ':work': 'processing', ':lease': now+LEASE, ':token': token},
                    ReturnValues='ALL_NEW')['Attributes']
            except ClientError as exc:
                if conditional_conflict(exc):
                    continue
                raise
            try:
                report = evaluate(job['file_name'], job['content'], rules)
                report['evaluated_at'] = int(clock())
                status, output = 'completed', json.dumps(report, allow_nan=False)
            except (ValueError, OverflowError) as exc:
                status, output = 'failed', json.dumps({'error': str(exc)[:400]})
            except Exception:
                # A malformed job must not monopolize the worker. No file data in logs.
                logging.error('Unexpected evaluation failure for job %s', key['job_id'])
                status, output = 'failed', json.dumps({'error': 'Evaluation failed on the Pi'})
            try:
                table.update_item(Key=key, ConditionExpression='lease_token = :token AND expires_at > :now',
                                  UpdateExpression=('SET #s = :state, result_json = :result '
                                                    'REMOVE #q, ready_at, lease_token, #c'),
                                  ExpressionAttributeNames={'#s': 'status', '#q': 'queue', '#c': 'content'},
                                  ExpressionAttributeValues={':token': token, ':state': status,
                                                            ':result': output, ':now': int(clock())})
            except ClientError as exc:
                if not conditional_conflict(exc):
                    raise
            return True
        if 'LastEvaluatedKey' not in page:
            return False
        query['ExclusiveStartKey'] = page['LastEvaluatedKey']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--table', required=True)
    parser.add_argument('--region', required=True)
    parser.add_argument('--profile', help='Dedicated Pi AWS profile; otherwise use the SDK credential chain')
    parser.add_argument('--rules', type=Path, default=BASE/'detector_rules.json')
    parser.add_argument('--live-root', type=Path, help='Live receiver project containing alerts and private configuration')
    args = parser.parse_args()
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError
    rules = load_rules(args.rules)
    table = boto3.Session(profile_name=args.profile, region_name=args.region).resource('dynamodb').Table(args.table)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    logging.info('Upload worker running for table %s', args.table)
    from pi_live import LivePublisher
    publisher = LivePublisher(args.live_root, rules) if args.live_root else None
    delay = 5
    try:
        while True:
            if publisher:
                try:
                    publisher.publish(table)
                except Exception as exc:
                    logging.warning('Live publish failed (%s); uploads remain available', type(exc).__name__)
                    publisher.next_check = time.time() + 30
            try:
                worked = run_one(table, rules)
                delay = 5
                if not worked:
                    time.sleep(5)
            except (BotoCoreError, ClientError) as exc:
                code = getattr(exc, 'response', {}).get('Error', {}).get('Code', type(exc).__name__)
                logging.warning('AWS worker connection failed (%s); retrying in %s seconds', code, delay)
                time.sleep(delay)
                delay = min(60, delay*2)
    except KeyboardInterrupt:
        logging.info('Upload worker stopped')


if __name__ == '__main__':
    main()
