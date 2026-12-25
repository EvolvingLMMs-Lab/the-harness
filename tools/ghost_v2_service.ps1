<#
A Ghost Bot service from this checkout, apart from the installed one: its own port, data folder and install
folder (all under -Root). It never opens ~/.harness*, ~/.cache/harness* or the service that runs on them.

  tools\ghost_v2_service.ps1 start                              start it in the background, print its page
  tools\ghost_v2_service.ps1 new -Id ada -Name Ada -Soul "..."  a new identity on the v2 core
       [-DailyCalls N] [-DailyBudget DOLLARS]                   its daily limits (0 calls: it does nothing; 0 dollars: none)
  tools\ghost_v2_service.ps1 url                                the page with its key, for a browser
  tools\ghost_v2_service.ps1 stop                               stop it

-Entry FILE runs a Python file in place of the server module (one that plugs in another driver first).
#>
param(
    [Parameter(Position = 0, Mandatory = $true)][ValidateSet("start", "new", "url", "stop")][string]$Command,
    [string]$Root = (Join-Path $HOME ".ghost-bot-v2"),
    [int]$Port = 8795,
    [string]$Python = "",
    [string]$Entry = "",
    [string]$Id = "", [string]$Name = "", [string]$Soul = "",
    [int]$DailyCalls = 0, [double]$DailyBudget = 0
)
$ErrorActionPreference = "Stop"
$checkout = Split-Path -Parent $PSScriptRoot
$Root = [IO.Path]::GetFullPath($Root)
$data, $install = (Join-Path $Root "data"), (Join-Path $Root "home")
foreach ($kept in (Join-Path $HOME ".harness"), (Join-Path $HOME ".cache\harness")) {
    if ($Root.StartsWith($kept, [StringComparison]::OrdinalIgnoreCase)) { throw "$Root belongs to an installed service; choose another -Root" }
}
$address = Join-Path $data "host\host.json"

function Get-Service2 {
    if (-not (Test-Path $address)) { throw "no service runs in $Root (start it first)" }
    Get-Content $address -Raw -Encoding UTF8 | ConvertFrom-Json
}
function Send-Request($path, $body) {
    $at = Get-Service2
    $bytes = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 6))
    Invoke-RestMethod -Method Post -Uri "$($at.url)$path" -Headers @{ "X-Session-API-Key" = $at.token } -ContentType "application/json" -Body $bytes
}
function Show-Page { $at = Get-Service2; "$($at.url)/?token=$($at.token)" }

switch ($Command) {
    "start" {
        if (-not $Python) {
            $Python = @((Join-Path $checkout ".venv\Scripts\python.exe"), (Join-Path (Split-Path $checkout) "the-harness\.venv\Scripts\python.exe")) |
                Where-Object { Test-Path $_ } | Select-Object -First 1
            if (-not $Python) { throw "no .venv beside this checkout; name an interpreter with -Python" }
        }
        New-Item -ItemType Directory -Force $data, $install | Out-Null
        # What this shell or the installed service set for itself is not passed on.
        Get-ChildItem env: | Where-Object { $_.Name -like "HARNESS_*" } | ForEach-Object { Remove-Item "env:$($_.Name)" }
        $env:HARNESS_DATA, $env:HARNESS_HOME, $env:HARNESS_HOST_PORT = $data, $install, "$Port"
        $env:PYTHONPATH, $env:PYTHONUTF8 = "$checkout\src;$checkout\packages\agent", "1"
        $began = ([DateTime]::UtcNow - [DateTime]"1970-01-01").TotalSeconds
        $run = if ($Entry) { "`"$Entry`"" } else { "-m harness.host.server" }
        $process = Start-Process $Python -ArgumentList $run -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $Root "service.log") -RedirectStandardError (Join-Path $Root "service.err.log")
        # Until it has written its address or ended (the process started may be a launcher of the one that serves).
        $until = (Get-Date).AddSeconds(90)
        while (-not ((Test-Path $address) -and (Get-Service2).started -ge $began)) {
            if ($process.HasExited -or (Get-Date) -gt $until) { throw "it did not start; see $Root\service.err.log" }
            Start-Sleep -Milliseconds 200
        }
        Show-Page
    }
    "new" {
        if (-not $Id) { throw "name the identity with -Id" }
        $settings = @{ "agent.core" = "v2"; "agent.daily_calls" = $DailyCalls; "agent.daily_budget" = $DailyBudget }
        $body = @{ action = "new"; id = $Id; settings = $settings }
        if ($Name) { $body.name = $Name }
        if ($Soul) { $body.soul = $Soul }
        Send-Request "/api/agent/identity" $body | Out-Null
        Send-Request "/api/agent/life" @{ identity = $Id } | ConvertTo-Json -Depth 4
    }
    "url" { Show-Page }
    "stop" { Send-Request "/api/host/stop" @{ force = $true } | Out-Null; "stopping" }
}
