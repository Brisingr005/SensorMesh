# SensorMesh dashboard — release 1.0

Complete six-page demo dashboard based on the approved dark navy reference designs.
Built for 16:9 desktop displays with responsive tablet/mobile layouts and original
scalable SVG icons. No frontend dependency installation or build step is needed.

## Run on Windows now

In PowerShell:

```powershell
cd 'P:\Desktop\IoT\SensorMesh\AWS\dashboard'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-Preview.ps1
```

Open http://127.0.0.1:8080 and click **Explore demo dashboard**.
This explicit preview entry is available only on localhost. It is not a username/
password check. AWS deployment removes this entry. Do not invent or enter real AWS
account credentials on the dashboard login; it accepts Cognito dashboard users only.

Ctrl+C in the preview terminal stops the server. If port 8080 is occupied, run:
`python -m http.server 8081 --bind 127.0.0.1 --directory public` and open port 8081.
Opening index.html directly will not work because the app uses JavaScript modules.

## What is finished

- Username/password login with Cognito support, password visibility toggle and logout.
- No email login, Remember me, Forgot password, or refresh-interval selector.
- Overview with temperature chart, binary flame chart, independent fire/security flags.
- Incidents with text/status/category/date filters, evidence, timeline and JSON export.
- Reports with date/type/format selection, generated report history for the current
  browser session, JSON/CSV downloads and printable reports (Save as PDF).
- Readings with synchronized table pagination, highlights and CSV export.
- Status topology showing both ESPs -> Pi -> AWS, distinct connectivity/security states.
- Eight clearly labelled demo scenarios. Sample records are generated in the browser.
- Five-second updates on monitoring pages; no interval selector. Controls in use are
  not replaced while focused. Incident/report screens remain stable while investigating.

The app has no real telemetry ingestion, persistent cloud incident store, live Pi
connection, blocking controls or attacker metadata collector yet. AWS status is marked
as a demo connection. This release is the finished demo frontend, not a validated
fire/security detection system. Generated reports are session-local until downloaded.

## Upload to AWS

This package uses **private S3 + CloudFront HTTPS + Cognito**. Only the Pi will send
real telemetry to AWS in the later integration. No ESP cloud upload code is included.

1. Install [AWS CLI v2 for Windows](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html).
2. Configure an authorized AWS profile (`aws configure sso` / `aws sso login` if your
   account provides IAM Identity Center, or your institution's approved IAM profile).
   Do not create root access keys. To choose a named profile: `$env:AWS_PROFILE='your-profile'`.
3. Confirm the selected account with `aws sts get-caller-identity`.
4. Your deployment identity needs permission to manage this CloudFormation stack,
   S3 bucket/policy and uploads, CloudFront distribution/OAC/headers/invalidation,
   and Cognito user pool/client. Student accounts may restrict these services.
5. Run:

```powershell
cd 'P:\Desktop\IoT\SensorMesh\AWS\dashboard'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Deploy-AWS.ps1 -Region us-east-1
```

The script creates resources from `infrastructure.yaml`, builds an `upload` folder,
sets Cognito region/client ID, disables local preview for deployment, uploads only
static web assets, and prints the HTTPS URL. CloudFront can take several minutes to
propagate. Run the same command to upload later changes. Your Pi/ESP private files are
outside this package and are never uploaded. Do not upload the whole SensorMesh root.

CloudFormation console alternative: create a stack from `infrastructure.yaml`, then
copy `public` contents to a separate upload folder; set `config.json` using ClientId
and Region outputs and `localPreview: false`; upload that folder's contents (not the
folder itself) to the BucketName output. Open the WebsiteUrl output, not an S3 website URL.

## Set the dashboard username/password in AWS

The stack creates an administrator-only Cognito user pool. No public registration or
self-service recovery is exposed. Use the **UserPoolId** in deployment outputs.

Option A: create a user in the Cognito console with a username and temporary password,
without an email invitation. Sign in to the dashboard with it. The first login will
request a permanent password; subsequent logins use the normal two fields.

Option B: set a permanent password directly through the included administrator tool:

