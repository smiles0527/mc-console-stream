# stop.ps1 — stop the live console feed (relay + tunnel).
$old = (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue).OwningProcess
if ($old) { Stop-Process -Id $old -Force -ErrorAction SilentlyContinue; Write-Host 'relay stopped.' -ForegroundColor Green }
else { Write-Host 'relay was not running.' -ForegroundColor DarkGray }

$cf = Get-Process cloudflared -ErrorAction SilentlyContinue
if ($cf) { $cf | Stop-Process -Force; Write-Host 'tunnel stopped.' -ForegroundColor Green }
else { Write-Host 'tunnel was not running.' -ForegroundColor DarkGray }
