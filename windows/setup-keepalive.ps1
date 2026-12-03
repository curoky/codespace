<#
.SYNOPSIS
    Fallback keep-alive for the codespace WSL distribution via a Scheduled Task.

.DESCRIPTION
    Use this when the settings in wslconfig.sample do not keep the distribution running.
    Run as the Windows user who installed or imported the distribution, because WSL
    registrations are per user.

    The task starts a tracked WSL session now and at that user's future logons.
    It keeps WSL running when terminals close, not when the user signs out.
    The task has no execution time limit.

.PARAMETER Distro
    WSL distribution name. Defaults to "codespace".

.EXAMPLE
    .\setup-keepalive.ps1
    .\setup-keepalive.ps1 -Distro codespace
#>

param(
    [ValidatePattern('^[a-zA-Z0-9._-]+$')]
    [string]$Distro = 'codespace'
)

$ErrorActionPreference = 'Stop'

$taskName = "WSLKeepAlive-$Distro"
$wsl      = "$env:SystemRoot\System32\wsl.exe"
$user     = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

$action    = New-ScheduledTaskAction -Execute $wsl `
    -Argument ('--distribution "{0}" --exec sleep infinity' -f $Distro)
$trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user `
    -LogonType Interactive -RunLevel Limited
# ExecutionTimeLimit 0 => no limit; without this the task is stopped after 3 days.
$settings  = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force | Out-Null

Write-Host "Registered scheduled task '$taskName'."
Write-Host "Starting it now so '$Distro' stays running..."
Start-ScheduledTask -TaskName $taskName

Write-Host "Done. Verify with:  wsl -l -v   (should show '$Distro' Running)"
Write-Host "Remove with:        Unregister-ScheduledTask -TaskName '$taskName' -Confirm:`$false"
