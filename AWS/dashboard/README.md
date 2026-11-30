# SensorMesh dashboard 1.4

Use the [installation and upgrade commands](QUICK_START.txt) to deploy to the existing stack and connect its Pi worker.

The authenticated dashboard uses two sources. Live monitoring reads the shared Pi detector snapshot and measurements via GET /api/live. Completed uploads are private to the Cognito user who submitted the job. The Pi supplies the verdict for both sources. The browser shows an empty state until it receives data. Connectivity on the Status page always refers to the live installation.

The live feed carries up to 400 recent measurements and summaries from the most recent six closed incidents plus the active incident. The Pi is marked stale after 20 seconds without an updated detector timestamp. ESP freshness uses the configured detector threshold. Cloud records expire after 24 hours. The Pi retains its database and incident files.

CSV and JSON exports contain recorded UTC timestamps, device, temperature_c, humidity_percent and flame. In Upload CSV/JSON choose a file, submit it, then select View on dashboard after evaluation. Download the evaluation JSON to replay it with the worker's current settings.

The stack includes private S3 hosting, CloudFront, Cognito, API Gateway, Lambda and DynamoDB. The Pi uses outbound HTTPS and its existing scoped worker identity. Cloud charges depend on usage. For a working installation, use the deployed HTTPS URL.
