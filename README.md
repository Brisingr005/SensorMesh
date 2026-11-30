# SensorMesh

SensorMesh compares two ESP32s observing the same environment. Each sends temperature, humidity and flame readings to a Raspberry Pi 4B. The Pi stores them in MariaDB, computes fire and integrity alerts, and publishes its findings to an authenticated AWS dashboard. It can also evaluate a recorded CSV or JSON file with the same detector.

| To use SensorMesh for… | What you need | Setup below |
|---|---|---|
| Evaluating a file | AWS dashboard and Pi upload worker. Both ESPs can be off. | 1–3, then 6 |
| Monitoring sensors locally | Two wired ESP32s, MariaDB, Pi receiver and detector | 1, 4 and 5 |
| Monitoring live readings on AWS | The local sensor system plus the AWS dashboard and Pi worker | 1–5 |

```text
Protected ESP32 ── HTTPS ─┐
                          ├─ Pi receiver → MariaDB → Pi detector → local status and incidents
Bait ESP32 ─────── HTTP ──┘                                      │
                                                                 ↓
Windows browser ← CloudFront dashboard ← AWS API and DynamoDB ← Pi publisher
       └─ upload CSV/JSON → AWS job queue ↔ Pi evaluation worker ─┘
```

Only the Pi sends telemetry to AWS. The dashboard starts with **Waiting for Pi data** until a live snapshot arrives. A user can also open a completed file evaluation. **Status** always describes the live installation, including when the user is reviewing an older recording.

The main Windows project is in `P:\Projects\SensorMesh`. Both the Pi runtime and the AWS CloudShell deployment workspace use `~/Desktop/SensorMesh` under their respective login accounts. CloudFront serves the deployed S3 assets.

On a clean deployment, inventory previous SensorMesh uploads, switch to the current package, and verify the receiver, detector, worker and dashboard before removing superseded archives and extracted release copies. Preserve active configuration, credentials, calibration, database rows, reports and the existing AWS stack.

## 1. Prepare the Pi and Windows

This guide uses Raspberry Pi OS 11 Bullseye on a Pi 4B, Windows 11 PowerShell, Arduino IDE, two ESP32 Dev Modules, two DHT22s and two 3.3 V-compatible digital flame modules. For local telemetry, the boards must be able to reach the Pi on the lab Wi-Fi. The Pi needs outbound HTTPS for AWS. Windows needs a route to the Pi for the installation over SSH.

**Pi terminal**

```bash
mkdir -p ~/Desktop/SensorMesh
cd ~/Desktop/SensorMesh
hostname -I
whoami
```

**Windows PowerShell** — keep this terminal open for later commands. Replace the last known Pi address below with the current one if it changed.

```powershell
Set-Location 'P:\Projects\SensorMesh'
$PiAddress = '10.209.26.111'
$PiUser = 'aakanksh05'
$PiLogin = "$PiUser@$PiAddress"
Test-NetConnection $PiAddress -Port 22
```

Expect `TcpTestSucceeded : True`. If port 22 is closed, enable **SSH** in `sudo raspi-config` under **Interface Options**. Verify the Pi's SSH host fingerprint when first prompted. If this Windows installation already trusts this same Pi under its previous address, you can add `-KnownHostAlias 10.81.232.111` to the worker transfer command below, and `-o HostKeyAlias=10.81.232.111` to SCP.

| Folder | What to open |
|---|---|
| [AWS](AWS/dashboard/README.md) | [Dashboard v1.4 release](AWS/SensorMesh-Dashboard-v1.4.zip) and deployment sources |
| [Pi](Pi/README.md) | [Pi release](Pi/SensorMesh-Pi.zip), database schema, receiver, detector and worker |
| [ESP](ESP/README.md) | [Protected sketch](ESP/secure/secure.ino) and [bait sketch](ESP/bait/bait.ino) |
| [Windows](Windows) | [Worker installer](Windows/Send-PiUpload.ps1) and [manual trial files](Windows/Demo-Scenarios) |

