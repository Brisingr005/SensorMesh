# Release verification

Run node --test tests/data.test.mjs tests/uploads.test.mjs in the dashboard directory. From a full checkout with PyYAML, boto3 and moto installed, run python tests/test_upload_roundtrip.py there. Internal test measurements are outside the hosted public directory.

After deployment, sign in, verify the empty or stale state with the Pi offline, then compare a published timestamp with the local detector. A completed recording can be displayed and exported independently of the live Pi readings.
