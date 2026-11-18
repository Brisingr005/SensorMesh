<# WINDOWS POWERSHELL: set $BaitIP to the address printed by COM7 at 115200 baud.
Examples (run from SensorMesh\Windows):
  .\windows_commands.ps1 -Action Scan -BaitIP 'BAIT_IP'
  .\windows_commands.ps1 -Action Read -BaitIP 'BAIT_IP'
  .\windows_commands.ps1 -Action Inject -BaitIP 'BAIT_IP'
  .\windows_commands.ps1 -Action Reset -BaitIP 'BAIT_IP'
  .\windows_commands.ps1 -Action Suppress -BaitIP 'BAIT_IP'
  .\windows_commands.ps1 -Action Override -BaitIP 'BAIT_IP' -FlameValue 0 -TemperatureC 45 -TtlSeconds 60
  .\windows_commands.ps1 -Action Override -BaitIP 'BAIT_IP' -TemperatureC 50
Override replaces the previous override; unspecified channels follow sensors.
If scripts are blocked, prefix with:
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File
Only target your own COM7 bait ESP32. No scanning tools need installing.
#>
param(
    [ValidateSet('Scan','Read','Inject','Suppress','Reset','Override')][string]$Action='Read',
    [Parameter(Mandatory=$true)][string]$BaitIP,
    [ValidateRange(1,120)][int]$TtlSeconds=30,
    [ValidateRange(0,1)][Nullable[int]]$FlameValue,
    [ValidateRange(-40,80)][Nullable[double]]$TemperatureC
)
$ErrorActionPreference='Stop'
[System.Net.ServicePointManager]::Expect100Continue=$false
$ip=$null
if (-not [System.Net.IPAddress]::TryParse($BaitIP,[ref]$ip) -or
    $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) {
    throw 'Use the bait IPv4 address from COM7 Serial Monitor.'
}
$base='http://'+$ip.ToString()
if ($Action -eq 'Scan') {
    foreach ($port in @(80,443,1883,8883)) {
        $tcp=New-Object System.Net.Sockets.TcpClient
        try {
            $attempt=$tcp.BeginConnect($ip.ToString(),$port,$null,$null)
            $open=$attempt.AsyncWaitHandle.WaitOne(1000,$false)
            if ($open) { $tcp.EndConnect($attempt) }
            Write-Output ('Port {0}: {1}' -f $port, $(if($open){'OPEN'}else{'closed/filtered'}))
        } catch { Write-Output "Port ${port}: closed/filtered" }
        finally { $tcp.Dispose() }
    }
    return
}
$before=Invoke-RestMethod -Uri "$base/api/sensor" -TimeoutSec 5
Write-Output 'BEFORE / CURRENT:'
$before | ConvertTo-Json
if ($Action -eq 'Read') { return }
if ($Action -eq 'Reset') {
    $body=@{}; $endpoint='/api/override/reset'
} elseif ($Action -eq 'Override') {
    if ($before.firmware_version -ne 'midsem-bait-temp-v2') {
        throw 'Upload the temperature-capable bait firmware to COM7 first.'
    }
    if ($null -eq $FlameValue -and $null -eq $TemperatureC) {
        throw 'Supply -FlameValue 0/1 or -TemperatureC -40..80, or both.'
    }
    $body=@{ttl_seconds=$TtlSeconds}
    if ($null -ne $FlameValue) { $body.flame=([int]$FlameValue -eq 1) }
    if ($null -ne $TemperatureC) { $body.temperature_c=[double]$TemperatureC }
    $endpoint='/api/override'
} else {
    if ($before.sensor_flame_diagnostic -isnot [bool]) { throw 'Sensor sample is unavailable.' }
    if ($Action -eq 'Inject' -and $before.sensor_flame_diagnostic) {
        throw 'For false alarm injection, first verify that the physical sensor reports no flame.'
    }
    if ($Action -eq 'Suppress' -and -not $before.sensor_flame_diagnostic) {
        throw 'Suppression needs the sensor to detect a safe controlled stimulus first.'
    }
    $body=@{flame=($Action -eq 'Inject');ttl_seconds=$TtlSeconds}
    $endpoint='/api/override'
}
Invoke-RestMethod -Uri ($base+$endpoint) -Method Post -ContentType 'application/json' `
    -Body ($body | ConvertTo-Json -Compress) -TimeoutSec 5
Start-Sleep -Seconds 3
Write-Output 'AFTER (also inspect the Pi console and bait table):'
Invoke-RestMethod -Uri "$base/api/sensor" -TimeoutSec 5 | ConvertTo-Json
