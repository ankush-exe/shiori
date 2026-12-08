#!/bin/sh
set -eu

repository="ankush-exe/shiori"
install_root="${HOME:?HOME must be set}/.local/opt/notch"
user_bin="${HOME:?HOME must be set}/.local/bin"
activated=0
new_env=""
temporary_dir=""
current_link=""
shiori_launcher_temp=""
lock_pid=""
lock_fifo=""
lock_fd_open=0
lock_acquired=0
fail() {
    printf 'SHIORI installer: %s\n' "$1" >&2
    exit 1
}

usage() {
    cat <<'EOF'
Install or upgrade the latest stable SHIORI GitHub release.

Usage:
  install.sh

Optional environment:
  SHIORI_PYTHON  Python 3.11+ executable to use.
EOF
}

if [ "$#" -gt 0 ]; then
    if [ "$#" -eq 1 ] && [ "$1" = "--help" ]; then
        usage
        exit 0
    fi
    usage >&2
    fail "unexpected arguments"
fi

system_name=$(uname -s)
case "$system_name" in
    Darwin|Linux) ;;
    MINGW*|MSYS*|CYGWIN*)
        fail "run install.ps1 from PowerShell on Windows; install.sh supports macOS and Linux/WSL"
        ;;
    *)
        fail "unsupported operating system: $system_name (supported: macOS and Linux/WSL)"
        ;;
esac

command -v curl >/dev/null 2>&1 || fail "curl is required"
command -v mktemp >/dev/null 2>&1 || fail "mktemp is required"

python_bin=""
if [ -n "${SHIORI_PYTHON:-}" ]; then
    selected_python=$SHIORI_PYTHON
    if command -v "$selected_python" >/dev/null 2>&1 && "$selected_python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
        python_bin=$(command -v "$selected_python")
    else
        fail "SHIORI_PYTHON must point to Python 3.11 or newer"
    fi
else
    for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
            python_bin=$(command -v "$candidate")
            break
        fi
    done
fi
[ -n "$python_bin" ] || fail "Python 3.11 or newer is required; install it and rerun this command"

if ! "$python_bin" -c 'import sqlite3; c=sqlite3.connect(":memory:"); c.execute("CREATE VIRTUAL TABLE temp.notch_fts_check USING fts5(value)"); c.close()' >/dev/null 2>&1; then
    fail "Python was built without SQLite FTS5 support; install a Python distribution with FTS5 enabled"
fi

shiori_launcher="$user_bin/shiori"
notch_launcher="$user_bin/notch"
had_shiori_launcher=0
if [ -e "$shiori_launcher" ] || [ -L "$shiori_launcher" ]; then had_shiori_launcher=1; fi
fresh_install=0
if [ -L "$install_root" ]; then
    fail "$install_root is a symlink; move it aside before installing NOTCH"
fi

