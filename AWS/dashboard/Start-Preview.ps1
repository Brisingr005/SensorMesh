$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
Write-Host 'Open http://127.0.0.1:8080 and choose Explore demo dashboard.'
Write-Host 'Ctrl+C stops this local server.'
python -m http.server 8080 --bind 127.0.0.1 --directory public
