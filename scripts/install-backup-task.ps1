# Create (or update) the Windows scheduled task that runs scripts\backup.ps1
# every day at 21:00. If the laptop is off or asleep then, it runs at the next
# start. Runs as you, only when you are logged in, so no password is stored.
#
# Run once:  powershell -ExecutionPolicy Bypass -File scripts\install-backup-task.ps1
# Remove:    Unregister-ScheduledTask -TaskName "iteka backup" -Confirm:$false

$script = Join-Path $PSScriptRoot "backup.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" `
    -WorkingDirectory (Split-Path $PSScriptRoot -Parent)
$trigger = New-ScheduledTaskTrigger -Daily -At 21:00
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName "iteka backup" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Copy iteka-prices data from the VM's S3 to this laptop" `
    -Force | Select-Object TaskName, State
