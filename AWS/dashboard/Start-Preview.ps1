$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
Write-Host 'Open http://127.0.0.1:8080 to view the sign-in screen.'
Write-Host 'Ctrl+C stops this local server.'
python -m http.server 8080 --bind 127.0.0.1 --directory public
