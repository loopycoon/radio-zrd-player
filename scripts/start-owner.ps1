# Windows PowerShell. No credentials or interactive responses are read by this wrapper.
[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$release = 'check-5b0d5566ee3e'
$audioSha = '760d4dba26182a32d850797cc68a3ffddf628470080c6195bdd2cb26c150b6b9'
$helperSha = '8308917f302f650ddc89de2baf95de88dfbc2d9f34f82fe170e17d5052497107'
$ssh = (Get-Command ssh.exe -CommandType Application).Source
$base = Join-Path $PSScriptRoot '..'
$file = Join-Path $base '.tmp\rights\boundary\test.mp3'
$helper = Join-Path $base 'infra\stage-test-audio.py'
$entry = "/usr/bin/python3 -I -B /opt/radio-zrd/$release/app/infra/telegram-setup.py --initial"
if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $audioSha) { throw 'Check the CC0 MP3' }
$code = [Text.Encoding]::UTF8.GetBytes([IO.File]::ReadAllText($helper).Replace("$([char]13)$([char]10)", "$([char]10)"))
$hasher = [Security.Cryptography.SHA256]::Create()
try { $digest = [BitConverter]::ToString($hasher.ComputeHash($code)).Replace('-', '') } finally { $hasher.Dispose() }
if ($digest -ne $helperSha) { throw 'Staging helper checksum mismatch' }
# The provisioned VPS address, with the original alias and pinned ed25519 key.
$opts = @('-o','HostName=192.0.2.10','-o','HostKeyAlias=radio-zrd.example.invalid','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=yes','-o','BatchMode=yes','-o','ClearAllForwardings=yes','-o','ForwardAgent=no')
# sudo list mode checks exactly the same arguments as the subsequent interactive call.
# Never ask for a deployment user's password, and never read the sudoers directory.
$check = "test x`$(id -un) = xzrd-deploy || exit 41; test -d /opt/radio-zrd/$release || exit 42; sudo -n -l -- $entry >/dev/null 2>&1 || exit 43"
& $ssh @opts -T radio-zrd $check
switch ($LASTEXITCODE) {
    0 { break }
    41 { throw 'wizard_access=wrong_ssh_user' }
    42 { throw "wizard_access=root_copy_missing release=$release" }
    43 { throw "wizard_access=not_authorized release=$release. Wait for wizard_grant=active or check for completed setup." }
    default { throw "wizard_access=ssh_failed exit=$LASTEXITCODE" }
}
if ($CheckOnly) { 'wizard_access=ok'; return }

# The test track goes only to private tmpfs, never into command arguments or a repository.

$start = New-Object System.Diagnostics.ProcessStartInfo
$start.FileName = $ssh
$start.UseShellExecute = $false
$start.RedirectStandardInput = $true
$stage = "set -eu; cd /home/zrd-deploy/radio-zrd/releases/$release/app/infra; echo '$helperSha  stage-test-audio.py' | /usr/bin/sha256sum --status -c -; exec /usr/bin/python3 -I -B stage-test-audio.py"
$start.Arguments = ($opts -join ' ') + ' -T radio-zrd "' + $stage + '"'
$child = [Diagnostics.Process]::Start($start)
try {
    $stream = [IO.File]::OpenRead($file)
    try { $stream.CopyTo($child.StandardInput.BaseStream) } finally { $stream.Dispose(); $child.StandardInput.Close() }
    $child.WaitForExit()
    if ($child.ExitCode -notin 0,4) { throw 'Temporary MP3 unavailable' }
} finally { $child.Dispose() }

# Only OpenSSH interacts with the operator. The SSH terminal stays attached for getpass.
& $ssh @opts -tt radio-zrd "sudo -n -- $entry"
if ($LASTEXITCODE) { throw 'Setup incomplete. Report the stage only. Never share credentials.' }
