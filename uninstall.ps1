Stop-ScheduledTask -TaskName "AzanCast" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "AzanCast" -Confirm:$false
Write-Host "AzanCast task removed."
