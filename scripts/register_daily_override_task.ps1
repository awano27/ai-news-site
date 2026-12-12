[CmdletBinding()]
param(
    [string]$CheckoutPath = "C:\develop\ai-news-site-automation",
    [string]$RepositoryUrl = "https://github.com/awano27/ai-news-site.git",
    [string]$TaskName = "visionhub-daily-news-override",
    [ValidatePattern('^([01][0-9]|2[0-3]):[0-5][0-9]$')]
    [string]$At = "08:00",
    [switch]$PlanOnly,
    [switch]$WakeToRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Normalize-GitUrl {
    param([Parameter(Mandatory = $true)][string]$Url)
    $normalized = $Url.Trim().TrimEnd("/")
    if ($normalized.EndsWith(".git", [System.StringComparison]::OrdinalIgnoreCase)) {
        $normalized = $normalized.Substring(0, $normalized.Length - 4)
    }
    return $normalized.ToLowerInvariant()
}

$checkout = [System.IO.Path]::GetFullPath($CheckoutPath)
$launcher = Join-Path $checkout "scripts\run_daily_override.bat"
$runtimeMarkerName = "visionhub-daily-news-override-runtime.json"
$actionArguments = "/d /s /c `"`"$launcher`" $At`""
$plan = [ordered]@{
    checkoutPath = $checkout
    repositoryUrl = $RepositoryUrl
    taskName = $TaskName
    action = [ordered]@{
        execute = "cmd.exe"
        arguments = $actionArguments
        workingDirectory = $checkout
    }
    trigger = [ordered]@{ dailyAt = $At; atUserLogOn = $true; logOnDelay = "PT2M" }
    principal = [ordered]@{ logonType = "InteractiveToken" }
    settings = [ordered]@{
        startWhenAvailable = $true
        wakeToRun = [bool]$WakeToRun
        multipleInstances = "IgnoreNew"
        executionTimeLimit = "PT1H30M"
        restartCount = 3
        restartInterval = "PT15M"
        disallowStartIfOnBatteries = $false
        stopIfGoingOnBatteries = $false
    }
}

if ($PlanOnly) {
    $plan | ConvertTo-Json -Compress -Depth 5
    exit 0
}

if (-not (Test-Path -LiteralPath $checkout)) {
    $parent = Split-Path -Parent $checkout
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    & git clone $RepositoryUrl $checkout
    if ($LASTEXITCODE -ne 0) {
        throw "git clone failed for $RepositoryUrl"
    }
}
else {
    if (-not (Test-Path -LiteralPath (Join-Path $checkout ".git") -PathType Container)) {
        throw "Existing checkout is not an independent Git clone: $checkout"
    }
    $origin = (& git -C $checkout config --get remote.origin.url).Trim()
    if ($LASTEXITCODE -ne 0 -or (Normalize-GitUrl $origin) -ne (Normalize-GitUrl $RepositoryUrl)) {
        throw "Existing checkout origin does not match RepositoryUrl; it was not changed."
    }
}

$gitDirectory = Join-Path $checkout ".git"
if (-not (Test-Path -LiteralPath $gitDirectory -PathType Container)) {
    throw "Checkout is not an independent Git clone: $checkout"
}
@{ checkoutPath = $checkout } | ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $gitDirectory $runtimeMarkerName) -Encoding utf8

$action = New-ScheduledTaskAction -Execute $env:ComSpec -Argument $actionArguments -WorkingDirectory $checkout
$user = "$env:USERDOMAIN\$env:USERNAME"
$daily = New-ScheduledTaskTrigger -Daily -At $At
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$logon.Delay = $plan.trigger.logOnDelay
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
$settingsArguments = @{
    StartWhenAvailable = $true
    MultipleInstances = 'IgnoreNew'
    ExecutionTimeLimit = [System.Xml.XmlConvert]::ToTimeSpan($plan.settings.executionTimeLimit)
    RestartCount = $plan.settings.restartCount
    RestartInterval = [System.Xml.XmlConvert]::ToTimeSpan($plan.settings.restartInterval)
    AllowStartIfOnBatteries = $true
    DontStopIfGoingOnBatteries = $true
}
if ($WakeToRun) { $settingsArguments.WakeToRun = $true }
$settings = New-ScheduledTaskSettingsSet @settingsArguments
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($daily, $logon) -Principal $principal -Settings $settings -Force | Out-Null
