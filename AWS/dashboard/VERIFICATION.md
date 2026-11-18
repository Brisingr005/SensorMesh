# Release verification

Completed locally:
- JavaScript syntax validation and all five Node test groups passed.
- PowerShell deployment and preview scripts parsed without errors.
- Python administrator helper parsed without errors.
- Browser login displays Username and Password; no Remember me or Forgot password.
- Local demo entry opened the dashboard without requesting credentials.
- Desktop overview reviewed at 1920x1080; charts, sensor cards and alert panel visible.
- All navigation destinations opened. Readings pagination advanced both tables.
- Resolved incident filter removed the active record; INC-013 opened its own details.
- JSON report generation created a downloadable report and session-history row.
- Stale protected-device scenario showed stale telemetry.
- Mobile layout checked at 390x844; document width did not overflow the viewport.
- Sign-out returned to the username login screen.
- No browser console errors were observed during the checked flows.

Still requires an AWS account after deployment:
- CloudFormation resource provisioning and student-account service eligibility.
- Real Cognito credential acceptance/rejection and first-password challenge.
- CloudFront distribution propagation, headers and hosted-site behavior.
- Live Pi data integration and detection accuracy (outside this demo frontend release).

Automated authentication tests use mocked Cognito responses, not live AWS credentials.
Print-to-PDF uses the browser's print dialog; generated reports are not an AWS archive.
