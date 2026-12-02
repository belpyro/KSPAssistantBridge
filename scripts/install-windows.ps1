[CmdletBinding()]
param(
    [string]$KspRoot,
    [string]$ListenAddress = 'lan',
    [string]$ConnectionHost,
    [int]$Port = 18712,
    [string]$ConnectionExportPath
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -ListenAddress "' + $ListenAddress + '" -Port ' + $Port
    if ($ConnectionHost) { $arguments += ' -ConnectionHost "' + $ConnectionHost + '"' }
    if ($KspRoot) { $arguments += ' -KspRoot "' + $KspRoot + '"' }
    if ($ConnectionExportPath) { $arguments += ' -ConnectionExportPath "' + $ConnectionExportPath + '"' }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $arguments -Wait
    exit
}
if (-not $KspRoot) {
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = 'Select the KSP folder containing KSP_x64.exe'
    if ($dialog.ShowDialog() -ne 'OK') { exit }
    $KspRoot = $dialog.SelectedPath
}
$KspRoot = (Resolve-Path -LiteralPath $KspRoot).Path
if (-not (Test-Path -LiteralPath (Join-Path $KspRoot 'KSP_x64.exe'))) { throw 'KSP_x64.exe not found in the selected folder.' }
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Port must be 1024..65535.' }
$lan = $ListenAddress -eq 'lan'
if ($lan) {
    if (-not $ConnectionHost) { $ConnectionHost = $env:COMPUTERNAME.ToLowerInvariant() + '.local' }
    $prefix = 'http://*:' + $Port + '/api/v1/'
    $firewallLocalAddress = 'Any'
} else {
    $ip = [Net.IPAddress]::Parse($ListenAddress)
    if (-not (Get-NetIPAddress -IPAddress $ListenAddress -ErrorAction SilentlyContinue)) { throw ('This PC does not have IP ' + $ListenAddress) }
    $listenHost = $ip.ToString()
    if ($ip.AddressFamily -eq [Net.Sockets.AddressFamily]::InterNetworkV6) { $listenHost = '[' + $listenHost + ']' }
    if (-not $ConnectionHost) { $ConnectionHost = $ip.ToString() }
    $prefix = 'http://' + $listenHost + ':' + $Port + '/'
    $firewallLocalAddress = $ListenAddress
}
if ([Uri]::CheckHostName($ConnectionHost) -eq [UriHostNameType]::Unknown) { throw 'ConnectionHost must be a DNS name or IP address.' }
$urlHost = $ConnectionHost
if ($urlHost.Contains(':') -and -not $urlHost.StartsWith('[')) { $urlHost = '[' + $urlHost + ']' }
$connectionUrl = 'http://' + $urlHost + ':' + $Port
if (Get-Process -Name KSP_x64 -ErrorAction SilentlyContinue) { throw 'Close KSP before updating the DLLs.' }
$packageRoot = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $packageRoot 'GameData\KSPAssistantBridge\Plugins\KSPAssistantBridge.dll'))) {
    $packageRoot = $PSScriptRoot
}
$source = Join-Path $packageRoot 'GameData\KSPAssistantBridge'
$destination = Join-Path $KspRoot 'GameData\KSPAssistantBridge'
$dlls = @('KSPAssistantBridge.dll', 'KSPAssistantBridge.Core.dll')
foreach ($dll in $dlls) {
    if (-not (Test-Path -LiteralPath (Join-Path $source ('Plugins\' + $dll)))) { throw "Missing package DLL: $dll" }
}

# Register the stable API prefix under the account that launches KSP.
& netsh.exe http add urlacl ('url=' + $prefix) ('user=' + $identity.Name) | Out-Host
if ($LASTEXITCODE -ne 0) {
    $reservation = (& netsh.exe http show urlacl ('url=' + $prefix) | Out-String)
    if (-not $reservation.Contains($identity.User.Value)) {
        throw ('Cannot reserve ' + $prefix + ' for ' + $identity.Name)
    }
}
$rule = 'KSPAssistantBridge-' + $Port
$firewall = @{
    Direction = 'Inbound'
    Action = 'Allow'
    Enabled = 'True'
    Protocol = 'TCP'
    LocalAddress = $firewallLocalAddress
    LocalPort = $Port
    RemoteAddress = 'LocalSubnet'
    Program = (Join-Path $KspRoot 'KSP_x64.exe')
    Profile = 'Any'
}
if (Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue) {
    Set-NetFirewallRule -Name $rule @firewall | Out-Null
} else {
    New-NetFirewallRule -Name $rule -DisplayName ('KSP Assistant Bridge ' + $Port) @firewall | Out-Null
}

New-Item -ItemType Directory -Path (Join-Path $destination 'Plugins') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $destination 'PluginData') -Force | Out-Null
$configPath = Join-Path $destination 'PluginData\settings.cfg'
$config = @"
KSPAssistantBridge
{
    telemetryHz = 5
    mainThreadBudgetMs = 2
    slowIntervalS = 5
}
"@
if (Test-Path -LiteralPath $configPath) { $config = Get-Content -LiteralPath $configPath -Raw }
$token = $null
if ($config -match '(?m)^[ \t]*token[ \t]*=[ \t]*([^\s]{32,128})[ \t]*\r?$') { $token = $Matches[1] }
if (-not $token) {
    $bytes = New-Object byte[] 32
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $random.GetBytes($bytes) } finally { $random.Dispose() }
    $token = ([BitConverter]::ToString($bytes)).Replace('-', '').ToLowerInvariant()
}
function Set-BridgeConfigValue([string]$Text, [string]$Key, [string]$Value) {
    $field = '(?m)^[ \t]*' + [regex]::Escape($Key) + '[ \t]*=[^\r\n]*'
    $line = "    $Key = $Value"
    $replacement = [System.Text.RegularExpressions.MatchEvaluator]{ param($match) $line }
    if ($Text -match $field) { return [regex]::Replace($Text, $field, $replacement) }
    $close = $Text.LastIndexOf('}')
    if ($close -lt 0) { throw 'Invalid Bridge settings file.' }
    return $Text.Insert($close, $line + [Environment]::NewLine)
}
$config = Set-BridgeConfigValue $config 'listenAddress' $ListenAddress
$config = Set-BridgeConfigValue $config 'connectionHost' $ConnectionHost
$config = Set-BridgeConfigValue $config 'port' $Port
$config = Set-BridgeConfigValue $config 'allowRemote' 'True'
$config = Set-BridgeConfigValue $config 'token' $token
foreach ($dll in $dlls) {
    Copy-Item -LiteralPath (Join-Path $source ('Plugins\' + $dll)) -Destination (Join-Path $destination 'Plugins') -Force
}
$config | Set-Content -LiteralPath $configPath -Encoding UTF8
if (-not $ConnectionExportPath) { $ConnectionExportPath = Join-Path $KspRoot 'Ships\Script\ksp-bridge-connection.json' }
New-Item -ItemType Directory -Path (Split-Path -Parent $ConnectionExportPath) -Force | Out-Null
@{ url = $connectionUrl; token = $token } | ConvertTo-Json | Set-Content -LiteralPath $ConnectionExportPath -Encoding UTF8
Write-Host ('Installed to ' + $destination)
Write-Host ('Connect to ' + $connectionUrl)
Write-Host ('Connection JSON written to ' + $ConnectionExportPath + ' (contains the private token).')
Write-Host 'Start KSP, load your career, and open KSP Bridge in the bottom-right corner.'
Write-Host 'The Mac MCP server can read this JSON through the existing shared Script folder.'
Read-Host 'Press Enter to close'
