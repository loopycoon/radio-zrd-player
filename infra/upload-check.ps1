# Transfer an immutable, verified P0/P1 package into a private, versioned directory.
param([Parameter(Mandatory)][string]$Python)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Join-Path $PSScriptRoot '..')
$sshOptions = @('-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','HostName=192.0.2.10','-o','HostKeyAlias=radio-zrd.example.invalid')
$hash = & $Python infra/package-release.py
if ($LASTEXITCODE -ne 0 -or $hash -notmatch '^[a-f0-9]{64}$') { throw 'Packaging failed' }
$name="check-" + $hash.Substring(0,12)
$dest="radio-zrd/releases/$name"
& ssh @sshOptions radio-zrd "umask 077; test ! -e $dest && mkdir $dest"
if ($LASTEXITCODE -ne 0) {throw 'Remote location unavailable or release already uploaded'}
& scp -q @sshOptions .tmp/p1.zip "radio-zrd:$dest/source.zip"
if ($LASTEXITCODE -ne 0) {throw 'Upload failed'}
& ssh @sshOptions radio-zrd "set -eu; umask 077; cd $dest; echo '$hash  source.zip' | sha256sum -c -; python3 -m zipfile -e source.zip app; echo $name"
if ($LASTEXITCODE -ne 0) {throw 'Verification failed'}
