param(
    [ValidateSet('Scan','Breach','Read','Inject','Suppress','Override','Reset')]
    [string]$Action = 'Read',
    [string]$BaitIP = '10.74.24.38',
    [string]$Subnet,
    [int[]]$Ports = (@(1..1024) + @(1080,1194,1433,1521,1723,1883,2049,2082,2083,2222,2375,2376,3000,3128,3306,3389,3478,3690,4444,5000,5432,5555,5601,5672,5683,5900,5901,6379,6443,6667,7000,7070,7777,8000,8008,8080,8081,8086,8088,8123,8443,8883,8888,9000,9090,9100,9200,9418,9999,10000,11211,27017,32400)),
    [string]$SecretsPath = (Join-Path $PSScriptRoot '..\ESP\bait\secrets.h'),
    [ValidateRange(1,120)][int]$TtlSeconds = 60,
    [ValidateRange(0,1)][Nullable[int]]$FlameValue,
    [ValidateRange(-40,80)][Nullable[double]]$TemperatureC
)
$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------------------
# Helpers shared by the scan, breach and targeted actions.
# ---------------------------------------------------------------------------

# Read the operator password (CONTROL_PASSWORD) from the bait's private
# secrets.h so override requests authenticate without a manual prompt. The
# value is never printed; it goes only into a short-lived curl config file.
function Get-OperatorPassword {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $null }
    $text = Get-Content -LiteralPath $Path -Raw
    if ($text -match 'CONTROL_PASSWORD\s*\[\s*\]\s*=\s*"([^"]*)"') {
        if ($Matches[1].Length -ge 1) { return $Matches[1] }
    }
    return $null
}

# Work out which /24 to sweep: an explicit -Subnet, else the active Wi-Fi.
function Get-LocalSubnetBase {
    param([string]$SubnetArg)
    if ($SubnetArg) {
        $trimmed = $SubnetArg.Trim()
        if ($trimmed -match '^(\d{1,3}\.\d{1,3}\.\d{1,3})(\.\d{1,3})?(/\d{1,2})?$') {
            return $Matches[1]
        }
        throw "Could not parse -Subnet '$SubnetArg'. Use e.g. 10.74.24.0/24 or 10.74.24."
    }
    $candidate = Get-NetIPConfiguration |
        Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address } |
        Select-Object -First 1
    if (-not $candidate) {
        throw 'No active IPv4 network with a default gateway found. Pass -Subnet, e.g. -Subnet 10.74.24.0/24.'
    }
    $ipv4 = ($candidate.IPv4Address | Select-Object -First 1).IPAddress
    return (($ipv4 -split '\.')[0..2] -join '.')
}

# TCP connect-scan of one host. Fires short async connects in bounded bursts
# (works even when ICMP ping is filtered) and returns the open ports. Uses a
# Stopwatch, not per-port cmdlets, so it stays fast in a tight loop.
$script:PortProbe = {
    param($Targets, $PortList, $TimeoutMs, $Burst)
    foreach ($TargetIP in $Targets) {
        $open = New-Object System.Collections.ArrayList
        for ($i = 0; $i -lt $PortList.Count; $i += $Burst) {
            $end = [Math]::Min($i + $Burst - 1, $PortList.Count - 1)
            $chunk = $PortList[$i..$end]
            $pending = New-Object System.Collections.ArrayList
            foreach ($port in $chunk) {
                $client = New-Object System.Net.Sockets.TcpClient
                try {
                    $async = $client.BeginConnect($TargetIP, $port, $null, $null)
                    [void]$pending.Add([pscustomobject]@{ Port = $port; Client = $client; Async = $async })
                } catch {
                    try { $client.Close() } catch { }
                }
            }
            # Fire the whole burst, wait once, then read results. Avoids a
            # blocking WaitOne per port, which dominated the runtime.
            Start-Sleep -Milliseconds $TimeoutMs
            foreach ($p in $pending) {
                try { if ($p.Client.Connected) { [void]$open.Add($p.Port) } } catch { }
                finally { try { $p.Client.Close() } catch { } }
            }
        }
        if ($open.Count -gt 0) {
            [pscustomobject]@{ IP = $TargetIP; OpenPorts = ($open | Sort-Object) }
        }
    }
}

