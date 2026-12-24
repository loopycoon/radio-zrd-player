# Run on Windows only with the SHA256 printed in the provider's console.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^SHA256:[a-zA-Z0-9+/]{43}$')]
    [string] $TrustedFingerprint,
    [switch] $Enroll
)
$ErrorActionPreference = 'Stop'
$hostnameZrd = 'radio-zrd.example.invalid'
$expectedIp = '192.0.2.10'
$addresses = @([System.Net.Dns]::GetHostAddresses($hostnameZrd) | ForEach-Object { $_.IPAddressToString })
if ($addresses.Count -ne 1 -or $addresses[0] -ne $expectedIp) { throw 'Unexpected DNS. Stop.' }
$scanner = Join-Path $env:ProgramFiles 'Git\usr\bin\ssh-keyscan.exe'
if (!(Test-Path -LiteralPath $scanner)) { $scanner = (Get-Command ssh-keyscan.exe).Source }
$lines = @(& $scanner -T 10 -t ed25519 $expectedIp 2>$null |
    Where-Object { $_ -match '^213\.109\.105\.204 ssh-ed25519 [0-9A-Za-z+/=]+$' })
if ($lines.Count -ne 1) { throw 'No unique ED25519 key. Stop.' }
$key = $lines[0].Split(' ')[2]
$hash = [System.Security.Cryptography.SHA256]::Create()
try { $digest = $hash.ComputeHash([Convert]::FromBase64String($key)) } finally { $hash.Dispose() }
$found = 'SHA256:' + [Convert]::ToBase64String($digest).TrimEnd('=')
if ($TrustedFingerprint -cne $found) { throw 'Host fingerprint mismatch. Stop.' }
if ($Enroll) {
    $known = Join-Path $HOME '.ssh\known_hosts_radio_zrd'
    $entry = "$hostnameZrd,$expectedIp ssh-ed25519 $key"
    if (Test-Path -LiteralPath $known) {
        if ((Get-Content -Raw -LiteralPath $known).Trim() -cne $entry) { throw 'Existing pin differs. Stop.' }
    } else {
        $file = [IO.File]::Open($known, [IO.FileMode]::CreateNew)
        try {
            $bytes = [Text.Encoding]::ASCII.GetBytes($entry + [Environment]::NewLine)
            $file.Write($bytes, 0, $bytes.Length)
        } finally { $file.Dispose() }
    }
    'Host key pinned. Now verify access with ssh radio-zrd.'
} else { 'Match only. No local or remote changes.' }