temporary_dir=$(mktemp -d "${TMPDIR:-/tmp}/notch-install.XXXXXX") || fail "could not create a temporary directory"
cleanup() {
    result=$?
    if [ "$lock_fd_open" -eq 1 ]; then
        exec 9>&-
        lock_fd_open=0
    fi
    if [ -n "$lock_pid" ]; then
        wait "$lock_pid" 2>/dev/null || true
        lock_pid=""
    fi
    if [ "$activated" -ne 1 ] && [ -n "$new_env" ] && [ -d "$new_env" ]; then
        rm -rf "$new_env"
    fi
    if [ "$lock_acquired" -eq 1 ] && [ "$activated" -ne 1 ] && [ "$fresh_install" -eq 1 ]; then
        if [ -L "$install_root/current" ] && [ "$(readlink "$install_root/current")" = "$new_env" ]; then
            rm -f "$install_root/current"
        fi
        if [ -f "$shiori_launcher" ] && grep -Fq '# SHIORI-MANAGED-LAUNCHER v1' "$shiori_launcher" 2>/dev/null; then
            rm -f "$shiori_launcher"
        fi
    fi
    [ -z "$current_link" ] || rm -f "$current_link"
    [ -z "$shiori_launcher_temp" ] || rm -f "$shiori_launcher_temp"
    if [ -n "$temporary_dir" ] && [ -d "$temporary_dir" ]; then
        rm -rf "$temporary_dir"
    fi
    exit "$result"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

lock_parent="$HOME/.local/opt"
mkdir -p "$lock_parent" || fail "could not create the per-user installation lock directory"
lock_path="$lock_parent/notch.install.lock"
lock_fifo="$temporary_dir/lock.fifo"
lock_status="$temporary_dir/lock.status"
mkfifo "$lock_fifo" || fail "could not prepare the installation lock"
exec 9<> "$lock_fifo"
lock_fd_open=1
"$python_bin" -c 'import fcntl, os, stat, sys
path = sys.argv[1]
try:
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError("lock path is not a regular file with one link")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("BUSY", flush=True)
        raise SystemExit(73)
except SystemExit:
    raise
except Exception as error:
    print("ERROR " + str(error), flush=True)
    raise SystemExit(74)
print("LOCKED", flush=True)
sys.stdin.buffer.read()
fcntl.flock(fd, fcntl.LOCK_UN)
os.close(fd)' "$lock_path" < "$lock_fifo" > "$lock_status" 2>&1 9>&- &
lock_pid=$!
attempt=0
while [ ! -s "$lock_status" ] && [ "$attempt" -lt 100 ]; do
    kill -0 "$lock_pid" 2>/dev/null || break
    sleep 0.05
    attempt=$((attempt + 1))
done
lock_state=$(cat "$lock_status" 2>/dev/null || true)
case "$lock_state" in
    LOCKED) lock_acquired=1 ;;
    BUSY) fail "another SHIORI installation or update is in progress; wait for it to finish and retry" ;;
    ERROR\ *) fail "could not acquire the SHIORI installation lock: ${lock_state#ERROR }" ;;
    *) fail "could not start the SHIORI installation lock process" ;;
esac

# Classify only after acquiring the shared lock. A second installer may have
# started while the first one was still installing and must not call itself fresh.
if [ ! -e "$install_root" ] && [ ! -L "$install_root" ] && [ ! -e "$shiori_launcher" ] && [ ! -L "$shiori_launcher" ]; then
    fresh_install=1
    if command -v shiori >/dev/null 2>&1; then fresh_install=0; fi
fi

if [ -L "$shiori_launcher" ] || { [ -e "$shiori_launcher" ] && ! grep -Fq '# SHIORI-MANAGED-LAUNCHER v1' "$shiori_launcher" 2>/dev/null; }; then
    fail "$shiori_launcher already exists and is not managed by this installer; move it aside before installing SHIORI"
fi
managed_marker="$install_root/.notch-managed"
if [ -L "$managed_marker" ]; then
    fail "$managed_marker is a symlink; refusing to modify it"
fi
if [ -e "$install_root" ]; then
    if [ -f "$managed_marker" ]; then
        marker=$(cat "$managed_marker")
        [ "$marker" = "$repository managed-install-v1" ] || [ "$marker" = "ankush-exe/notch managed-install-v1" ] || fail "$install_root has an unrecognized application marker; refusing to modify it"
    elif [ -n "$(ls -A "$install_root" 2>/dev/null)" ]; then
        fail "$install_root already contains files and is not managed by this installer; move it aside before installing SHIORI"
    fi
fi
if { [ -e "$install_root/current" ] || [ -L "$install_root/current" ]; } && [ ! -L "$install_root/current" ]; then
    fail "$install_root/current is not a NOTCH-managed symlink; refusing to replace it"
fi
if [ -L "$install_root/current" ]; then
    current_target=$(readlink "$install_root/current")
    case "$current_target" in
        "$install_root"/venv-*) { [ -x "$current_target/bin/notch" ] || [ -x "$current_target/bin/shiori" ]; } || fail "the current application version is incomplete; refusing to replace it" ;;
        *) fail "$install_root/current points outside the managed install; refusing to replace it" ;;
    esac
fi

printf 'Checking the latest compatible stable SHIORI release...\n'
release_json="$temporary_dir/release.json"
if ! "$python_bin" - "$repository" "$release_json" <<'PY'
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
PY
then
    fail "no compatible stable SHIORI release was found; the existing installation was not changed"
