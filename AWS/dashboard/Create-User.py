"""Administrator utility: creates/resets a Cognito user's permanent password.
Requires boto3 and existing authorized AWS CLI credentials; never stores passwords.
"""
import argparse
import getpass
import boto3

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--pool', required=True)
parser.add_argument('--region', default='us-east-1')
parser.add_argument('--username', required=True)
args = parser.parse_args()
password = getpass.getpass('Set dashboard password (input hidden): ')
if password != getpass.getpass('Confirm password: '):
    raise SystemExit('Passwords do not match; no changes made.')
client = boto3.client('cognito-idp', region_name=args.region)
try:
    client.admin_create_user(UserPoolId=args.pool, Username=args.username,
                             MessageAction='SUPPRESS')
except client.exceptions.UsernameExistsException:
    if input('This user exists. Reset their password? Type RESET: ') != 'RESET':
        raise SystemExit('Cancelled.')
try:
    client.admin_set_user_password(UserPoolId=args.pool, Username=args.username,
                                  Password=password, Permanent=True)
finally:
    password = None
print('Dashboard user configured in Cognito. Sign in with that username and password.')