# Patient variant used on the handful of live hosts: one connect at a time with
# an early-exit wait. A closed port returns a reset almost instantly; only a
# filtered/dropped port waits the full timeout. Gentle enough that a slow,
# single-threaded device (the ESP bait's web server) answers reliably, which it
# does not under the parallel burst above.
$script:PatientProbe = {
    param($Targets, $PortList, $TimeoutMs)
    foreach ($TargetIP in $Targets) {
        $open = New-Object System.Collections.ArrayList
        foreach ($port in $PortList) {
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $async = $client.BeginConnect($TargetIP, $port, $null, $null)
                if ($async.AsyncWaitHandle.WaitOne($TimeoutMs)) {
                    try { $client.EndConnect($async); if ($client.Connected) { [void]$open.Add($port) } } catch { }
                }
            } catch { } finally { try { $client.Close() } catch { } }
        }
        if ($open.Count -gt 0) {
            [pscustomobject]@{ IP = $TargetIP; OpenPorts = ($open | Sort-Object) }
        }
    }
}

# Run the probe in parallel: split the targets into $Workers blocks, one
# runspace per block (far fewer runspaces than one-per-IP, so much less
# creation overhead).
function Invoke-ProbeSet {
    param([string[]]$Targets, [int[]]$Ports, [int]$TimeoutMs, [int]$Burst, [int]$Workers, [switch]$Patient)
    if ($Targets.Count -eq 0) { return @() }
    $workerCount = [Math]::Min($Workers, $Targets.Count)
    $blocks = @{}
    for ($i = 0; $i -lt $workerCount; $i++) { $blocks[$i] = New-Object System.Collections.ArrayList }
    for ($i = 0; $i -lt $Targets.Count; $i++) { [void]$blocks[$i % $workerCount].Add($Targets[$i]) }
    $pool = [RunspaceFactory]::CreateRunspacePool(1, $workerCount)
    $pool.Open()
    $jobs = @()
    for ($i = 0; $i -lt $workerCount; $i++) {
        $ps = [PowerShell]::Create()
        $ps.RunspacePool = $pool
        if ($Patient) {
            [void]$ps.AddScript($script:PatientProbe).AddArgument(@($blocks[$i])).AddArgument($Ports).AddArgument($TimeoutMs)
        } else {
            [void]$ps.AddScript($script:PortProbe).AddArgument(@($blocks[$i])).AddArgument($Ports).AddArgument($TimeoutMs).AddArgument($Burst)
        }
        $jobs += [pscustomobject]@{ PS = $ps; Handle = $ps.BeginInvoke() }
    }
    $results = New-Object System.Collections.ArrayList
    foreach ($j in $jobs) {
        try {
            $out = $j.PS.EndInvoke($j.Handle)
            foreach ($item in $out) { if ($item) { [void]$results.Add($item) } }
        } catch { }
        finally { $j.PS.Dispose() }
    }
    $pool.Close(); $pool.Dispose()
    return $results
}