fi

release_meta="$temporary_dir/release-meta.txt"
if ! "$python_bin" - "$release_json" "$repository" > "$release_meta" <<'PY'
import json
import re
import sys

path, repository = sys.argv[1:]
try:
    with open(path, encoding="utf-8") as stream:
        release = json.load(stream)
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("GitHub did not return a stable release")
    tag = release.get("tag_name", "")
    match = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag)
    if not match:
        raise ValueError("release tag is not a stable semantic version")
    version = ".".join(match.groups())
    expected_names = {f"shiori-{version}.tar.gz", "SHA256SUMS"}
    release_assets = release.get("assets", [])
    if not isinstance(release_assets, list):
        raise ValueError("release assets are malformed")
    assets = {}
    for asset in release_assets:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        if name in expected_names:
            if name in assets:
                raise ValueError(f"release contains duplicate {name} assets")
            assets[name] = asset.get("browser_download_url", "")
    if not expected_names.issubset(assets):
        raise ValueError("release is missing shiori-<version>.tar.gz or SHA256SUMS")
    base = f"https://github.com/{repository}/releases/download/{tag}/"
    archive_name = f"shiori-{version}.tar.gz"
    archive_url = assets[archive_name]
    sums_url = assets["SHA256SUMS"]
    if archive_url != base + archive_name or sums_url != base + "SHA256SUMS":
        raise ValueError("release assets are not hosted at the official SHIORI release URL")
    print("\t".join((tag, version, archive_url, sums_url)))
except Exception as exc:
    print(f"SHIORI installer: invalid GitHub release metadata: {exc}", file=sys.stderr)
    sys.exit(1)
PY
then
    fail "selected GitHub release metadata is invalid; the existing installation was not changed"
fi
IFS="$(printf '\t')" read -r release_tag release_version archive_url sums_url < "$release_meta"

archive="$temporary_dir/shiori-$release_version.tar.gz"
sums="$temporary_dir/SHA256SUMS"
printf 'Downloading SHIORI %s…\n' "$release_version"
if ! curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-filesize 134217728 --retry 3 --retry-delay 1 --connect-timeout 15 --max-time 300 "$archive_url" --output "$archive"; then
    fail "could not download the SHIORI source archive"
fi
if ! curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 3 --retry-delay 1 --connect-timeout 15 --max-time 60 "$sums_url" --output "$sums"; then
    fail "could not download the release checksum manifest"
fi

if ! "$python_bin" - "$archive" "$sums" "$release_version" <<'PY'
import hashlib
import re
import sys
import tarfile
import tomllib
from pathlib import PurePosixPath

