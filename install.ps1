$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Repository = 'ankush-exe/shiori'
$ApiUrl = "https://api.github.com/repos/$Repository/releases"
$LatestReleasePage = "https://github.com/$Repository/releases"
$InstallRoot = Join-Path $env:LOCALAPPDATA 'Programs\NOTCH'
$UserBin = Join-Path $env:USERPROFILE '.local\bin'
$NotchLauncherPath = Join-Path $UserBin 'notch.cmd'
$FreshInstall = $false
$TemporaryRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("shiori-install-" + [guid]::NewGuid().ToString('N'))
$NewEnvironment = $null
$Activated = $false
$LockStream = $null
$LockAcquired = $false
$ShioriLauncherTemp = $null
$ShioriLauncherPath = $null
$CreatedShioriLauncher = $false
$CurrentTemp = $null
$CurrentBackup = $null
$FailedPointerBackup = $null

function Stop-Install([string]$Message) {
    throw "SHIORI installer: $Message"
}

function Get-CompatiblePython {
    $candidates = @()
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($minor in @('3.14', '3.13', '3.12', '3.11')) {
            $candidates += [pscustomobject]@{ Command = $py.Source; Prefix = "-$minor" }
        }
    }
    foreach ($name in @('python3.14', 'python3.13', 'python3.12', 'python3.11', 'python3', 'python')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) { $candidates += [pscustomobject]@{ Command = $command.Source; Prefix = '' } }
    }

    foreach ($candidate in $candidates) {
        $launcher = $candidate.Command
        $launcherArgs = @()
        if ($candidate.Prefix) { $launcherArgs = @($candidate.Prefix) }
        try {
            $output = @(& $launcher @launcherArgs -c 'import sys; print(sys.executable); raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>$null)
            if ($LASTEXITCODE -eq 0 -and $output.Count -gt 0) { return ([string]$output[-1]).Trim() }
        } catch { }
    }
    Stop-Install 'Python 3.11 or newer is required. Install Python for your user account, then rerun this script.'
}

function Invoke-ShioriPython([string]$Python, [string[]]$Arguments) {
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) { Stop-Install "Python command failed: $($Arguments -join ' ')" }
}

