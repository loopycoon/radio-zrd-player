# Use the previously pinned host key. Only fixed commands pass through sudo.
[CmdletBinding()]
param(
    [Parameter(Position=0)]
    [ValidateSet('status','logs','deploy','restart','migrate','rollback','activate','telegram',
                 'restart-redis','restart-icecast','restart-scheduler','restart-liquidsoap')]
    [string]$Action='status',
    [switch]$InterruptRadio,
    [switch]$ConfirmMenu,
    [ValidatePattern('^[a-f0-9]{64}$')]
    [string]$ExpectedSha256
)
$ErrorActionPreference = 'Stop'
$Action = $Action.ToLowerInvariant()
if ($ConfirmMenu -and $Action -ne 'deploy') { throw 'Menu confirmation requires deploy.' }
if ($ExpectedSha256 -and $Action -notin 'deploy','migrate') { throw 'This action does not accept a package.' }
if ($Action.StartsWith('restart-') -and !$InterruptRadio) {
    throw "A station component restart can interrupt listeners. Use -InterruptRadio only for planned maintenance."
}
$ssh = (Get-Command ssh.exe -CommandType Application).Source
$opts = @('-o','HostName=192.0.2.10','-o','HostKeyAlias=radio-zrd.example.invalid',
          '-o','StrictHostKeyChecking=yes','-o','BatchMode=yes','-o','ConnectTimeout=10',
          '-o','ClearAllForwardings=yes','-o','ForwardAgent=no','-o','ServerAliveInterval=20')
$entry = "/usr/bin/python3 -I -B /opt/radio-zrd/ops/manage.py $Action"
$invoke = "test x`$(id -un) = xzrd-deploy && exec sudo -n -- $entry"
if ($Action -in 'deploy','migrate') {
    $scp = (Get-Command scp.exe -CommandType Application).Source
    $python = (Get-Command python.exe -CommandType Application).Source
    & $python -I -B -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 or newer is required on PATH.' }
    Push-Location (Join-Path $PSScriptRoot '..')
    try {
        & $ssh @opts -T radio-zrd "test x`$(id -un) = xzrd-deploy && sudo -n -l -- $entry >/dev/null"
        if ($LASTEXITCODE) { throw 'Missing maintenance grant.' }
        $statusCmd = "sudo -n -- /usr/bin/python3 -I -B /opt/radio-zrd/ops/manage.py status"
        $rollbackCmd = "sudo -n -- /usr/bin/python3 -I -B /opt/radio-zrd/ops/manage.py rollback"
        if ($ConfirmMenu) {
            $current = @(& $ssh @opts -T radio-zrd $statusCmd)
            if ($LASTEXITCODE -or $current -cnotcontains 'active=api release=original') {
                throw 'Menu rollout requires the original route for recovery.'
            }
            & $ssh @opts -T radio-zrd "sudo -n -l -- /usr/bin/python3 -I -B /opt/radio-zrd/ops/manage.py rollback >/dev/null"
            if ($LASTEXITCODE) { throw 'Missing rollback grant.' }
        }
        & npm.cmd --prefix apps/web run build
        if ($LASTEXITCODE) { throw 'Frontend build failed.' }
        $bundleArgs = @($Action)
        if ($ConfirmMenu) { $bundleArgs += '--confirm-menu' }
        if ($Action -eq 'deploy' -and !$ConfirmMenu) { $bundleArgs += '--with-cities' }
        $digest = & $python -I -B scripts/app-bundle.py @bundleArgs
        if ($LASTEXITCODE -or $digest -isnot [string] -or $digest -cnotmatch '^[a-f0-9]{64}$') {
            throw 'Bundle refused.'
        }
        $file = ".tmp/incoming.zip.$digest"
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $digest) { throw 'Checksum mismatch.' }
        if ($ExpectedSha256 -and $digest -ne $ExpectedSha256) { throw 'Build changed since verification. Transfer cancelled.' }
        Write-Output "package_sha256=$digest"
        & $scp @opts $file "radio-zrd:/home/zrd-deploy/radio-zrd/incoming.zip.$digest"
        if ($LASTEXITCODE) { throw 'Transfer failed.' }
        if ($ConfirmMenu -and ([datetime]::UtcNow - (Get-Item -LiteralPath $file).LastWriteTimeUtc).TotalSeconds -gt 60) {
            throw 'Menu request expired before deployment.'
        }
        $digest | & $ssh @opts -T radio-zrd $invoke
        $deployResult = $LASTEXITCODE
        if ($ConfirmMenu) {
            try {
                # The original route implies api-a is the candidate in the pinned manager.
                # Read its sanitized Telegram report even when readiness prevented a switch.
                $probe = "curl -q --noproxy '*' -sS --max-time 8 http://127.0.0.1:18781/api/v1/health"
                $raw = & $ssh @opts -T radio-zrd $probe
                if ($LASTEXITCODE) { throw 'Candidate health endpoint unavailable.' }
                $report = ($raw | ConvertFrom-Json).rollout
                if ($report) { Write-Output ($report | ConvertTo-Json -Depth 6 -Compress) }
                if ($deployResult -or !$report.ready -or !$report.group_beta -or
                    $report.stage -cne 'verified' -or $report.reads[-1].result -cne 'verified' -or
                    $report.reads[-1].http -ne 200 -or $report.group -cne 'verified' -or
                    $report.invite -cnotin @('verified','verified_alias','different_primary','not_returned')) {
                    throw 'Telegram or admission verification failed.'
                }
                $current = @(& $ssh @opts -T radio-zrd $statusCmd)
                if ($LASTEXITCODE -or $current -cnotcontains "active=api-a release=$digest") {
                    throw 'Expected release is not active.'
                }
                $public = "curl -q --noproxy '*' -sS --max-time 8 --resolve radio-zrd.example.invalid:443:127.0.0.1 -w '%{http_code} ' -o /dev/null https://radio-zrd.example.invalid/closed/ -o /dev/null https://radio-zrd.example.invalid/radio/first"
                $checks = & $ssh @opts -T radio-zrd $public
                if ($LASTEXITCODE -or "$checks".Trim() -cne '200 401') {
                    throw 'HTTPS application or anonymous stream verification failed.'
                }
                $current
                Write-Output "menu=verified invite=$($report.invite) beta=active app_http=200 anonymous_stream_http=401"
            } catch {
                $cause = $_
                $current = @(& $ssh @opts -T radio-zrd $statusCmd)
                if ($current -ccontains "active=api-a release=$digest") {
                    & $ssh @opts -T radio-zrd $rollbackCmd
                    $current = @(& $ssh @opts -T radio-zrd $statusCmd)
                }
                if ($current -cnotcontains 'active=api release=original') {
                    throw 'Verification failed and the original route could not be confirmed.'
                }
                Write-Output 'route=original'
                throw $cause
            }
        } elseif ($deployResult) { throw "Operation failed. Check status before retrying." }
    } finally {
        Pop-Location
    }
} else {
    & $ssh @opts -T radio-zrd $invoke
    if ($LASTEXITCODE) { throw "Check the deployment grant and the reported stage." }
}