archive_path, sums_path, expected_version = sys.argv[1:]
archive_name = f"shiori-{expected_version}.tar.gz"
try:
    with open(sums_path, encoding="utf-8") as stream:
        entries = [line.strip() for line in stream if line.strip()]
    matches = [
        re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?" + re.escape(archive_name), line)
        for line in entries
    ]
    matches = [match for match in matches if match]
    if len(matches) != 1:
        raise ValueError("SHA256SUMS must contain exactly one checksum for the SHIORI source archive")
    expected_hash = matches[0].group(1).lower()
    hasher = hashlib.sha256()
    with open(archive_path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    if hasher.hexdigest() != expected_hash:
        raise ValueError("source archive SHA-256 does not match SHA256SUMS")

    root = f"shiori-{expected_version}"
    with tarfile.open(archive_path, "r:gz") as tar:
        members = tar.getmembers()
        if len(members) > 10000 or sum(member.size for member in members) > 256 * 1024 * 1024:
            raise ValueError("source archive exceeds safe size or entry limits")
        seen = set()
        for member in members:
            member_path = PurePosixPath(member.name)
            normalized = member_path.as_posix().rstrip("/")
            if ("\\" in member.name or member_path.is_absolute() or ".." in member_path.parts
                    or "." in member_path.parts or not member_path.parts or member_path.parts[0] != root
                    or member.name.rstrip("/") != normalized or normalized in seen):
                raise ValueError("source archive contains an unexpected path")
            seen.add(normalized)
            if not (member.isfile() or member.isdir()):
                raise ValueError("source archive contains a link or special entry")
        file_paths = {member.name.rstrip("/") for member in members if member.isfile()}
        for file_path in file_paths:
            if any(parent.as_posix() in file_paths for parent in PurePosixPath(file_path).parents):
                raise ValueError("source archive contains conflicting file paths")
            if any(path.startswith(file_path + "/") for path in seen):
                raise ValueError("source archive contains conflicting file paths")
        files = {member.name: member for member in members if member.isfile()}
        init_name = f"{root}/shiori/__init__.py"
        project_name = f"{root}/pyproject.toml"
        if init_name not in files or project_name not in files:
            raise ValueError("source archive does not contain the SHIORI Python project")
        init_stream = tar.extractfile(files[init_name])
        project_stream = tar.extractfile(files[project_name])
        if init_stream is None or project_stream is None:
            raise ValueError("source archive is incomplete")
        init_text = init_stream.read().decode("utf-8")
        version_match = re.search(r"^__version__\s*=\s*['\"]([^'\"]+)['\"]", init_text, re.MULTILINE)
        if not version_match or version_match.group(1) != expected_version:
            raise ValueError("source package version does not match the GitHub release tag")
        project = tomllib.loads(project_stream.read().decode("utf-8"))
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
except Exception as exc:
    print(f"SHIORI installer: release validation failed: {exc}", file=sys.stderr)
    sys.exit(1)
PY
then
    fail "release validation failed; no application code was installed"
fi

run_id=$(date '+%Y%m%d%H%M%S').$$
new_env="$install_root/venv-$release_version-$run_id"
current_link="$install_root/.current-$run_id"
shiori_launcher_temp="$user_bin/.shiori-$run_id"
mkdir -p "$install_root" "$user_bin" || fail "could not create the user install directories"

printf 'Creating an isolated Python environment…\n'
if ! "$python_bin" -m venv "$new_env"; then
    fail "could not create a virtual environment with $python_bin"
fi
if ! "$new_env/bin/python" -m pip install --disable-pip-version-check --no-input "$archive"; then
    fail "package installation failed; the existing NOTCH installation was left active"
fi
if ! (
    cd "$temporary_dir"
    "$new_env/bin/python" - "$release_version" <<'PY'
import sqlite3
import sys
import shiori

expected = sys.argv[1]
if shiori.__version__ != expected:
    raise SystemExit(f"installed SHIORI {shiori.__version__} does not match release {expected}")
connection = sqlite3.connect(":memory:")
connection.execute("CREATE VIRTUAL TABLE temp.notch_fts_check USING fts5(value)")
connection.close()
PY
); then
    fail "installed application validation failed; the existing NOTCH installation was left active"
fi

cat > "$shiori_launcher_temp" <<'EOF'
#!/bin/sh
# SHIORI-MANAGED-LAUNCHER v1
exec "${HOME:?HOME must be set}/.local/opt/notch/current/bin/shiori" "$@"
EOF
chmod 755 "$shiori_launcher_temp"
ln -s "$new_env" "$current_link" || fail "could not prepare the version switch"
previous_target=""
previous_version=""
previous_executable=""
if [ -L "$install_root/current" ]; then
    previous_target=$(readlink "$install_root/current")
    if [ -x "$previous_target/bin/shiori" ]; then previous_executable="$previous_target/bin/shiori"
    elif [ -x "$previous_target/bin/notch" ]; then previous_executable="$previous_target/bin/notch"
    fi
    if [ -n "$previous_executable" ]; then previous_version=$("$previous_executable" --version 2>/dev/null || true); fi
fi
mv -f "$shiori_launcher_temp" "$shiori_launcher" || fail "could not prepare the SHIORI launcher"
if ! "$python_bin" - "$current_link" "$install_root/current" <<'PY'
import os
import sys

os.replace(sys.argv[1], sys.argv[2])
PY
then
    fail "could not activate the new version; the existing NOTCH installation remains active"
fi
if ! actual_version=$("$shiori_launcher" --version 2>/dev/null) || [ "$actual_version" != "shiori $release_version" ] || ! "$shiori_launcher" --help >/dev/null 2>&1; then
    if [ -n "$previous_target" ]; then
        rollback_link="$install_root/.rollback-$$"
        ln -s "$previous_target" "$rollback_link" && mv -f "$rollback_link" "$install_root/current" || fail "activation verification failed and rollback could not be restored; previous environment is retained"
        if [ "$previous_executable" = "$previous_target/bin/notch" ]; then
            if ! rollback_version=$("$previous_executable" --version 2>/dev/null) || [ "$rollback_version" != "$previous_version" ]; then
                fail "activation verification failed; pointer was restored but the legacy NOTCH environment could not be verified"
            fi
            if [ "$had_shiori_launcher" -eq 0 ]; then rm -f "$shiori_launcher"; fi
        elif ! rollback_version=$("$shiori_launcher" --version 2>/dev/null) || [ "$rollback_version" != "$previous_version" ] || ! "$shiori_launcher" --help >/dev/null 2>&1; then
            fail "activation verification failed; pointer was restored but rollback could not be verified"
        fi
        fail "activation verification failed; previous version was restored"
    fi
    rm -f "$install_root/current" "$shiori_launcher"
    fail "fresh installation verification failed; activation was removed"
fi
activated=1
printf '%s\n' "$repository managed-install-v1" > "$managed_marker"

path_config=""
current_shell=${SHELL:-}
case "${current_shell##*/}" in
    zsh) path_config="$HOME/.zshrc" ;;
    bash)
        if [ "$system_name" = "Darwin" ]; then
            path_config="$HOME/.bash_profile"
        else
            path_config="$HOME/.bashrc"
        fi
        ;;
    fish) path_config="$HOME/.config/fish/config.fish" ;;
    *) path_config="$HOME/.profile" ;;