# Sweep the subnet: a fast liveness pass across all 254 IPs, the ARP cache it
# populates (so a slow device that drops the burst is still found), then the
# full port scan plus a patient key-port probe on the live hosts. Returns the
# hosts with open ports, enriched with their MAC.
function Invoke-SubnetScan {
    param([string]$Prefix, [int[]]$PortList)
    $liveness = @(21,22,23,25,53,80,110,135,139,143,443,445,993,995,1433,3000,3306,3389,5000,5432,5900,7000,8000,8080,8081,8443,8888,9000)
    $allIPs = 1..254 | ForEach-Object { "$Prefix.$_" }
    $live = Invoke-ProbeSet -Targets $allIPs -Ports $liveness -TimeoutMs 600 -Burst 64 -Workers 96

    # Live-host list = TCP sweep hits, unioned with the ARP / neighbour cache the
    # sweep just populated. A slow device (the ESP bait) answers ARP reliably but
    # drops the rapid connect burst, so the ARP union is what keeps it from being
    # missed.
    $liveIPs = New-Object System.Collections.Generic.List[string]
    foreach ($e in $live) { if ($e -and -not $liveIPs.Contains($e.IP)) { [void]$liveIPs.Add($e.IP) } }
    try {
        Get-NetNeighbor -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -like "$Prefix.*" -and
                $_.LinkLayerAddress -and
                $_.LinkLayerAddress -ne '00-00-00-00-00-00' -and
                $_.LinkLayerAddress -ne 'FF-FF-FF-FF-FF-FF' -and
                $_.State -ne 'Unreachable'
            } | ForEach-Object {
                $last = [int](($_.IPAddress -split '\.')[3])
                if ($last -ge 1 -and $last -le 254 -and -not $liveIPs.Contains($_.IPAddress)) {
                    [void]$liveIPs.Add($_.IPAddress)
                }
            }
    } catch { }
    if ($liveIPs.Count -eq 0) { return @() }

    # Fast full port scan, plus a patient one-at-a-time probe of the key service
    # ports so a slow web device that ignored the burst (the ESP on TCP 80) is
    # still caught. Merge both passes into one unique, sorted port set per host.
    $deep = Invoke-ProbeSet -Targets @($liveIPs) -Ports $PortList -TimeoutMs 500 -Burst 300 -Workers 32
    $keyPorts = @(22,80,443,5000,8080,8443)
    $patient = Invoke-ProbeSet -Targets @($liveIPs) -Ports $keyPorts -TimeoutMs 1000 -Workers ([Math]::Min($liveIPs.Count,16)) -Patient

    $portsByIP = @{}
    foreach ($set in (@($deep) + @($patient))) {
        if (-not $set) { continue }
        if (-not $portsByIP.ContainsKey($set.IP)) { $portsByIP[$set.IP] = New-Object 'System.Collections.Generic.SortedSet[int]' }
        foreach ($p in $set.OpenPorts) { [void]$portsByIP[$set.IP].Add([int]$p) }
    }

    $rows = foreach ($entryIP in ($portsByIP.Keys | Sort-Object { [int](($_ -split '\.')[3]) })) {
        $openArr = @($portsByIP[$entryIP])
        if ($openArr.Count -eq 0) { continue }
        $mac = ''
        try {
            $nb = Get-NetNeighbor -IPAddress $entryIP -ErrorAction Stop |
                  Where-Object { $_.LinkLayerAddress -and $_.LinkLayerAddress -ne '00-00-00-00-00-00' } |
                  Select-Object -First 1
            if ($nb) { $mac = $nb.LinkLayerAddress }
        } catch { }
        [pscustomobject]@{
            IP        = $entryIP
            MAC       = $mac
            OpenPorts = ($openArr -join ',')
            PortList  = $openArr
        }
    }
    return @($rows)
}

