# 由 WorkRecordWincc 以 LocalSystem 身份调用。仅接受单个 IPv4 地址列表，不接受网段、通配符或主机名。
param([Parameter(Mandatory)][ValidateRange(1,65535)][int]$Port, [Parameter(Mandatory)][string]$Sources)
$ErrorActionPreference = 'Stop'
$name = 'WorkRecordWincc-UDP'
Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if ($Sources -eq 'none') { return }
$addresses = @($Sources.Split(','))
foreach ($address in $addresses) {
    $ip = [System.Net.IPAddress]::Parse($address)
    if ($ip.AddressFamily -ne 'InterNetwork' -or $ip.ToString() -ne $address -or $address -eq '0.0.0.0') {
        throw 'WinCC 来源 IPv4 地址格式不对'
    }
}
New-NetFirewallRule -Name $name -DisplayName 'WorkRecord WinCC UDP' -Direction Inbound -Protocol UDP -LocalPort $Port -RemoteAddress $addresses -Action Allow -Profile Any | Out-Null