esac
case ":${PATH:-}:" in
    *":$user_bin:"*) ;;
    *)
        if ! grep -Fq '# >>> SHIORI PATH >>>' "$path_config" 2>/dev/null; then
            mkdir -p "$(dirname "$path_config")"
            if [ "${current_shell##*/}" = "fish" ]; then
                cat >> "$path_config" <<'EOF'

# >>> SHIORI PATH >>>
fish_add_path "$HOME/.local/bin"
# <<< SHIORI PATH <<<
EOF
            else
                cat >> "$path_config" <<'EOF'

# >>> SHIORI PATH >>>
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
# <<< SHIORI PATH <<<
EOF
            fi
        fi
        if [ "${current_shell##*/}" = "fish" ]; then
            printf 'Added %s to %s. Open a new shell or run: fish_add_path "%s"\n' "$user_bin" "$path_config" "$user_bin"
        else
            printf 'Added %s to %s. Open a new shell or run: export PATH="$HOME/.local/bin:$PATH"\n' "$user_bin" "$path_config"
        fi
        ;;
esac

# Remove only the obsolete launcher created by the previous SHIORI/NOTCH installer.
if [ -f "$notch_launcher" ] && [ ! -L "$notch_launcher" ] && grep -Fq '# NOTCH-MANAGED-LAUNCHER v1' "$notch_launcher" 2>/dev/null; then
    rm -f "$notch_launcher"
fi
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    green='\033[32m'; cyan='\033[36m'; reset='\033[0m'
else
    green=''; cyan=''; reset=''
fi
printf '\n%b✓ SHIORI installed successfully!%b\n\n栞 SHIORI\nYour thoughts. Never lost.\n\nGet started\n  shiori\n\nUseful commands\n  shiori --help\n  shiori add "My first note"\n  shiori list\n  shiori update\n' "$green" "$reset"
if [ "$fresh_install" -eq 1 ]; then
    printf '\nEnjoying SHIORI?\nGive the project a star on GitHub. It helps SHIORI grow.\nhttps://github.com/ankush-exe/shiori\n'
fi
printf '\nBuilt with care. Made for your thoughts.\n\nYour notes and database were not changed.\n'