```powershell
python -m pip install boto3
$outputs = Get-Content .\deployment-outputs.json -Raw | ConvertFrom-Json
python .\Create-User.py --pool $outputs.UserPoolId --region $outputs.Region --username yourusername
```

The tool prompts for a password without echoing it. It uses your configured AWS
credentials to create the user and set the password in Cognito. It does not put the
password into source code or a command argument. Password policy: 12+ characters,
uppercase, lowercase, number and symbol. Administrator reset is available through
the same tool with an explicit RESET confirmation if the user already exists.

Authentication sessions live in browser memory only; reload requires sign-in. Sessions
expire after one hour. Logout clears memory and attempts Cognito global sign-out.
No password, access token or refresh token is written to browser local/session storage.
MFA is off for this university demo stack. A future MFA requirement needs corresponding
challenge UI. Cognito NEW_PASSWORD_REQUIRED is supported in this release.

### Security boundary for future real data

Cognito verifies user credentials, but the static frontend and demo fixtures are public
through CloudFront. Client-side navigation protection is NOT authorization for private
telemetry. Before adding real data, add an authenticated API that validates Cognito
tokens server-side, restricts record access and never serves private records as public
static assets. S3 origin access control stops direct bucket access; it does not make
public CloudFront assets private to signed-in users. The current demo contains no
private measurements or project credentials.

## Pi integration contract

`public/data.mjs` uses the actual nested Pi shape:

```text
snapshot.devices.secure.latest.temperature_c / humidity_percent / flame / timestamp
snapshot.devices.bait.latest.temperature_c / humidity_percent / flame / timestamp
snapshot.devices.<role>.fresh / age_seconds / trend
snapshot.status / fire_alert / security_alert / physical_warning / health_alerts
snapshot.reasons / evidence / attribution / computed_at
```

Demo scenarios are illustrative fixtures; they do not run or validate the Pi detection
algorithm. Historical charts require a separate timestamped reading series; the latest
snapshot alone is insufficient. The real uploader/API must also supply incident records
and histories. Missing source IPs stay unavailable; never infer Windows identity.

## Cost and cleanup

No resources are deployed merely by opening the local preview. Running Deploy-AWS.ps1
creates billable AWS resources. Verify your student account's current credit balance,
expiry and service access before deployment. This project has no EC2, RDS, NAT gateway
or continuously running Lambda. Costs depend on traffic, storage, user activity and
account-specific allowances; no universal zero-cost promise is made.

Official references checked during preparation:
- [Cognito pricing](https://aws.amazon.com/cognito/pricing/)
- [CloudFront pricing](https://aws.amazon.com/cloudfront/pricing/)
- [S3 pricing](https://aws.amazon.com/s3/pricing/)
- [CloudFront private S3 origin](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html)
- [Cognito user-pool client configuration](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-cognito-userpoolclient.html)
- [Administrator password setup](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_AdminSetUserPassword.html)

Set a budget notification in AWS and review actual usage. Delete the CloudFormation
stack when finished if you no longer need hosting. S3 and the Cognito user pool are
intentionally retained to avoid accidental file/account loss; deleting the stack does
not remove them. Review those retained resources separately before deleting them.

## Verification

Run `node --test tests/*.test.mjs` (Node 20+). Tests cover every demo scenario's Pi-shaped
contract, stale telemetry, concurrent alerts, filtering, safe CSV output and Cognito
challenge/session handling with mocked responses. Live AWS authentication and cloud
deployment must be checked after provisioning your account.

Browser acceptance checklist:
1. Local preview opens all six screens; login has Username and Password only.
2. Overview scenario changes update both charts and independent alert flags.
3. Readings has no refresh selector; next/previous changes both tables together.
4. Incident filters narrow results and selected records open correct details.
5. JSON/CSV downloads contain demo markers or explicitly named sample fields; PDF
   opens the system print dialog. Empty dates produce a no-data message.
6. On AWS, preview entry is absent; incorrect passwords fail; valid Cognito users sign in.
7. Sign-out returns to login and back navigation cannot reopen the app session.

No framework/CDN/font dependencies are required. The approved icon concepts were
recreated as scalable outlines in `public/icons.mjs`; all content is local to the site.