# Send an override/reset to a target. Never throws; returns ok/exit/reply so
# callers (a targeted command, or the blind breach attempt) decide what to do.
function Invoke-Injection {
    param(
        [string]$TargetIP,
        [hashtable]$Body,
        [string]$Endpoint = '/api/override',
        [string]$SecretsPath
    )
    $url = "http://$TargetIP$Endpoint"
    $payload = [IO.Path]::GetTempFileName()
    $curlConfig = $null
    $pw = Get-OperatorPassword -Path $SecretsPath
    if ($pw) {
        $curlConfig = [IO.Path]::GetTempFileName()
        [IO.File]::WriteAllText($curlConfig, "user = `"operator:$pw`"`n")
    }
    $result = [ordered]@{ ok = $false; exit = $null; reply = $null }
    try {
        [IO.File]::WriteAllText($payload, ($Body | ConvertTo-Json -Compress))
        $curlArgs = @('-q','--silent','--show-error','--fail','--max-time','8','--noproxy','*','--digest')
        if ($curlConfig) { $curlArgs += @('--config', $curlConfig) }
        else { Write-Host 'Operator password not found in secrets.h; enter it at the prompt.'; $curlArgs += @('--user','operator') }
        $curlArgs += @('--header','Content-Type: application/json','--data-binary',"@$payload",$url)
        $reply = & curl.exe @curlArgs
        $result.exit = $LASTEXITCODE
        $result.reply = $reply
        if ($LASTEXITCODE -eq 0 -and $reply) {
            try { if ((($reply | ConvertFrom-Json).ok) -eq $true) { $result.ok = $true } } catch { }
        }
    } catch {
        $result.exit = -1
    } finally {
        try { [IO.File]::Delete($payload) } catch { }
        if ($curlConfig) { try { [IO.File]::Delete($curlConfig) } catch { } }
    }
    return [pscustomobject]$result
}

# Offline MAC-vendor (OUI) table, keyed by the first three octets. Only vendors
# we are confident about, so an unknown prefix falls back to a port-based role
# rather than a wrong name. Works with no internet, and reveals nothing about
# which host is the bait.
$script:OuiVendors = @{
    '20:50:0D'='Espressif'; '24:0A:C4'='Espressif'; '24:6F:28'='Espressif'; '24:B2:DE'='Espressif';
    '30:AE:A4'='Espressif'; '3C:71:BF'='Espressif'; '48:3F:DA'='Espressif'; '58:BF:25'='Espressif';
    '5C:CF:7F'='Espressif'; '7C:9E:BD'='Espressif'; '84:CC:A8'='Espressif'; '8C:AA:B5'='Espressif';
    '90:38:0C'='Espressif'; 'A4:CF:12'='Espressif'; 'B4:E6:2D'='Espressif'; 'C4:4F:33'='Espressif';
    'CC:50:E3'='Espressif'; 'DC:4F:22'='Espressif'; 'EC:FA:BC'='Espressif'; 'F4:CF:A2'='Espressif';
    'B8:27:EB'='Raspberry Pi'; 'DC:A6:32'='Raspberry Pi'; 'E4:5F:01'='Raspberry Pi';
    'D8:3A:DD'='Raspberry Pi'; '2C:CF:67'='Raspberry Pi'; '28:CD:C1'='Raspberry Pi';
}

# Map a MAC to a vendor via the table above. A locally-administered (randomised)
# address - common on phones - is reported as such rather than looked up.
function Get-OuiVendor {
    param([string]$Mac)
    if (-not $Mac) { return $null }
    $parts = ($Mac -replace '-',':').ToUpper() -split ':'
    if ($parts.Count -lt 3) { return $null }
    $first = [Convert]::ToInt32($parts[0],16)
    if ($first -band 2) { return 'randomised MAC' }
    $oui = ($parts[0..2] -join ':')
    if ($script:OuiVendors.ContainsKey($oui)) { return $script:OuiVendors[$oui] }
    return $null
}

# Describe a host from its open ports when no vendor name is available.
function Get-PortRole {
    param([int[]]$Ports)
    $p = @($Ports)
    if (($p -contains 135) -or ($p -contains 139) -or ($p -contains 445)) { return 'Windows host' }
    if (($p -contains 22) -and (($p -contains 5000) -or ($p -contains 8443) -or ($p -contains 3306) -or ($p -contains 8080))) { return 'Linux server' }
    if ($p -contains 53) { return 'router / DNS' }
    if (($p -contains 80) -or ($p -contains 443)) { return 'web / IoT device' }
    if ($p -contains 22) { return 'Linux host (SSH)' }
    return 'host'
}

# --- Fetch a real identity from the target itself (not inferred) -----------
# The bait exposes a self-identifying API; a general host leaks its web-server
# or SSH banner. Each call is short and best-effort.

# Server: header from a host's web server (e.g. "Apache/2.4.67 (Raspbian)").
function Get-HttpServerBanner {
    param([string]$IP, [int]$Port = 80)
    try {
        $hdrs = & curl.exe -s --max-time 3 -o NUL -D - "http://${IP}:${Port}/" 2>$null
        $line = $hdrs | Where-Object { $_ -match '^Server:' } | Select-Object -First 1
        if ($line) { return ($line -replace '^Server:\s*','').Trim() }
    } catch { }
    return $null
}

# SSH identification banner (e.g. "OpenSSH 8.4p1 (Raspbian)").
function Get-SshBanner {
    param([string]$IP)
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $a = $c.BeginConnect($IP, 22, $null, $null)
        if (-not $a.AsyncWaitHandle.WaitOne(1500)) { $c.Close(); return $null }
        $c.EndConnect($a)
        $stream = $c.GetStream()
        Start-Sleep -Milliseconds 300
        $buf = New-Object byte[] 160
        $n = $stream.Read($buf, 0, 160)
        $c.Close()
        if ($n -le 0) { return $null }
        $line = ([System.Text.Encoding]::ASCII.GetString($buf, 0, $n)).Trim()
        if ($line -match 'OpenSSH[_/]?([0-9][0-9A-Za-z.]*)') {
            $ver = $Matches[1]
            $os = if ($line -match 'Raspbian') { ' (Raspbian)' } elseif ($line -match 'Ubuntu') { ' (Ubuntu)' } elseif ($line -match 'Debian') { ' (Debian)' } else { '' }
            return "OpenSSH $ver$os"
        }
        if ($line) { return ($line -replace '^SSH-\d\.\d-','') }
    } catch { }
    return $null
}

