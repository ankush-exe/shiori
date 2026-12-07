$ErrorActionPreference = 'Stop'
$dataDirectory = Join-Path $env:APPDATA 'SHIORI'
New-Item -ItemType Directory -Path $dataDirectory -Force | Out-Null
$sentinel = Join-Path $dataDirectory 'installer-preservation-sentinel.txt'
Set-Content -LiteralPath $sentinel -Value 'preserve-me' -NoNewline
$installer = Join-Path (Split-Path -Parent $PSScriptRoot) 'install.ps1'
$powerShellHost = (Get-Process -Id $PID).Path
$launcher = Join-Path $env:USERPROFILE '.local\bin\shiori.cmd'

function Invoke-InstallerForSmoke {
    $stdoutPath = Join-Path $env:TEMP ("shiori-installer-$([guid]::NewGuid().ToString('N')).stdout")
    $stderrPath = Join-Path $env:TEMP ("shiori-installer-$([guid]::NewGuid().ToString('N')).stderr")
    try {
        $argumentLine = '-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $installer
        $process = Start-Process -FilePath $powerShellHost -ArgumentList $argumentLine -Wait -PassThru -NoNewWindow -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath
        $capturedOutput = ''
        if (Test-Path -LiteralPath $stdoutPath) { $capturedOutput += Get-Content -Raw -LiteralPath $stdoutPath }
        if (Test-Path -LiteralPath $stderrPath) { $capturedOutput += Get-Content -Raw -LiteralPath $stderrPath }
        return [pscustomobject]@{ ExitCode = $process.ExitCode; Output = $capturedOutput }
    } finally {
        Remove-Item -LiteralPath $stdoutPath, $stderrPath -Force -ErrorAction SilentlyContinue
    }
}

$originalPath = $env:PATH
$installedShiori = Get-Command shiori -ErrorAction SilentlyContinue
if ($installedShiori -and $installedShiori.Source) {
    $shioriCommandDirectory = Split-Path -Parent $installedShiori.Source
    $env:PATH = (($originalPath -split ';' | Where-Object { $_.TrimEnd('\') -ine $shioriCommandDirectory.TrimEnd('\') }) -join ';')
}
try {
    $firstResult = Invoke-InstallerForSmoke
} finally {
    $env:PATH = $originalPath
}
if ($firstResult.ExitCode -ne 0) { throw "fresh Windows installation failed: $($firstResult.Output)" }
if ($firstResult.Output -notmatch 'Enjoying SHIORI\?') { throw "fresh installation did not show the GitHub star request. Captured output: $($firstResult.Output)" }
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw 'managed SHIORI launcher was not installed' }
$version = (& $launcher --version | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^shiori [0-9]+\.[0-9]+\.[0-9]+$') { throw 'installed launcher version check failed' }
& $launcher --help *> $null
if ($LASTEXITCODE -ne 0) { throw 'installed CLI health check failed' }
if ((Get-Content -Raw -LiteralPath $sentinel) -cne 'preserve-me') { throw 'existing user data changed during install' }
$previousEnvironment = (Get-Content -Raw -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\NOTCH\current.txt')).Trim()

$secondResult = Invoke-InstallerForSmoke
if ($secondResult.ExitCode -ne 0) { throw "installer-based update failed: $($secondResult.Output)" }
if ($secondResult.Output -match 'Enjoying SHIORI\?') { throw 'fresh-install star request appeared during installer update' }
& $launcher --version *> $null
if ($LASTEXITCODE -ne 0) { throw 'launcher failed after installer update' }
& $launcher --help *> $null
if ($LASTEXITCODE -ne 0) { throw 'CLI health check failed after installer update' }
if ((Get-Content -Raw -LiteralPath $sentinel) -cne 'preserve-me') { throw 'existing user data changed during installer update' }
if (-not (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA "Programs\NOTCH\versions\$previousEnvironment") -PathType Container)) {
    throw 'previous managed environment was deleted during installer update'
}
Write-Host "Windows installer smoke passed under $($PSVersionTable.PSVersion)."
