"""Create or reset a SensorMesh dashboard user's permanent Cognito password."""
import argparse
import getpass

import boto3
from botocore.exceptions import ClientError


def choose_password():
    print('Use at least 12 characters with uppercase, lowercase, a number and a symbol.')
    while True:
        password = getpass.getpass('Set dashboard password (input hidden): ')
        if len(password) < 12:
            print('Password is too short. Enter at least 12 characters.')
        elif password != getpass.getpass('Confirm password: '):
            print('Passwords differ. Enter the password again.')
        else:
            return password


def configure_user(client, pool, username):
    password = choose_password()
    try:
        client.admin_create_user(UserPoolId=pool, Username=username, MessageAction='SUPPRESS')
    except client.exceptions.UsernameExistsException:
        if input('This user exists. Reset their password? Type RESET: ') != 'RESET':
            raise SystemExit('Cancelled.')

    while True:
        try:
            client.admin_set_user_password(UserPoolId=pool, Username=username,
                                           Password=password, Permanent=True)
            break
        except ClientError as exc:
            error = exc.response['Error']
            if error['Code'] not in ('InvalidPasswordException', 'PasswordHistoryPolicyViolationException'):
                raise
            print('Cognito rejected that password:', error['Message'])
            password = choose_password()
    print('Dashboard user configured in Cognito. Sign in with that username and password.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pool', required=True)
    parser.add_argument('--region', default='us-east-1')
    parser.add_argument('--username', required=True)
    args = parser.parse_args()
    configure_user(boto3.client('cognito-idp', region_name=args.region), args.pool, args.username)