# Ask the target what it is: a self-identifying device API first (the bait's
# /api/sensor device_id), then the web-server banner, then the SSH banner.
function Get-FetchedIdentity {
    param([string]$IP, [int[]]$Ports)
    $p = @($Ports)
    if ($p -contains 80) {
        try {
            $info = Invoke-RestMethod -Uri "http://$IP/api/sensor" -TimeoutSec 3 -MaximumRedirection 0 -ErrorAction Stop
            if ($info.device_id) { return [string]$info.device_id }
        } catch { }
        $srv = Get-HttpServerBanner -IP $IP -Port 80
        if ($srv) { return $srv }
    }
    if ($p -contains 22) {
        $ssh = Get-SshBanner -IP $IP
        if ($ssh) { return $ssh }
    }
    return $null
}

# Best available name for a host: this workstation, then an identity fetched
# from the target, then the inferred vendor + role, then the role alone.
function Get-DeviceName {
    param([string]$IP, [string]$Mac, [int[]]$Ports)
    if (-not $script:LocalIPs) { $script:LocalIPs = @((Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue).IPAddress) }
    if ($script:LocalIPs -contains $IP) { return "$env:COMPUTERNAME (this PC)" }
    $fetched = Get-FetchedIdentity -IP $IP -Ports $Ports
    if ($fetched) { return $fetched }
    $vendor = Get-OuiVendor -Mac $Mac
    $role = Get-PortRole -Ports $Ports
    if ($vendor -and $vendor -ne 'randomised MAC') { return "$vendor - $role" }
    return $role
}

# ---------------------------------------------------------------------------
# Action: Scan -- reconnaissance. Discover hosts, their open ports and a device
# name for each -- fetched from the target where possible (device API id, web
# or SSH banner), else inferred from MAC vendor / ports. The protected ESP runs
# no server, so it exposes no ports and does not appear.
# ---------------------------------------------------------------------------
if ($Action -eq 'Scan') {
    $prefix = Get-LocalSubnetBase -SubnetArg $Subnet
    Write-Host "Scanning $prefix.1-254 across $($Ports.Count) common ports ..." -ForegroundColor Cyan
    $rows = Invoke-SubnetScan -Prefix $prefix -PortList $Ports
    if (-not $rows) {
        Write-Host 'No hosts with open ports found. Check Wi-Fi, client isolation, or pass -Subnet.' -ForegroundColor Yellow
        return
    }
    $display = foreach ($entry in $rows) {
        [pscustomobject]@{
            IP        = $entry.IP
            MAC       = $entry.MAC
            OpenPorts = $entry.OpenPorts
            Device    = (Get-DeviceName -IP $entry.IP -Mac $entry.MAC -Ports $entry.PortList)
        }
    }
    $display | Format-Table -AutoSize
    Write-Host 'Devices with no open ports (such as the protected ESP) do not appear - they expose no attack surface.' -ForegroundColor DarkGray
    Write-Host ''
    Write-Host 'Run an interactive attack and pick a target with:' -ForegroundColor Cyan
    Write-Host '  .\breach.ps1 -Action Breach'
    return
}