## 2. Deploy the dashboard and create a login

Open **AWS CloudShell → Actions → Upload file** and select `AWS/SensorMesh-Dashboard-v1.4.zip`. Use the account, region and stack name of your installation. An update to the same stack preserves the Cognito login. The defaults below match this project. CloudFormation provisions S3, CloudFront, Cognito, API Gateway, Lambda, DynamoDB and IAM resources, which can incur charges.

**AWS CloudShell Bash**

```bash
mkdir -p "$HOME/Desktop/SensorMesh"
mv "$HOME/SensorMesh-Dashboard-v1.4.zip" "$HOME/Desktop/SensorMesh/"
cd "$HOME/Desktop/SensorMesh"
unzip -o SensorMesh-Dashboard-v1.4.zip
pwsh -NoProfile -File ./Deploy-AWS.ps1 -Region us-east-1 -StackName sensormesh-dashboard
```

Once deployment finishes, run:

```bash
jq '{WebsiteUrl, UserPoolId, Region, UploadTable, PiWorkerPolicyArn}' deployment-outputs.json
```

`WebsiteUrl` is the dashboard login link. Keep `Region`, `UploadTable` and `PiWorkerPolicyArn` for section 3. If your username already works, sign in. For a **new user**, run in the same CloudShell directory:

```bash
python3 Create-User.py \
  --pool "$(jq -er '.UserPoolId' deployment-outputs.json)" \
  --region "$(jq -er '.Region' deployment-outputs.json)" \
  --username Admin
jq -r '.WebsiteUrl' deployment-outputs.json
```

Enter a password of at least 12 characters with uppercase, lowercase, a number and a symbol. The password prompts hide your input. Type `RESET` only to change an existing user's password. Open the printed HTTPS link and sign in. [Dashboard installation reference](AWS/dashboard/QUICK_START.txt)

## 3. Install the Pi upload worker and live publisher

In **AWS IAM**, attach the managed policy named by `PiWorkerPolicyArn` to the dedicated user or role whose credentials the Pi will use. The Cognito account signs a person into the dashboard; the IAM identity lets the Pi claim jobs, publish snapshots and return evaluations. For a university-managed account, obtain the approved worker credentials from the administrator.