try {
    if (-not $IsWindows -and $env:OS -ne 'Windows_NT') {
        Stop-Install 'install.ps1 is for Windows. Use install.sh on macOS or Linux.'
    }
    $installRootItem = Get-Item -LiteralPath $InstallRoot -Force -ErrorAction SilentlyContinue
    if ($installRootItem -and ($installRootItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Stop-Install "$InstallRoot is a link or reparse point; refusing to modify it."
    }
    $LockParent = Split-Path -Parent $InstallRoot
    New-Item -ItemType Directory -Path $LockParent -Force | Out-Null
    $LockPath = Join-Path $LockParent 'notch.install.lock'
    $lockItem = Get-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
    if ($lockItem -and ($lockItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Stop-Install "$LockPath is a link or reparse point; refusing to use it."
    }
    try {
        $LockStream = [IO.File]::Open($LockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::ReadWrite)
        if ($LockStream.Length -eq 0) { $LockStream.SetLength(1); $LockStream.Flush() }
        try {
            $LockStream.Lock(0, 1)
            $LockAcquired = $true
        } catch [IO.IOException] {
            Stop-Install 'another SHIORI installation or update is in progress; wait for it to finish and retry.'
        }
    } catch {
        if ($_.Exception.Message -like 'SHIORI installer:*') { throw }
        Stop-Install "could not acquire the SHIORI installation lock: $($_.Exception.Message)"
    }
    # Classify after locking so a waiting installer sees the installation
    # completed by the process that held the lock before it.
    $existingInstallRoot = Get-Item -LiteralPath $InstallRoot -Force -ErrorAction SilentlyContinue
    $existingShioriLauncher = Get-Item -LiteralPath (Join-Path $UserBin 'shiori.cmd') -Force -ErrorAction SilentlyContinue
    $FreshInstall = -not $existingInstallRoot -and -not $existingShioriLauncher -and -not (Get-Command shiori -ErrorAction SilentlyContinue)
    $Python = Get-CompatiblePython
    New-Item -ItemType Directory -Path $TemporaryRoot -Force | Out-Null
    $FtsCheckPath = Join-Path $TemporaryRoot 'check_fts5.py'
    @'
import sqlite3
connection = sqlite3.connect(":memory:")
connection.execute("CREATE VIRTUAL TABLE temp.shiori_fts_check USING fts5(value)")
connection.close()
'@ | Set-Content -LiteralPath $FtsCheckPath -Encoding ASCII
    Invoke-ShioriPython -Python $Python -Arguments @($FtsCheckPath)

    $ShioriLauncherPath = Join-Path $UserBin 'shiori.cmd'
    $launcherItem = Get-Item -LiteralPath $ShioriLauncherPath -Force -ErrorAction SilentlyContinue
    if ($launcherItem -and ($launcherItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Stop-Install "$ShioriLauncherPath is a link or reparse point; refusing to replace it."
    }
    if (Test-Path $ShioriLauncherPath) {
        $content = Get-Content -Raw -ErrorAction Stop $ShioriLauncherPath
        if ($content -notmatch 'SHIORI-MANAGED-LAUNCHER v1') {
            Stop-Install "$ShioriLauncherPath already exists and is not installer-managed."
        }
    }

    Write-Host 'Checking the latest compatible stable SHIORI release...'
    New-Item -ItemType Directory -Path $TemporaryRoot -Force | Out-Null
    $DiscoveryPath = Join-Path $TemporaryRoot 'discover_release.py'
    $DiscoveryOutput = Join-Path $TemporaryRoot 'release.json'
    @'
import json, re, sys, urllib.error, urllib.parse, urllib.request
from urllib.parse import urlsplit

arguments = sys.argv[1:]
if len(arguments) == 2:
    repo, output = arguments
    api_root = f"https://api.github.com/repos/{repo}/releases"
    page_root = f"https://github.com/{repo}/releases"
elif len(arguments) == 4:
    repo, api_root, page_root, output = arguments
else:
    raise SystemExit("invalid installer release-discovery arguments")
class Redirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, host): self.host = host
    def redirect_request(self, request, fp, code, message, headers, new_url):
        u = urlsplit(new_url)
        if u.scheme != "https" or u.hostname != self.host or u.port not in (None, 443) or u.username or u.password:
            raise ValueError("GitHub redirected outside its official HTTPS host")
        return super().redirect_request(request, fp, code, message, headers, new_url)

def open_url(url, host, api=False):
    headers = {"User-Agent": "SHIORI-Installer"}
    if api: headers["Accept"] = "application/vnd.github+json"
    return urllib.request.build_opener(Redirect(host)).open(urllib.request.Request(url, headers=headers), timeout=30)

def stable(tag):
    m = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag if isinstance(tag, str) else "")
    return (".".join(m.groups()), tuple(map(int, m.groups()))) if m else None

def compatible(tag, assets):
    parsed = stable(tag)
    if not parsed or not isinstance(assets, list): return None
    version, order = parsed
    archive = f"shiori-{version}.tar.gz"
    base = f"https://github.com/{repo}/releases/download/{tag}/"
    found = {}
    for asset in assets:
        if isinstance(asset, dict) and asset.get("name") in (archive, "SHA256SUMS"):
            name = asset["name"]
            if name in found: return None
            found[name] = asset.get("browser_download_url")
    if found.get(archive) != base + archive or found.get("SHA256SUMS") != base + "SHA256SUMS": return None
    return {"order": order, "tag_name": tag, "draft": False, "prerelease": False,
            "assets": [{"name": archive, "browser_download_url": base + archive},
                       {"name": "SHA256SUMS", "browser_download_url": base + "SHA256SUMS"}]}

def api_candidates():
    records, url = [], api_root + ("&" if "?" in api_root else "?") + "per_page=100"
    for _ in range(10):
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname != "api.github.com" or u.port not in (None, 443) or u.path != f"/repos/{repo}/releases" or u.username or u.password:
            raise ValueError("unexpected GitHub release pagination URL")
        with open_url(url, "api.github.com", True) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024: raise ValueError("GitHub release metadata is unexpectedly large")
            page = json.loads(raw.decode("utf-8"))
            links = response.headers.get("Link", "")
        if not isinstance(page, list): raise ValueError("GitHub returned malformed release metadata")
        records.extend(page)
        match = re.search(r'<([^>]+)>;\s*rel="next"', links)
        url = match.group(1) if match else ""
        if not url: break
    if url: raise ValueError("GitHub release history exceeds safe pagination limit")
    results = []
    for item in records:
        if isinstance(item, dict) and item.get("draft") is False and item.get("prerelease") is False:
            candidate = compatible(item.get("tag_name"), item.get("assets"))
            if candidate: results.append(candidate)
    return results

def html_candidates():
    tags, prereleases = [], set()
    for page in range(1, 21):
        url = page_root if page == 1 else f"{page_root}?page={page}"
        with open_url(url, "github.com") as response:
            body, final, status = response.read(4 * 1024 * 1024 + 1), urlsplit(response.geturl()), response.getcode()
        if status != 200 or len(body) > 4 * 1024 * 1024 or final.scheme != "https" or final.hostname != "github.com" or final.port not in (None, 443) or final.username or final.password or final.path != f"/{repo}/releases":
            raise ValueError("official GitHub releases page returned an unexpected response")
        html = body.decode("utf-8", "strict")
        matches = list(re.finditer(rf'/{re.escape(repo)}/releases/tag/([^"?#/]+)', html))
        for match in matches:
            tag = urllib.parse.unquote(match.group(1)); tags.append(tag)
            if re.search(r"\bpre-release\b|prerelease", html[max(0,match.start()-1600):match.start()+1600], re.I): prereleases.add(tag)
        if not matches or not re.search(rf'href=["\'][^"\']*{re.escape(repo)}/releases\?page={page+1}(?:&|["\'])', html): break
    results = []
    for tag in dict.fromkeys(tags):
        if tag in prereleases or not stable(tag): continue
        url = f"https://github.com/{repo}/releases/expanded_assets/{urllib.parse.quote(tag,safe='')}"
        try:
            with open_url(url, "github.com") as response:
                body, final, status = response.read(2 * 1024 * 1024 + 1), urlsplit(response.geturl()), response.getcode()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
        expected = f"/{repo}/releases/expanded_assets/{urllib.parse.quote(tag,safe='')}"
        if status != 200 or len(body)>2*1024*1024 or final.scheme!="https" or final.hostname!="github.com" or final.port not in (None,443) or final.username or final.password or final.path!=expected or final.query or final.fragment: continue
        assets = []
        try:
            assets_html = body.decode("utf-8", "strict")
        except UnicodeError:
            continue
        for link in re.findall(r'href=["\']([^"\']*/releases/download/[^"\']+)["\']', assets_html):
            asset_url=urllib.parse.urljoin("https://github.com",link); path=urlsplit(asset_url).path
            prefix=f"/{repo}/releases/download/{tag}/"
            if path.startswith(prefix):
                name=urllib.parse.unquote(path[len(prefix):])
                if "/" not in name: assets.append({"name":name,"browser_download_url":asset_url})
        item=compatible(tag,assets)
        if item: results.append(item)
    return results

reason=""
try:
    candidates=api_candidates()
    if not candidates: reason="release history has no compatible stable SHIORI release"
except urllib.error.HTTPError as e:
    h=e.headers or {}; body=e.read(65536).decode("utf-8","replace").lower()
    limited=e.code==429 or (e.code==403 and (h.get("X-RateLimit-Remaining")=="0" or h.get("Retry-After") or "rate limit" in body or "secondary rate" in body))
    if e.code==403 and not limited: raise SystemExit("GitHub returned HTTP 403 without a rate-limit indication")
    if e.code<500 and e.code not in (403,404,429): raise SystemExit(f"GitHub release lookup failed (HTTP {e.code})")
    retry=h.get("Retry-After") or h.get("X-RateLimit-Reset")
    reason=("GitHub API rate limit reached"+(f" (retry guidance: {retry})" if retry else "")) if limited else f"GitHub API unavailable (HTTP {e.code})"
except (urllib.error.URLError,TimeoutError,OSError) as e: reason=f"GitHub API unavailable: {e}"
except (UnicodeError,json.JSONDecodeError,ValueError) as e: reason=f"GitHub returned invalid release metadata: {e}"
if reason:
    print(f"Checking HTML release fallback ({reason}).",file=sys.stderr)
    try: candidates=html_candidates()
    except (urllib.error.HTTPError,urllib.error.URLError,TimeoutError,OSError,UnicodeError,ValueError) as e: raise SystemExit(f"{reason}; official GitHub release fallback failed: {e}")
selected=max(candidates,key=lambda item:item["order"]) if candidates else None
if selected is None: raise SystemExit("no compatible stable SHIORI release with shiori-<version>.tar.gz and SHA256SUMS was found")
with open(output,"w",encoding="utf-8") as stream: json.dump({key:value for key,value in selected.items() if key!="order"},stream)
'@ | Set-Content -LiteralPath $DiscoveryPath -Encoding UTF8
    $discoveryMessages = & $Python $DiscoveryPath $Repository $ApiUrl $LatestReleasePage $DiscoveryOutput 2>&1
    if ($LASTEXITCODE -ne 0) {
        $discoveryError = (($discoveryMessages | ForEach-Object { [string]$_ }) -join ' ').Trim()
        if (-not $discoveryError) { $discoveryError = 'release discovery failed. Check GitHub access and retry.' }
        if (Test-Path -LiteralPath $DiscoveryOutput) { Remove-Item -LiteralPath $DiscoveryOutput -Force }
        Stop-Install $discoveryError
    }
    try { $release = Get-Content -Raw -LiteralPath $DiscoveryOutput | ConvertFrom-Json -ErrorAction Stop }
    catch { Stop-Install 'GitHub returned invalid release discovery data.' }

    if ($release.draft -or $release.prerelease -or $release.tag_name -notmatch '^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
        Stop-Install 'selected GitHub release is not a stable SHIORI version.'
    }
    $ReleaseTag = [string]$release.tag_name
    $ReleaseVersion = $ReleaseTag -replace '^v', ''
    $ArchiveName = "shiori-$ReleaseVersion.tar.gz"
    $archiveAssets = @($release.assets | Where-Object { [string]$_.name -ceq $ArchiveName })
    $checksumAssets = @($release.assets | Where-Object { [string]$_.name -ceq 'SHA256SUMS' })
    if ($archiveAssets.Count -ne 1 -or $checksumAssets.Count -ne 1) {
        Stop-Install 'release must contain exactly one source archive and one SHA256SUMS asset.'
    }
    $assets = @{}
    foreach ($asset in $release.assets) { $assets[[string]$asset.name] = [string]$asset.browser_download_url }
    if (-not $assets.ContainsKey($ArchiveName) -or -not $assets.ContainsKey('SHA256SUMS')) {
        Stop-Install 'release is missing the versioned source archive or SHA256SUMS asset.'
    }
    $DownloadBase = "https://github.com/$Repository/releases/download/$ReleaseTag/"
    $ArchiveUrl = $DownloadBase + $ArchiveName
    $SumsUrl = $DownloadBase + 'SHA256SUMS'
    if ($assets[$ArchiveName] -cne $ArchiveUrl -or $assets['SHA256SUMS'] -cne $SumsUrl) {
        Stop-Install 'release assets are not hosted at the official SHIORI release URL.'
    }

    New-Item -ItemType Directory -Path $TemporaryRoot -Force | Out-Null
    $ArchivePath = Join-Path $TemporaryRoot $ArchiveName
    $SumsPath = Join-Path $TemporaryRoot 'SHA256SUMS'
    Write-Host "Downloading SHIORI $ReleaseVersion..."
    try {
        Invoke-WebRequest -Uri $ArchiveUrl -OutFile $ArchivePath -UseBasicParsing -TimeoutSec 300
        Invoke-WebRequest -Uri $SumsUrl -OutFile $SumsPath -UseBasicParsing -TimeoutSec 60
    } catch {
        Stop-Install 'download failed. Check your network connection and retry.'
    }
    if ((Get-Item -LiteralPath $ArchivePath).Length -gt 128MB -or (Get-Item -LiteralPath $SumsPath).Length -gt 4MB) {
        Stop-Install 'release download exceeds the installer size limits.'
    }

    $sumLines = @(Get-Content -LiteralPath $SumsPath)
    $checksumMatches = @($sumLines | Where-Object { $_ -match ('^([0-9a-fA-F]{64})\s+\*?' + [regex]::Escape($ArchiveName) + '$') })
    if ($checksumMatches.Count -ne 1) { Stop-Install 'SHA256SUMS must contain exactly one checksum for the source archive.' }
    $expectedHash = [regex]::Match($checksumMatches[0], '^([0-9a-fA-F]{64})').Groups[1].Value.ToLowerInvariant()
    $actualHash = (Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -cne $expectedHash) { Stop-Install 'source archive SHA-256 does not match SHA256SUMS.' }

    $ValidatorPath = Join-Path $TemporaryRoot 'validate_release.py'
    @'
import re, sys, tarfile, tomllib
from pathlib import PurePosixPath

archive, version = sys.argv[1:]
root = f"shiori-{version}"
try:
    with tarfile.open(archive, "r:gz") as source:
        members = source.getmembers()
        if len(members) > 10000 or sum(member.size for member in members) > 256 * 1024 * 1024:
            raise ValueError("source archive exceeds safe size or entry limits")
        seen = set()
        for member in members:
            path = PurePosixPath(member.name)
            normalized = path.as_posix().rstrip("/")
            if ("\\" in member.name or path.is_absolute() or ".." in path.parts or "." in path.parts
                    or not path.parts or path.parts[0] != root or member.name.rstrip("/") != normalized or normalized in seen):
                raise ValueError("source archive contains an unexpected path")
            seen.add(normalized)
            if not (member.isfile() or member.isdir()):
                raise ValueError("source archive contains a link or special entry")
        file_paths = {item.name.rstrip("/") for item in members if item.isfile()}
        for file_path in file_paths:
            if any(parent.as_posix() in file_paths for parent in PurePosixPath(file_path).parents):
                raise ValueError("source archive contains conflicting file paths")
            if any(path.startswith(file_path + "/") for path in seen):
                raise ValueError("source archive contains conflicting file paths")
        files = {item.name: item for item in members if item.isfile()}
        init = source.extractfile(files[f"{root}/shiori/__init__.py"]).read().decode("utf-8")
        project_text = source.extractfile(files[f"{root}/pyproject.toml"]).read().decode("utf-8")
    match = re.search(r"^__version__\s*=\s*['\"]([^'\"]+)['\"]", init, re.MULTILINE)
    project = tomllib.loads(project_text)
    if not match or match.group(1) != version:
        raise ValueError("source package version does not match the GitHub release tag")
    if project.get("project", {}).get("name") != "shiori":
        raise ValueError("source archive package name is not SHIORI")
    if project.get("project", {}).get("requires-python") != ">=3.11":
        raise ValueError("source archive Python requirement differs from the installer requirement")
    project_data = project.get("project", {})
    if project_data.get("dependencies") != ["textual>=0.58,<2", "typer>=0.15,<0.16"]:
        raise ValueError("source archive declares unexpected runtime dependencies")
    if project_data.get("scripts") != {"shiori": "shiori.main:main"} or project_data.get("dynamic") != ["version"]:
        raise ValueError("source archive declares unexpected CLI or version metadata")
    if project.get("build-system", {}).get("build-backend") != "setuptools.build_meta" or project.get("build-system", {}).get("requires") != ["setuptools==80.9.0"]:
        raise ValueError("source archive uses an unrecognized Python build backend")
    if f"{root}/setup.py" in files:
        raise ValueError("source archive contains an executable setup.py")
except Exception as error:
    print(f"SHIORI installer: release validation failed: {error}", file=sys.stderr)
    raise SystemExit(1)
'@ | Set-Content -LiteralPath $ValidatorPath -Encoding UTF8
    Invoke-ShioriPython -Python $Python -Arguments @($ValidatorPath, $ArchivePath, $ReleaseVersion)

    $runId = (Get-Date -Format 'yyyyMMddHHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
    $NewEnvironment = Join-Path (Join-Path $InstallRoot 'versions') "venv-$ReleaseVersion-$runId"
    $currentFile = Join-Path $InstallRoot 'current.txt'
    $currentTemp = Join-Path $InstallRoot ".current-$runId.tmp"
    $CurrentBackup = Join-Path $InstallRoot ".current-$runId.backup"
    $FailedPointerBackup = Join-Path $InstallRoot ".current-$runId.failed"
    $previousPointer = $null
    $previousVersion = $null
    if (Test-Path $InstallRoot) {
        $managedMarker = Join-Path $InstallRoot '.notch-managed'
        $markerItem = Get-Item -LiteralPath $managedMarker -Force -ErrorAction SilentlyContinue
        if ($markerItem -and ($markerItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Stop-Install "$managedMarker is a link or reparse point; refusing to modify it."
        }
        if (Test-Path $managedMarker) {
            $marker = (Get-Content -Raw -LiteralPath $managedMarker).Trim()
            if ($marker -cne "$Repository managed-install-v1" -and $marker -cne 'ankush-exe/notch managed-install-v1') {
                Stop-Install "$InstallRoot has an unrecognized application marker; refusing to modify it."
            }
        } elseif (@(Get-ChildItem -LiteralPath $InstallRoot -Force).Count -gt 0) {
            Stop-Install "$InstallRoot already contains files and is not managed by this installer; move it aside before installing SHIORI."
        }
    }
    $currentItem = Get-Item -LiteralPath $currentFile -Force -ErrorAction SilentlyContinue
    if ($currentItem) {
        if ($currentItem.PSIsContainer -or ($currentItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Stop-Install "$currentFile is not a regular application version pointer; refusing to replace it."
        }
        $previousPointer = (Get-Content -Raw -LiteralPath $currentFile).Trim()
        if ($previousPointer -notmatch '^venv-[A-Za-z0-9.+_-]+$') { Stop-Install "$currentFile contains an invalid version pointer; refusing to replace it." }
        $previousExecutable = Join-Path (Join-Path (Join-Path $InstallRoot 'versions') $previousPointer) 'Scripts\shiori.exe'
        if (-not (Test-Path $previousExecutable -PathType Leaf)) {
            $previousExecutable = Join-Path (Join-Path (Join-Path $InstallRoot 'versions') $previousPointer) 'Scripts\notch.exe'
        }
        if (-not (Test-Path $previousExecutable -PathType Leaf)) { Stop-Install 'the current managed environment is incomplete; refusing to replace it.' }
        $previousOutput = & $previousExecutable --version
        if ($LASTEXITCODE -ne 0 -or (($previousOutput | Select-Object -First 1) -join '').Trim() -notmatch '^(shiori|notch) [0-9]+\.[0-9]+\.[0-9]+$') {
            Stop-Install 'the current managed environment failed its version check; refusing to replace it.'
        }
        $previousVersion = (($previousOutput | Select-Object -First 1) -join '').Trim()
    }
    New-Item -ItemType Directory -Path $InstallRoot -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $InstallRoot 'versions') -Force | Out-Null
    New-Item -ItemType Directory -Path $NewEnvironment -Force | Out-Null
    Write-Host 'Creating an isolated Python environment...'
    Invoke-ShioriPython -Python $Python -Arguments @('-m', 'venv', $NewEnvironment)
    Write-Host 'Installing SHIORI and its dependencies...'
    $venvPython = Join-Path $NewEnvironment 'Scripts\python.exe'
    Invoke-ShioriPython -Python $venvPython -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', $ArchivePath)
    Push-Location $TemporaryRoot
    try {
        $InstalledCheckPath = Join-Path $TemporaryRoot 'validate_installed_package.py'
        @"
import sqlite3, shiori
assert shiori.__version__ == '$ReleaseVersion'
connection = sqlite3.connect(":memory:")
connection.execute("CREATE VIRTUAL TABLE temp.shiori_fts_check USING fts5(value)")
connection.close()
"@ | Set-Content -LiteralPath $InstalledCheckPath -Encoding ASCII
        Invoke-ShioriPython -Python $venvPython -Arguments @($InstalledCheckPath)
    } finally {
        Pop-Location
    }

    New-Item -ItemType Directory -Path $UserBin -Force | Out-Null
    $ShioriLauncherTemp = Join-Path $UserBin ".shiori-$runId.cmd"
    @'
@echo off
rem SHIORI-MANAGED-LAUNCHER v1
set "NOTCH_INSTALL_ROOT=%LOCALAPPDATA%\Programs\NOTCH"
set "NOTCH_VERSION="
set /p NOTCH_VERSION=<"%NOTCH_INSTALL_ROOT%\current.txt"
if not defined NOTCH_VERSION (
  echo SHIORI: installation pointer is missing. Re-run the installer. 1>&2
  exit /b 1
)
"%NOTCH_INSTALL_ROOT%\versions\%NOTCH_VERSION%\Scripts\shiori.exe" %*
'@ | Set-Content -LiteralPath $ShioriLauncherTemp -Encoding ASCII
    $pointerName = Split-Path -Leaf $NewEnvironment
    Set-Content -LiteralPath $currentTemp -Value $pointerName -Encoding ASCII
    if (Test-Path -LiteralPath $ShioriLauncherPath) {
        # A validated managed launcher already reads the current.txt pointer;
        # leaving it in place avoids an unnecessary replacement window.
        Remove-Item -LiteralPath $ShioriLauncherTemp -Force
    } else {
        [IO.File]::Move($ShioriLauncherTemp, $ShioriLauncherPath)
        $CreatedShioriLauncher = $true
    }
    if (Test-Path $currentFile) {
        [IO.File]::Replace($currentTemp, $currentFile, $CurrentBackup)
    } else {
        [IO.File]::Move($currentTemp, $currentFile)
    }
    $Activated = $true
    $verificationError = $null
    try {
        $actualVersionOutput = & $ShioriLauncherPath --version
        $actualVersionExitCode = $LASTEXITCODE
        $actualVersion = (($actualVersionOutput | Select-Object -First 1) -join '').Trim()
        if ($actualVersionExitCode -ne 0 -or $actualVersion -cne "shiori $ReleaseVersion") {
            throw "version check failed (exit $actualVersionExitCode; received '$actualVersion'; expected 'shiori $ReleaseVersion')"
        }
        & $ShioriLauncherPath --help *> $null
        if ($LASTEXITCODE -ne 0) { throw 'CLI health check failed' }
    } catch { $verificationError = $_ }
    if ($verificationError) {
        if ($null -ne $previousPointer) {
            try {
                if (-not (Test-Path -LiteralPath $CurrentBackup -PathType Leaf)) { throw 'the saved previous pointer is missing' }
                [IO.File]::Replace($CurrentBackup, $currentFile, $FailedPointerBackup)
                if ($previousExecutable -match '\\notch\.exe$') {
                    $restored = (& $previousExecutable --version | Select-Object -First 1) -join ''
                } else {
                    $restored = (& $ShioriLauncherPath --version | Select-Object -First 1) -join ''
                }
                $rollbackExitCode = $LASTEXITCODE
                if ($rollbackExitCode -ne 0 -or $restored.Trim() -cne $previousVersion) {
                    throw "the old version did not verify (exit $rollbackExitCode; received '$($restored.Trim())'; expected '$previousVersion')"
                }
                Remove-Item -LiteralPath $FailedPointerBackup -Force -ErrorAction SilentlyContinue
            } catch { Stop-Install "activation failed ($verificationError); rollback could not be verified: $_" }
            if ($previousExecutable -match '\\notch\.exe$' -and -not $existingShioriLauncher) {
                Remove-Item -LiteralPath $ShioriLauncherPath -Force -ErrorAction SilentlyContinue
            }
            Stop-Install "activation failed ($verificationError); previous version was restored and verified."
        }
        Remove-Item -LiteralPath $currentFile, $ShioriLauncherPath -Force -ErrorAction Stop
        if ((Test-Path $currentFile) -or (Test-Path $ShioriLauncherPath)) { Stop-Install 'fresh activation cleanup could not be verified.' }
        Stop-Install "fresh installation verification failed ($verificationError); activation was removed."
    }
    if (Test-Path -LiteralPath $CurrentBackup) {
        Remove-Item -LiteralPath $CurrentBackup -Force -ErrorAction SilentlyContinue
    }
    Set-Content -LiteralPath (Join-Path $InstallRoot '.notch-managed') -Value "$Repository managed-install-v1" -Encoding ASCII
    if (Test-Path $NotchLauncherPath) {
        $notchItem = Get-Item -LiteralPath $NotchLauncherPath -Force
        $notchLauncher = Get-Content -Raw -LiteralPath $NotchLauncherPath
        if (-not ($notchItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -and $notchLauncher -match '(?m)^rem NOTCH-MANAGED-LAUNCHER v1\s*$') {
            Remove-Item -LiteralPath $NotchLauncherPath -Force
        }
    }

    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $pathEntries = @($userPath -split ';' | Where-Object { $_ })
    if (-not ($pathEntries | Where-Object { $_.TrimEnd('\') -ieq $UserBin.TrimEnd('\') })) {
        [Environment]::SetEnvironmentVariable('Path', (($pathEntries + $UserBin) -join ';'), 'User')
        Write-Host "Added $UserBin to your user PATH. Open a new terminal to use the shiori command."
    }
    $color = $false
    if (-not $env:NO_COLOR -and [Environment]::UserInteractive) {
        try { $color = $Host.UI.SupportsVirtualTerminal } catch { $color = $false }
    }
    if ($color) { Write-Host "`n✓ SHIORI installed successfully!`n" -ForegroundColor Green } else { Write-Host "`n✓ SHIORI installed successfully!`n" }
    Write-Host "栞 SHIORI`nYour thoughts. Never lost.`n`nGet started`n  shiori`n`nUseful commands`n  shiori --help`n  shiori add `"My first note`"`n  shiori list`n  shiori update"
    if ($FreshInstall) { Write-Host "`nEnjoying SHIORI?`nGive the project a star on GitHub. It helps SHIORI grow.`nhttps://github.com/ankush-exe/shiori" }
    Write-Host "`nBuilt with care. Made for your thoughts.`n`nYour notes and database were not changed."
} catch {
    if ($_.Exception.Message -like 'SHIORI installer:*') { [Console]::Error.WriteLine($_.Exception.Message) }
    else { [Console]::Error.WriteLine("SHIORI installer: $($_.Exception.Message)") }
    exit 1
} finally {
    if (-not $Activated -and $NewEnvironment -and (Test-Path $NewEnvironment)) {
        Remove-Item -LiteralPath $NewEnvironment -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($LockAcquired -and -not $Activated -and $CreatedShioriLauncher -and (Test-Path $ShioriLauncherPath)) {
        Remove-Item -LiteralPath $ShioriLauncherPath -Force -ErrorAction SilentlyContinue
    }
    if ($ShioriLauncherTemp -and (Test-Path $ShioriLauncherTemp)) {
        Remove-Item -LiteralPath $ShioriLauncherTemp -Force -ErrorAction SilentlyContinue
    }
    if ($CurrentTemp -and (Test-Path $CurrentTemp)) {
        Remove-Item -LiteralPath $CurrentTemp -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path $TemporaryRoot) {
        Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($LockStream) {
        if ($LockAcquired) {
            try { $LockStream.Unlock(0, 1) } catch { }
        }
        $LockStream.Dispose()
    }
}
