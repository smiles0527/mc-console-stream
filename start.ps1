# start.ps1 — launch the live console feed (relay + public tunnel) and print the link.
$dir = $PSScriptRoot
$py = Join-Path $dir '.venv\Scripts\python.exe'
$relayLog = Join-Path $env:TEMP 'mc-console-relay.log'
$cfLog = Join-Path $env:TEMP 'mc-console-cloudflared.log'

Write-Host 'Stopping any old copy...' -ForegroundColor DarkGray
$old = (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue).OwningProcess
if ($old) { Stop-Process -Id $old -Force -ErrorAction SilentlyContinue }
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 600

# 1) the relay: reads PebbleHost log over SFTP, serves it on localhost:8080
Write-Host 'Starting relay (PebbleHost log -> localhost:8080)...' -ForegroundColor Cyan
if (Test-Path $relayLog) { Remove-Item $relayLog -Force }
Start-Process -FilePath $py -ArgumentList 'relay.py' -WorkingDirectory $dir -WindowStyle Hidden -RedirectStandardError $relayLog

$up = $false
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue) { $up = $true; break }
}
if (-not $up) {
    Write-Host "Relay did not start. See log: $relayLog" -ForegroundColor Red
    return
}
Write-Host '  relay is up.' -ForegroundColor Green

# 2) the tunnel: exposes localhost:8080 on a public https URL
Write-Host 'Starting public tunnel...' -ForegroundColor Cyan
if (Test-Path $cfLog) { Remove-Item $cfLog -Force }
Start-Process -FilePath 'cloudflared' -ArgumentList 'tunnel', '--url', 'http://localhost:8080' -WindowStyle Hidden -RedirectStandardError $cfLog

$url = $null
for ($i = 0; $i -lt 25; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path $cfLog) {
        $m = Select-String -Path $cfLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
        if ($m) { $url = $m.Matches[0].Value; break }
    }
}

Write-Host ''
if ($url) {
    Write-Host '====================================================' -ForegroundColor Green
    Write-Host '  LIVE - public link (share this):' -ForegroundColor Green
    Write-Host "  $url" -ForegroundColor Yellow
    Write-Host '====================================================' -ForegroundColor Green
    Write-Host ''
    Write-Host '  Local view: http://localhost:8080'
    Write-Host '  Stop it:    run stop.bat (or stop.ps1)'
    Start-Process $url
} else {
    Write-Host "Tunnel started but no URL captured yet. See log: $cfLog" -ForegroundColor Red
}