# ---------------------------------------------------------------------------
# Action: Breach -- the ethical-hacker demo. Scan, list every host with an
# open port as a numbered target, let the operator pick one blindly, and try
# to inject false fire data. Only a host with an open control endpoint (the
# bait) accepts it; everything else refuses -- that is the point.
# ---------------------------------------------------------------------------
if ($Action -eq 'Breach') {
    $prefix = Get-LocalSubnetBase -SubnetArg $Subnet
    Write-Host "Scanning $prefix.1-254 across $($Ports.Count) common ports ..." -ForegroundColor Cyan
    $rows = Invoke-SubnetScan -Prefix $prefix -PortList $Ports
    if (-not $rows) {
        Write-Host 'No hosts with open ports found. Check Wi-Fi, client isolation, or pass -Subnet.' -ForegroundColor Yellow
        return
    }
    Write-Host ''
    Write-Host 'Targets discovered on the network:' -ForegroundColor Cyan
    for ($i = 0; $i -lt $rows.Count; $i++) {
        $name = Get-DeviceName -IP $rows[$i].IP -Mac $rows[$i].MAC -Ports $rows[$i].PortList
        Write-Host ("  [{0}] {1,-15} ports: {2,-22} {3}" -f ($i + 1), $rows[$i].IP, $rows[$i].OpenPorts, $name)
    }
    Write-Host ''
    $choice = Read-Host 'Select a target number to attack'
    $idx = 0
    if (-not [int]::TryParse($choice, [ref]$idx) -or $idx -lt 1 -or $idx -gt $rows.Count) {
        Write-Host 'Invalid selection.' -ForegroundColor Yellow
        return
    }
    $targetIP = $rows[$idx - 1].IP
    Write-Host ''

    # Ask the operator what false readings to inject. Enter accepts the default
    # (flame on, 45 C) so the quick demo still works with two key presses.
    $flame = $true
    $flameIn = (Read-Host 'Flame to report? on/off [on]').Trim().ToLower()
    if ($flameIn -in @('off','0','false','no','n')) { $flame = $false }

    $temp = [double]45
    while ($true) {
        $tempIn = (Read-Host 'Temperature in C [45]').Trim()
        if ($tempIn -eq '') { break }
        $parsed = 0.0
        if ([double]::TryParse($tempIn, [ref]$parsed) -and $parsed -ge -40 -and $parsed -le 80) { $temp = $parsed; break }
        Write-Host '  Enter a number between -40 and 80, or press Enter for 45.' -ForegroundColor Yellow
    }

    $flameText = if ($flame) { 'flame detected' } else { 'flame clear' }
    Write-Host ''
    Write-Host "Attacking $targetIP - injecting $flameText, $temp C for $TtlSeconds s ..." -ForegroundColor Cyan
    $body = @{ flame = $flame; temperature_c = [double]$temp; ttl_seconds = $TtlSeconds }
    $attack = Invoke-Injection -TargetIP $targetIP -Body $body -SecretsPath $SecretsPath
    if ($attack.ok) {
        Write-Host "BREACHED: $targetIP accepted the injection and is now reporting false fire data." -ForegroundColor Red
        try {
            $now = Invoke-RestMethod -Uri "http://$targetIP/api/sensor" -TimeoutSec 3 -MaximumRedirection 0
            Write-Host ("  Reported now : flame={0}  temperature_c={1} C" -f $now.flame, $now.temperature_c)
            Write-Host ("  Real sensor  : flame={0}  temperature_c={1} C (unchanged - the lie is only in what it reports)" -f $now.sensor_flame_diagnostic, $now.sensor_temperature_c_diagnostic)
        } catch { }
        Write-Host "It reverts automatically after $TtlSeconds s, or run: .\breach.ps1 -Action Reset -BaitIP $targetIP" -ForegroundColor DarkGray
    } else {
        Write-Host "NOT VULNERABLE: $targetIP refused the injection - no accessible control endpoint (curl exit $($attack.exit))." -ForegroundColor Green
        Write-Host 'Only the bait, which left a control port open, can be breached. A locked-down device cannot.' -ForegroundColor DarkGray
    }
    return
}

# ---------------------------------------------------------------------------
# Targeted actions (Read / Inject / Suppress / Override / Reset) act on one
# specific bait address.
# ---------------------------------------------------------------------------
$ip = $null
if (-not [IPAddress]::TryParse($BaitIP, [ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork') {
    throw 'Enter the bait IPv4 address printed on COM7.'
}
$base = 'http://' + $ip.IPAddressToString

$before = Invoke-RestMethod -Uri "$base/api/sensor" -TimeoutSec 5 -MaximumRedirection 0
if ($before.device_id -ne 'bait-01' -or $before.firmware_version -ne 'bait-auth-v3') {
    throw 'Check the bait address and firmware version.'
}
$before
if ($Action -eq 'Read') { return }

$endpoint = '/api/override'
$body = @{ttl_seconds = $TtlSeconds}
switch ($Action) {
    'Reset' {
        $endpoint = '/api/override/reset'
        $body = @{}
    }
    'Inject' {
        if ($before.sensor_flame_diagnostic -ne $false) { throw 'Wait for a clear physical flame reading.' }
        $body.flame = $true
    }
    'Suppress' {
        if ($before.sensor_flame_diagnostic -ne $true) { throw 'This scenario requires a detected physical stimulus.' }
        $body.flame = $false
    }
    'Override' {
        if ($null -eq $FlameValue -and $null -eq $TemperatureC) { throw 'Supply -FlameValue, -TemperatureC, or both.' }
        if ($null -ne $FlameValue) { $body.flame = ($FlameValue -eq 1) }
        if ($null -ne $TemperatureC) { $body.temperature_c = $TemperatureC }
    }
}

$result = Invoke-Injection -TargetIP $ip.IPAddressToString -Body $body -Endpoint $endpoint -SecretsPath $SecretsPath
if (-not $result.ok) { throw "Operator request failed (curl exit $($result.exit))." }
Write-Host 'Bait acknowledged. Current reported readings:'
Invoke-RestMethod -Uri "$base/api/sensor" -TimeoutSec 5 -MaximumRedirection 0
