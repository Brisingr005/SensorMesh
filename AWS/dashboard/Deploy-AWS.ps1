param(
    [ValidatePattern('^[a-z][a-z0-9-]+$')][string]$Region = 'us-east-1',
    [ValidatePattern('^[a-zA-Z][a-zA-Z0-9-]{0,63}$')][string]$StackName = 'sensormesh-dashboard'
)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command aws -ErrorAction SilentlyContinue)) { throw 'Install AWS CLI v2 first; see README.md.' }
function Run-Aws {
    param([string[]]$Arguments)
    & aws @Arguments --no-cli-pager
    if ($LASTEXITCODE -ne 0) { throw "AWS command failed: $($Arguments[0]) $($Arguments[1])" }
}
Write-Host 'Deploying SensorMesh hosting, Cognito and the upload queue.'
Run-Aws -Arguments @('cloudformation','deploy','--template-file',(Join-Path $PSScriptRoot 'infrastructure.yaml'),'--stack-name',$StackName,'--region',$Region,'--capabilities','CAPABILITY_IAM','--no-fail-on-empty-changeset')
$raw = Run-Aws -Arguments @('cloudformation','describe-stacks','--stack-name',$StackName,'--region',$Region,'--output','json')
$stack = ($raw | ConvertFrom-Json).Stacks[0]
$outputs = @{}
foreach ($item in $stack.Outputs) { $outputs[$item.OutputKey] = $item.OutputValue }
$destination = Join-Path $PSScriptRoot 'upload'
New-Item -ItemType Directory -Force -Path $destination | Out-Null
$public = Join-Path $PSScriptRoot 'public'
Copy-Item -Path (Join-Path $public '*') -Destination $destination -Recurse -Force
$config = @{auth=@{region=$Region;clientId=$outputs.ClientId};localPreview=$false;uploadsEnabled=$true;dataMode='pi'} | ConvertTo-Json -Depth 4
$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $destination 'config.json'),$config,$utf8)
Run-Aws -Arguments @('s3','sync',$public,('s3://' + $outputs.BucketName),'--exclude','config.json','--region',$Region,'--cache-control','public,max-age=300')
# Explicit JavaScript MIME avoids Windows MIME-registry differences for .mjs files.
foreach ($module in Get-ChildItem -LiteralPath $public -Filter '*.mjs' -File) {
    Run-Aws -Arguments @('s3','cp',$module.FullName,('s3://' + $outputs.BucketName + '/' + $module.Name),'--region',$Region,'--content-type','text/javascript','--cache-control','public,max-age=300')
}
Run-Aws -Arguments @('s3','cp',(Join-Path $destination 'config.json'),('s3://' + $outputs.BucketName + '/config.json'),'--region',$Region,'--content-type','application/json','--cache-control','no-cache,no-store')
Run-Aws -Arguments @('cloudfront','create-invalidation','--distribution-id',$outputs.DistributionId,'--paths','/*')
$outputs | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'deployment-outputs.json') -Encoding UTF8
Write-Host "Dashboard: $($outputs.WebsiteUrl)"
Write-Host "Cognito user pool: $($outputs.UserPoolId)"
Write-Host 'Create a username/password in Cognito as explained in README.md. Distribution propagation may take several minutes.'

Write-Host "Pi worker table: $($outputs.UploadTable)"
Write-Host "Pi worker policy: $($outputs.PiWorkerPolicyArn)"