**Windows PowerShell**

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Windows\Send-PiUpload.ps1 -PiAddress $PiAddress -PiUser $PiUser
```

Expect `UPLOAD VERIFIED`. The installer checks the transfer, runs its bundled evaluator checks and installs the worker under `~/Desktop/SensorMesh/upload-worker/current`. Section 4 installs the separate live receiver.

**Pi terminal** — install the cloud dependencies. For a dedicated shared-credentials profile, enter its credentials at the prompts. Skip `aws configure` if the profile is already provisioned. Temporary university credentials also need their current session token in the profile and must be renewed at expiry.

```bash
cd ~/Desktop/SensorMesh
sudo apt update
sudo apt install -y python3-boto3 awscli
aws configure --profile sensormesh-pi
aws sts get-caller-identity --profile sensormesh-pi
```

Confirm the returned identity owns the worker permissions. On first setup, create the environment file below. Enter the **physical table name** printed as `UploadTable`. For an upgrade of the same stack, reuse the existing environment file. If the stack was replaced, update the table and IAM policy to match the new outputs.

```bash
cd ~/Desktop/SensorMesh
cp -n upload-worker/current/detector_rules.json ./detector_rules.json
mkdir -p -m 700 private
read -r -p 'UploadTable from CloudShell: ' table
read -r -p 'Region from CloudShell: ' region
(umask 077
 printf 'SENSORMESH_UPLOAD_TABLE=%s\nAWS_DEFAULT_REGION=%s\nAWS_PROFILE=sensormesh-pi\n' \
   "$table" "$region" > private/upload-worker.env
)
```

Install the current service unit, including on upgrades. Its `--live-root` option enables v1.4 live publishing.

```bash
mkdir -p ~/.config/systemd/user
install -m 644 upload-worker/current/sensormesh-upload.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable sensormesh-upload.service
systemctl --user restart sensormesh-upload.service
sudo loginctl enable-linger "$(id -un)"
systemctl --user is-active sensormesh-upload.service
journalctl --user -u sensormesh-upload.service -n 20 --no-pager
```

Expect `active` and `Upload worker running for table ...`. Check subsequent journal lines for AWS connection errors. **For file-only testing, continue directly to section 6.**

## 4. Set up MariaDB and the live receiver

**Windows PowerShell**

```powershell
scp.exe .\Pi\SensorMesh-Pi.zip ($PiLogin + ':~/Desktop/SensorMesh/')
```

**Pi terminal**

```bash
cd ~/Desktop/SensorMesh
sudo apt install -y mariadb-server python3-pymysql unzip openssl
sudo systemctl enable --now mariadb
unzip -o ./SensorMesh-Pi.zip pi_receiver.py pi_alert_engine.py pi_fuzzy.py
unzip -n ./SensorMesh-Pi.zip detector_rules.json create_database.sql
sudo mariadb < create_database.sql
```

The schema creates `sensormesh_midsem.secure` and `sensormesh_midsem.bait`. Both contain `sno`, `time`, `dht` and `flame`. The Pi records UTC receipt time. The DHT column contains temperature and relative humidity together. Flame is `0` for clear, `1` for detected or SQL `NULL` when unavailable. You can inspect these same tables in phpMyAdmin.

**Existing installation:** If both boards already send readings successfully, keep your private receiver configuration, certificates and device tokens. Continue to section 5.

<details>
<summary>First installation only — database login, receiver configuration and TLS</summary>

From the Pi project directory, open the MariaDB console with `sudo env MYSQL_HISTFILE=/dev/null mariadb`. Choose a new database password and replace the placeholder before entering this SQL:

```sql
CREATE USER 'sensormesh_receiver'@'localhost' IDENTIFIED BY 'REPLACE_WITH_NEW_DB_PASSWORD';
GRANT SELECT, INSERT ON sensormesh_midsem.secure TO 'sensormesh_receiver'@'localhost';
GRANT SELECT, INSERT ON sensormesh_midsem.bait TO 'sensormesh_receiver'@'localhost';
EXIT;
```

**Pi terminal** — enter that same database password at the hidden prompt. This creates separate random tokens for the devices. Exclusive creation protects any existing configuration.

```bash
cd ~/Desktop/SensorMesh
mkdir -p -m 700 private
(
  umask 077
  python3 - <<'PY'
from getpass import getpass
from pathlib import Path
import json
import secrets

config = {
    "db_user": "sensormesh_receiver",
    "db_password": getpass("MariaDB password for sensormesh_receiver: "),
    "secure_token": secrets.token_hex(32),
    "bait_token": secrets.token_hex(32),
}
with Path("private/receiver_config.json").open("x") as out:
    json.dump(config, out, indent=2)
PY
)
```

For a new receiver, create its TLS certificate using the Pi's reachable IPv4 address. A DHCP reservation helps keep this address stable. For the protected board, `PI_HOST` must match the certificate identity.

```bash
cd ~/Desktop/SensorMesh
(
  set -e
  umask 077
  if [ -e private/server.key ] || [ -e private/server.crt ]; then
    echo 'Existing receiver TLS identity found. Keeping it.'
    exit 1
  fi
  read -r -p 'Pi LAN IPv4 address: ' pi_ip
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 \
    -keyout private/server.key -out private/server.crt \
    -subj "/CN=$pi_ip" -addext "subjectAltName=IP:$pi_ip" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "extendedKeyUsage=serverAuth"
  openssl x509 -in private/server.crt -noout -dates -ext subjectAltName
)
```

Use the **public** `server.crt` as the firmware trust anchor. The server key, receiver configuration, populated sketch headers and AWS credentials belong in private storage.

</details>

## 5. Wire, flash and verify the ESP32s

Disconnect power before wiring. Give each ESP its own DHT22 and flame module. Power both modules in parallel from their board and connect both grounds to GND.

| ESP32 pin | Connection on each board |
|---|---|
| 3V3 | DHT22 VCC and 3.3 V-compatible flame module VCC |
| GND | Both sensor ground pins |
| GPIO15 / D15 | DHT22 DATA. A bare DHT22 needs a pull-up from DATA to 3V3; 10 kΩ is suitable. Check whether your module already has one. |
| GPIO2 / D2 | Flame module digital output (DO). Leave analog output (AO) disconnected. |

**Arduino IDE on Windows**

1. Install **esp32 by Espressif Systems** (3.x) in Boards Manager and select **ESP32 Dev Module**. Install **ArduinoJson** (7.x), **DHT sensor library by Adafruit** and **Adafruit Unified Sensor** via Library Manager. [ESP32 board installation](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html)
2. Keep `node.h` and `flame_config.h` beside each sketch. On a new installation copy each sketch's `secrets.example.h` to `secrets.h`. Fill in `WIFI_SSID`, `WIFI_PASSWORD` and `PI_HOST` (current Pi address without a scheme or port). Assign the matching `secure_token` or `bait_token` to `DEVICE_TOKEN`. For the protected board, copy the full public PEM certificate, including its BEGIN and END lines, into `CA_CERT`.
3. Upload [secure.ino](ESP/secure/secure.ino) to **COM5** and [bait.ino](ESP/bait/bait.ino) to **COM7**. Use 115200 for upload and Serial Monitor. If Windows renumbers the ports, unplug and reconnect one board to identify it.
4. Allow the protected ESP to synchronize its clock over NTP for certificate validation. It sends authenticated telemetry over HTTPS to port 8443. The bait sends its own token over plaintext HTTP to port 5000; keep this traffic on the controlled lab network.

**Pi terminal 1** — run one receiver. If yours is already running, watch its terminal or existing `receiver.log`.

```bash
cd ~/Desktop/SensorMesh
python3 -u pi_receiver.py
```

Expect `READY: bait HTTP :5000; secure HTTPS :8443` followed by lines from **both** roles with DHT, flame and sequence values.

**Pi terminal 2** — run one detector:

```bash
cd ~/Desktop/SensorMesh
python3 -u pi_alert_engine.py --mode hybrid
```

**Pi terminal 3** — check stored readings and the Pi's decision:

```bash
cd ~/Desktop/SensorMesh
sudo mariadb sensormesh_midsem -e "SET time_zone='+00:00'; SELECT * FROM secure ORDER BY sno DESC LIMIT 3; SELECT * FROM bait ORDER BY sno DESC LIMIT 3;"
python3 -m json.tool alerts/latest_status.json
```

For calibration, place the modules side by side facing the same direction. Check that each reads `0` in clear conditions, changes to `1` under your controlled sensor test stimulus and returns to `0` after removal. If one is inverted, compare the raw DO levels in Serial Monitor and adjust `SENSOR_FLAME_ACTIVE_LOW` in that sketch's `flame_config.h`. If the raw level never changes, inspect DO wiring, ground and module sensitivity first. Measure the normal bait-minus-protected temperature offset and set `temperature_offset_c` in `detector_rules.json`. Restart the detector and worker after changing calibration.

On **Overview**, compare the values and observation time with the Pi's output. Click the bottom-left device status panel to inspect freshness. The dashboard marks the Pi stale after 20 seconds without a newer detector timestamp.

## 6. Upload CSV/JSON and replay a report

1. Sign in and open **Upload CSV/JSON**. Choose a recording from your PC, such as [normal operation](Windows/Demo-Scenarios/01-normal.csv), and select **Send to Raspberry Pi**. A queued job has reached AWS. A completed job has a Pi evaluation.
2. Select **View on dashboard**. Compare the final verdict, strongest integrity alert, first fire alert and peak fuzzy score. For [false alarm followed by recovery](Windows/Demo-Scenarios/03-bait-false-alarm-recovery.csv), the expected strongest security alert is `BREACH_ALERT` and the expected final status is `NORMAL`.
3. Download the completed evaluation JSON and upload it as a new job. With the same measurements and rules, compare the verdicts and peak score. Select **Return to live Pi** to resume live monitoring. File evaluation leaves the live database untouched.

CSV uses the following header. JSON accepts a `readings` array of objects with the same fields. Include rows from both `secure` and `bait`, use timezone-qualified ISO timestamps, and keep each device/timestamp pair unique.

```csv
timestamp_utc,device,temperature_c,humidity_percent,flame
```

Use °C for temperature and percent for relative humidity. When the DHT reading fails, use blank CSV cells or JSON `null` for both DHT values. Files can contain up to 1,000 observations, 512 KiB as uploaded and 128 KiB after normalization to CSV. Replaying an export requires its recorded measurements. The [trial guide](Windows/Demo-Scenarios/Trial-guide.txt) describes the expected outcomes for all nine CSV/JSON pairs.

## How to interpret the result

| Observation | Interpretation under the default rules |
|---|---|
| Both fresh, aligned devices report flame | Immediate fire alert, even with flat temperatures. |
| Flame states disagree while both temperatures show sustained warming | Fire alert. Persistent disagreement can also produce an integrity watch. |
| Neither device reports flame while both temperatures rise | Heating warning. |
| One device reports flame while temperatures stay flat | Physical warning and possible integrity breach. Prolonged disagreement can escalate. |
| Missing, stale or unaligned readings | Health or alignment alert. A fresh single-device flame observation remains visible. |

The Pi keeps 120 seconds of history. It pairs readings at most 4 seconds apart and accepts current readings up to 10 seconds old. A 30-second temperature trend requires at least five samples spanning 15 seconds. A rise requires at least 1 °C net increase, a fitted slope of at least 2 °C/min, and warming in both halves of the window.

The fuzzy integrity score combines temperature difference, slope difference and flame-disagreement duration. Default thresholds are **35 for watch** and **70 for alert**. Escalation also requires at least three distinct pairs plus either a calibrated temperature gap of at least 3 °C for 5 seconds or same-direction flame disagreement for 30 seconds. The score measures support for the rules. Independent evidence is needed to confirm compromise or identify the source. [Detector settings](Pi/detector_rules.json) · [Detector details and incident records](Pi/README.md)

## Daily operation and troubleshooting

For live sessions run MariaDB, the receiver, the detector and the worker. Stop foreground receiver and detector processes with **Ctrl+C** in their terminals. On the Pi, use `systemctl --user stop sensormesh-upload.service` to stop AWS polling and `systemctl --user start sensormesh-upload.service` to resume it.

| Symptom | What to check |
|---|---|
| Stack is `CREATE_IN_PROGRESS` | Let the existing deployment finish. If the script exited before publishing the site, rerun it against the same completed stack. |
| Dashboard login fails | Confirm the login URL and user pool came from the same stack. For a rejected password, use the policy in section 2. |
| Protected ESP sends no rows | Check NTP, Wi-Fi client isolation, `PI_HOST`, certificate dates and certificate identity. HTTP 401 points to the device token. |
| Receiver reports a database error | Check MariaDB, the receiver account grants and the four columns in each table. |
| Fuzzy score is unavailable | Inspect `health_alerts` and `integrity.state` in `alerts/latest_status.json`. Fresh paired readings need enough history for the trend. |
| Upload stays queued | Check `journalctl --user -u sensormesh-upload.service -n 30 --no-pager`. Verify the table, region, IAM policy, credential expiry and internet connectivity. |
| Uploads complete but live data is missing | Check that the detector timestamp advances, `python3-pymysql` is installed, and `systemctl --user cat sensormesh-upload.service` includes `--live-root`. |

Cloud snapshots and jobs expire after 24 hours. Download findings you want to retain. The live cloud view includes up to 400 recent observations, six recent closed incidents and any active incident. The full local source records are in MariaDB and `~/Desktop/SensorMesh/alerts/`.
