# Laptop backup: copy everything in S3 (raw pages, silver tables, photos) into
# data\ on this laptop.
#
# Why: SeaweedFS keeps its copy on the VM's own disk, so a dead disk would take
# every copy with it. The laptop is the second, separate copy. Raw pages are the
# part that cannot be scraped again; silver can be rebuilt from them.
#
# Runs daily from Windows Task Scheduler (task "iteka backup", see
# scripts\install-backup-task.ps1). Needs Tailscale up, like any S3 access.
# Files already here with the same size are skipped, so only new days download.
# Log: data\state\backup.log
#
# By hand:  powershell -ExecutionPolicy Bypass -File scripts\backup.ps1

$ErrorActionPreference = "Continue"
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force data\state | Out-Null
$log = "data\state\backup.log"
$uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"

function Write-Log($text) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $text" | Out-File -Append -Encoding utf8 $log
}

Write-Log "backup: start"
$failed = 0
foreach ($layer in "silver", "raw", "images") {
    # cmd does the redirect: PowerShell 5.1 would write UTF-16 and wrap every
    # stderr line (Python's logging) in an error record.
    cmd /c "`"$uv`" run python -m iteka.storage download --layer $layer >> $log 2>&1"
    if ($LASTEXITCODE -ne 0) {
        $failed = 1
        Write-Log "backup: $layer FAILED (exit code $LASTEXITCODE): is Tailscale up?"
    }
}
Write-Log "backup: end, failed=$failed"
exit $failed
