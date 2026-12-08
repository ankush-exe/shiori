"""Secure updates for SHIORI installations created by the official installers.

The updater deliberately never imports the database layer. Its health check uses
only ``--version`` and ``--help`` through the managed launcher.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

REPOSITORY = "ankush-exe/shiori"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=100"
LATEST_RELEASE_PAGE = f"https://github.com/{REPOSITORY}/releases"
MARKER = f"{REPOSITORY} managed-install-v1"
TIMEOUT = 20


def _safe_port(url) -> int | None:
    try:
        return url.port
    except ValueError as exc:
        raise UpdateError("release URL contains an invalid port") from exc


class _HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        parsed = urlsplit(new_url)
        if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise UpdateError("refusing a release download redirect that is not HTTPS")
        return super().redirect_request(request, fp, code, message, headers, new_url)


def _open_url(request, *, timeout: int):
    return urllib.request.build_opener(_HTTPSOnlyRedirectHandler).open(request, timeout=timeout)


class _OfficialReleaseRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow HTTPS redirects only while resolving GitHub's public latest page."""

    def redirect_request(self, request, fp, code, message, headers, new_url):
        parsed = urlsplit(new_url)
        if (parsed.scheme.lower() != "https" or parsed.hostname != "github.com"
                or _safe_port(parsed) not in (None, 443) or parsed.username or parsed.password):
            raise UpdateError("the latest-release page redirected outside the official HTTPS GitHub repository")
        return super().redirect_request(request, fp, code, message, headers, new_url)


def _open_release_page(request, *, timeout: int):
    return urllib.request.build_opener(_OfficialReleaseRedirectHandler).open(request, timeout=timeout)


class _GitHubAPIHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        parsed = urlsplit(new_url)
        if (parsed.scheme.lower() != "https" or parsed.hostname != "api.github.com"
                or _safe_port(parsed) not in (None, 443) or parsed.username or parsed.password):
            raise UpdateError("the GitHub API redirected outside its official HTTPS host")
        return super().redirect_request(request, fp, code, message, headers, new_url)


def _open_api(request, *, timeout: int):
    return urllib.request.build_opener(_GitHubAPIHostRedirectHandler).open(request, timeout=timeout)


class UpdateError(RuntimeError):
    """An update could not safely proceed."""


@dataclass(frozen=True)
class Install:
    platform: str
    root: Path
    launcher: Path
    current: Path
    active: Path
    version: str


_SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")


def _version(value: str) -> tuple[int, int, int]:
    match = _SEMVER.fullmatch(value)
    if not match:
        raise UpdateError(f"invalid stable SHIORI version: {value!r}")
    return tuple(map(int, match.groups()))


def _run_launcher(install: Install, *args: str) -> subprocess.CompletedProcess:
    command = ["cmd.exe", "/d", "/c", str(install.launcher), *args] if install.platform == "win32" else [str(install.launcher), *args]
    return subprocess.run(command, check=True, capture_output=True, text=True, timeout=TIMEOUT)


@contextmanager
def _update_lock(root: Path):
    """Serialize updates without leaving a stale lock after a crash."""
    path = root.parent / f"{root.name.lower()}.install.lock"
    if path.is_symlink():
        raise UpdateError("the updater lock path is a symlink; refusing to use it")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise UpdateError(f"could not open updater lock: {exc}") from exc
    stream = os.fdopen(fd, "r+b")
    locked = False
    try:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise UpdateError("the shared installation lock must be a regular file with one link")
        if sys.platform == "win32":
            import msvcrt
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
        yield
    except (BlockingIOError, OSError) as exc:
        if not locked:
            raise UpdateError("another SHIORI installation or update is in progress") from exc
        raise
    finally:
        if locked:
            if sys.platform == "win32":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def discover_install(*, home: Path | None = None, environ: dict[str, str] | None = None,
                     platform: str | None = None, runtime_prefix: Path | None = None,
                     package_path: Path | None = None) -> Install:
    """Identify this running package as the active official managed install."""
    home = home or Path.home()
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        local = Path(environ.get("LOCALAPPDATA", home / "AppData/Local"))
        user = Path(environ.get("USERPROFILE", home))
        root = local / "Programs" / "NOTCH"
        launcher = user / ".local" / "bin" / "shiori.cmd"
        current = root / "current.txt"
    elif platform in {"darwin", "linux"}:
        root = home / ".local" / "opt" / "notch"
        launcher = home / ".local" / "bin" / "shiori"
        current = root / "current"
    else:
        raise UpdateError(f"unsupported updater platform: {platform}")

    marker = root / ".notch-managed"
    if root.is_symlink() or marker.is_symlink() or launcher.is_symlink():
        raise UpdateError("the managed installation contains a symlink where a regular path is required")
    try:
        marker_value = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
    except (OSError, UnicodeError) as exc:
        raise UpdateError(f"could not read the managed-install marker: {exc}") from exc
    if marker_value not in {MARKER, "ankush-exe/notch managed-install-v1"}:
        raise UpdateError("this installation is not recognized as installer-managed; update it with its original installer")
    try:
        launcher_text = launcher.read_text(encoding="utf-8", errors="replace") if launcher.is_file() else ""
    except OSError as exc:
        raise UpdateError(f"could not read the managed SHIORI launcher: {exc}") from exc
    if "SHIORI-MANAGED-LAUNCHER v1" not in launcher_text:
        raise UpdateError("the managed SHIORI launcher is missing or conflicting; use the official installer to repair it")
    if platform == "win32":
        if current.is_symlink() or not current.is_file():
            raise UpdateError("the managed version pointer is missing or unsafe; use the official installer to repair it")
        try:
            name = current.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError) as exc:
            raise UpdateError("the managed version pointer cannot be read") from exc
        if not re.fullmatch(r"venv-[A-Za-z0-9.+_-]+", name):
            raise UpdateError("the managed version pointer is invalid")
        active = root / "versions" / name
        try:
            if active.resolve(strict=True) != active.absolute():
                raise UpdateError("the active Windows environment resolves outside its managed path")
        except OSError as exc:
            raise UpdateError("the active Windows environment cannot be resolved") from exc
        launcher_text = launcher_text.lower()
        if "notch_install_root=" not in launcher_text or "current.txt" not in launcher_text or "versions\\%notch_version%" not in launcher_text:
            raise UpdateError("the SHIORI launcher does not match the managed Windows layout")
        executable = active / "Scripts" / "shiori.exe"
    else:
        if not current.is_symlink():
            raise UpdateError("the managed version pointer is missing or is not a symlink")
        target = os.readlink(current)
        active = Path(target) if os.path.isabs(target) else current.parent / target
        try:
            if active.resolve().parent != root.resolve() or active.resolve() != active.absolute() or not active.name.startswith("venv-"):
                raise UpdateError("the managed version pointer targets an unexpected location")
        except OSError as exc:
            raise UpdateError("the active managed environment cannot be resolved") from exc
        if ".local/opt/notch/current/bin/shiori" not in launcher_text:
            raise UpdateError("the SHIORI launcher does not match the managed POSIX layout")
        executable = active / "bin" / "shiori"
    required_paths = (active, executable.parent, executable)
    try:
        if any(path.resolve(strict=True) != path.absolute() for path in required_paths):
            raise UpdateError("the active executable resolves outside its managed environment")
    except OSError as exc:
        raise UpdateError("the active managed environment is incomplete") from exc
    if executable.is_symlink() or not executable.is_file():
        raise UpdateError("the active managed environment is incomplete")
    runtime_prefix = Path(sys.prefix) if runtime_prefix is None else Path(runtime_prefix)
    package_path = Path(__file__).resolve().parent if package_path is None else Path(package_path)
    try:
        active_real = active.resolve(strict=True)
        if runtime_prefix.resolve(strict=True) != active_real or not package_path.resolve(strict=True).is_relative_to(active_real):
            raise UpdateError("this command is not running from the active installer-managed SHIORI environment")
    except OSError as exc:
        raise UpdateError("could not verify the running SHIORI environment") from exc
    try:
        result = _run_launcher(Install(platform, root, launcher, current, active, ""), "--version")
        match = re.fullmatch(r"shiori\s+(\S+)\s*", result.stdout)
        if not match:
            raise UpdateError("the active launcher returned an invalid version")
        _version(match.group(1))
        version = match.group(1)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"could not verify the active managed launcher: {exc}") from exc
    return Install(platform, root, launcher, current, active, version)


def _stable_release(tag: object, assets: object) -> dict[str, str]:
    match = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag if isinstance(tag, str) else "")
    if not match:
        raise UpdateError("release tag is not a stable semantic version")
    version = ".".join(match.groups())
    if not isinstance(assets, list):
        raise UpdateError("release assets are missing or malformed")
    archive = f"shiori-{version}.tar.gz"
    base = f"https://github.com/{REPOSITORY}/releases/download/{tag}/"
    mapped: dict[str, str] = {}
    for asset in assets:
        if isinstance(asset, dict) and isinstance(asset.get("name"), str) and asset["name"] in {archive, "SHA256SUMS"}:
            name = asset["name"]
            if name in mapped:
                raise UpdateError(f"release contains duplicate {name} assets")
            mapped[name] = asset.get("browser_download_url", "")
    if mapped.get(archive) != base + archive or mapped.get("SHA256SUMS") != base + "SHA256SUMS":
        raise UpdateError("release is missing required assets or uses unexpected asset URLs")
    return {"tag": tag, "version": version, "archive_name": archive,
            "archive_url": mapped[archive], "sums_url": mapped["SHA256SUMS"]}


def _release_from_page(*, page_opener: Callable) -> list[dict[str, str]]:
    """Find compatible releases through GitHub's public HTML pages.

    The repository's latest release can be a legacy NOTCH release. Enumerate
    public release tags and inspect each tag's published asset links instead
    of inventing SHIORI download URLs from the latest page redirect.
    """
    tags: list[str] = []
    prerelease_tags: set[str] = set()
    for page_number in range(1, 21):
        page_url = LATEST_RELEASE_PAGE if page_number == 1 else f"{LATEST_RELEASE_PAGE}?page={page_number}"
        request = urllib.request.Request(page_url, headers={"User-Agent": "SHIORI-Updater"})
        try:
            with page_opener(request, timeout=TIMEOUT) as response:
                status = getattr(response, "status", None)
                if status is None and hasattr(response, "getcode"):
                    status = response.getcode()
                final_url = response.geturl()
                body = response.read(4 * 1024 * 1024 + 1)
        except UpdateError:
            raise
        except (urllib.error.HTTPError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            if page_number == 1:
                raise UpdateError(f"the official GitHub releases page could not be reached: {exc}") from exc
            break
        parsed = urlsplit(final_url)
        if (status not in (None, 200) or len(body) > 4 * 1024 * 1024
                or parsed.scheme != "https" or parsed.hostname != "github.com"
                or _safe_port(parsed) not in (None, 443) or parsed.username or parsed.password
                or parsed.path != f"/{REPOSITORY}/releases"):
            if page_number == 1:
                raise UpdateError("the official GitHub releases page returned an invalid response")
            break
        try:
            html = body.decode("utf-8", "strict")
        except UnicodeError as exc:
            if page_number == 1:
                raise UpdateError("the official GitHub releases page is not valid UTF-8") from exc
            break

        # GitHub exposes published tag links in its releases listing. A tag
        # page exposes attached assets; both paths share _stable_release.
        tag_matches = list(re.finditer(rf'/{re.escape(REPOSITORY)}/releases/tag/([^"?#/]+)', html))
        for match in tag_matches:
            tag = urllib.parse.unquote(match.group(1))
            tags.append(tag)
            if re.search(r"\bpre-release\b|prerelease", html[max(0, match.start() - 1600):match.start() + 1600], re.IGNORECASE):
                prerelease_tags.add(tag)
        if not tag_matches or not re.search(rf'href=["\'][^"\']*{re.escape(REPOSITORY)}/releases\?page={page_number + 1}(?:&|["\'])', html):
            break
    tags = list(dict.fromkeys(tags))
    compatible: list[dict[str, str]] = []
    for tag in tags:
        if not re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag):
            continue
        # The public listing marks prereleases beside their tag link. They
        # can use a stable-looking tag, so the tag string alone is not enough.
        if tag in prerelease_tags:
            continue
        tag_url = f"https://github.com/{REPOSITORY}/releases/expanded_assets/{urllib.parse.quote(tag, safe='')}"
        request = urllib.request.Request(tag_url, headers={"User-Agent": "SHIORI-Updater"})
        try:
            with page_opener(request, timeout=TIMEOUT) as response:
                status = getattr(response, "status", None)
                if status is None and hasattr(response, "getcode"):
                    status = response.getcode()
                final_url = response.geturl()
                asset_body = response.read(2 * 1024 * 1024 + 1)
        except (urllib.error.HTTPError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError):
            continue
        parsed = urlsplit(final_url)
        expected_assets_path = f"/{REPOSITORY}/releases/expanded_assets/{urllib.parse.quote(tag, safe='')}"
        if (status not in (None, 200) or len(asset_body) > 2 * 1024 * 1024
                or parsed.scheme != "https" or parsed.hostname != "github.com"
                or _safe_port(parsed) not in (None, 443) or parsed.username or parsed.password
                or parsed.path != expected_assets_path or parsed.query or parsed.fragment):
            continue
        try:
            assets_html = asset_body.decode("utf-8", "strict")
        except UnicodeError:
            continue
        links = re.findall(r'href=["\']([^"\']*/releases/download/[^"\']+)["\']', assets_html)
        release_assets = []
        for link in links:
            asset_url = urllib.parse.urljoin("https://github.com", link)
            asset_path = urlsplit(asset_url).path
            prefix = f"/{REPOSITORY}/releases/download/{tag}/"
            if asset_path.startswith(prefix):
                name = urllib.parse.unquote(asset_path[len(prefix):])
                if "/" not in name:
                    release_assets.append({"name": name, "browser_download_url": asset_url})
        try:
            compatible.append(_stable_release(tag, release_assets))
        except UpdateError:
            continue
    return compatible


def _rate_limited(exc: urllib.error.HTTPError) -> bool:
    if exc.code == 429:
        return True
    if exc.code != 403:
        return False
    headers = exc.headers or {}
    if headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After"):
        return True
    try:
        body = exc.read(64 * 1024).decode("utf-8", "replace").lower()
    except OSError:
        body = ""
    return "rate limit" in body or "secondary rate" in body


def latest_release(*, opener: Callable = _open_api,
                   page_opener: Callable = _open_release_page) -> dict[str, str]:
    fallback_reason: str | None = None
    try:
        payload: list[object] = []
        page_url: str | None = RELEASES_API_URL
        page_count = 0
        while page_url is not None:
            page_count += 1
            if page_count > 10:
                raise UpdateError("GitHub release pagination exceeds the safe page limit")
            parsed_request = urlsplit(page_url)
            if (parsed_request.scheme != "https" or parsed_request.hostname != "api.github.com"
                    or _safe_port(parsed_request) not in (None, 443)
                    or parsed_request.path != f"/repos/{REPOSITORY}/releases"
                    or parsed_request.username or parsed_request.password):
                raise UpdateError("GitHub returned an unexpected release pagination URL")
            request = urllib.request.Request(page_url, headers={"Accept": "application/vnd.github+json", "User-Agent": "SHIORI-Updater"})
            with opener(request, timeout=TIMEOUT) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise UpdateError("GitHub release metadata is unexpectedly large")
                page_payload = json.loads(raw.decode("utf-8"))
                link_header = getattr(response, "headers", {}).get("Link", "")
            if not isinstance(page_payload, list):
                raise UpdateError("GitHub returned malformed release metadata")
            payload.extend(page_payload)
            next_link = re.search(r'<([^>]+)>;\s*rel="next"', link_header)
            page_url = next_link.group(1) if next_link else None
        candidates = []
        for item in payload:
            if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
                continue
            try:
                candidates.append(_stable_release(item.get("tag_name"), item.get("assets")))
            except UpdateError:
                continue
        if candidates:
            return max(candidates, key=lambda item: _version(item["version"]))
        fallback_reason = "GitHub's release list contains no compatible stable SHIORI release"
    except urllib.error.HTTPError as exc:
        if _rate_limited(exc):
            retry = (exc.headers or {}).get("Retry-After") or (exc.headers or {}).get("X-RateLimit-Reset")
            fallback_reason = f"GitHub API rate limit reached{f' (retry guidance: {retry})' if retry else ''}"
        elif exc.code == 404:
            fallback_reason = "GitHub's release list endpoint is unavailable (HTTP 404)"
        elif exc.code >= 500:
            fallback_reason = f"GitHub API is unavailable (HTTP {exc.code})"
        else:
            raise UpdateError(f"GitHub release lookup failed (HTTP {exc.code})") from exc
    except UpdateError as exc:
        fallback_reason = str(exc)
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLError):
            raise UpdateError(f"GitHub release lookup failed TLS verification: {reason}") from exc
        fallback_reason = f"GitHub API is unavailable: {exc}"
    except (UnicodeError, json.JSONDecodeError) as exc:
        fallback_reason = f"GitHub returned invalid release metadata: {exc}"
    try:
        candidates = _release_from_page(page_opener=page_opener)
        if candidates:
            return max(candidates, key=lambda item: _version(item["version"]))
        raise UpdateError("no compatible stable SHIORI release was found")
    except UpdateError as fallback_error:
        raise UpdateError(f"{fallback_reason}; official latest-release fallback failed: {fallback_error}") from fallback_error


def _download(url: str, destination: Path, *, opener: Callable = _open_url) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "SHIORI-Updater"})
    try:
        total = 0
        with opener(request, timeout=TIMEOUT) as response, destination.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > 128 * 1024 * 1024:
                    raise UpdateError("download exceeds the 128 MiB safety limit")
                output.write(chunk)
    except UpdateError:
        destination.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        destination.unlink(missing_ok=True)
        raise UpdateError(f"download failed: {exc}") from exc
    if not destination.is_file() or destination.stat().st_size == 0:
        raise UpdateError("download was interrupted or returned an empty file")


def validate_archive(archive: Path, sums: Path, version: str) -> None:
    name = f"shiori-{version}.tar.gz"
    try:
        lines = sums.read_text(encoding="utf-8").splitlines()
        matches = [m.group(1).lower() for line in lines
                   if (m := re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?" + re.escape(name), line.strip()))]
        if len(matches) != 1:
            raise UpdateError("SHA256SUMS must contain exactly one checksum for the archive")
        hasher = hashlib.sha256()
        with archive.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
        digest = hasher.hexdigest()
        if digest != matches[0]:
            raise UpdateError("source archive SHA-256 does not match SHA256SUMS")
        root = f"shiori-{version}"
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            if len(members) > 10000 or sum(member.size for member in members) > 256 * 1024 * 1024:
                raise UpdateError("source archive exceeds safe size or entry limits")
            names: set[str] = set()
            file_names: set[str] = set()
            for member in members:
                path = PurePosixPath(member.name)
                normalized = path.as_posix().rstrip("/")
                if ("\\" in member.name or path.is_absolute() or ".." in path.parts
                        or "." in path.parts or not path.parts or path.parts[0] != root
                        or member.name.rstrip("/") != normalized or normalized in names):
                    raise UpdateError("source archive contains an unexpected or duplicate path")
                if any("/".join(path.parts[:index]) in file_names for index in range(1, len(path.parts))):
                    raise UpdateError("source archive contains conflicting file paths")
                names.add(normalized)
                if not (member.isfile() or member.isdir()):
                    raise UpdateError("source archive contains a link or special entry")
                if member.isfile():
                    if any(existing.startswith(normalized + "/") for existing in names):
                        raise UpdateError("source archive contains conflicting file paths")
                    file_names.add(normalized)
            files = {member.name: member for member in members if member.isfile()}
            init_name, project_name = f"{root}/shiori/__init__.py", f"{root}/pyproject.toml"
            if init_name not in files or project_name not in files:
                raise UpdateError("source archive does not contain the SHIORI Python project")
            init = tar.extractfile(files[init_name])
            project = tar.extractfile(files[project_name])
            if init is None or project is None:
                raise UpdateError("source archive is incomplete")
            init_text = init.read().decode("utf-8")
            import tomllib
            metadata = tomllib.loads(project.read().decode("utf-8"))
            version_match = re.search(r"^__version__\s*=\s*['\"]([^'\"]+)['\"]", init_text, re.MULTILINE)
            if not version_match or version_match.group(1) != version:
                raise UpdateError("source package version does not match the release tag")
            project_data = metadata.get("project", {})
            if project_data.get("name") != "shiori":
                raise UpdateError("source archive package identity is not SHIORI")
            if project_data.get("requires-python") != ">=3.11":
                raise UpdateError("source archive Python requirement differs from the installer requirement")
            if project_data.get("dependencies") != ["textual>=0.58,<2", "typer>=0.15,<0.16"]:
                raise UpdateError("source archive declares unexpected runtime dependencies")
            if project_data.get("scripts") != {"shiori": "shiori.main:main"}:
                raise UpdateError("source archive declares an unexpected command entry point")
            if project_data.get("dynamic") != ["version"]:
                raise UpdateError("source archive version metadata is not configured as expected")
            build_system = metadata.get("build-system", {})
            if build_system.get("build-backend") != "setuptools.build_meta" or build_system.get("requires") != ["setuptools==80.9.0"]:
                raise UpdateError("source archive uses an unrecognized Python build backend")
            if f"{root}/setup.py" in files:
                raise UpdateError("source archive contains an executable setup.py")
    except UpdateError:
        raise
    except (OSError, EOFError, tarfile.TarError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise UpdateError(f"release archive validation failed: {exc}") from exc


def _write_pointer(install: Install, target_name: str, temp: Path) -> None:
    if install.platform == "win32":
        temp.write_text(target_name + "\n", encoding="ascii")
    else:
        temp.unlink(missing_ok=True)
        temp.symlink_to(install.root / target_name)


def _activate(install: Install, target_name: str, run_id: str) -> None:
    temp = install.current.with_name(f".{install.current.name}.{run_id}.tmp")
    _write_pointer(install, target_name, temp)
    os.replace(temp, install.current)


def perform_update(install: Install, release: dict[str, str], *, opener: Callable = _open_url,
                   work_dir: Path | None = None, python: str | None = None) -> None:
    with _update_lock(install.root):
        _perform_update_locked(install, release, opener=opener, work_dir=work_dir, python=python)


def _perform_update_locked(install: Install, release: dict[str, str], *, opener: Callable,
                           work_dir: Path | None, python: str | None) -> None:
    version = release["version"]
    _version(version)
    if _version(version) <= _version(install.version):
        raise UpdateError("refusing to install the same or an older SHIORI version")
    run_id = secrets.token_hex(6)
    stage_root = install.root if install.platform == "darwin" or install.platform == "linux" else install.root / "versions"
    stage_root.mkdir(parents=True, exist_ok=True)
    env_path = stage_root / f"venv-{version}-{run_id}"
    previous_target = os.readlink(install.current) if install.platform != "win32" else install.current.read_text(encoding="ascii")
    if install.platform == "win32":
        if previous_target.strip() != install.active.name:
            raise UpdateError("the active installation changed during update discovery; rerun the update")
    elif Path(previous_target).resolve() != install.active.resolve():
        raise UpdateError("the active installation changed during update discovery; rerun the update")
    current_version = _run_launcher(install, "--version").stdout.strip()
    if current_version != f"shiori {install.version}":
        raise UpdateError("the active launcher version changed during update discovery; rerun the update")
    temp_obj = tempfile.TemporaryDirectory(prefix="shiori-update-", dir=work_dir)
    with temp_obj as temporary:
        temp = Path(temporary)
        archive = temp / release["archive_name"]
        sums = temp / "SHA256SUMS"
        _download(release["archive_url"], archive, opener=opener)
        _download(release["sums_url"], sums, opener=opener)
        validate_archive(archive, sums, version)
        try:
            subprocess.run([python or sys.executable, "-m", "venv", str(env_path)], check=True, timeout=180)
            py = env_path / ("Scripts/python.exe" if install.platform == "win32" else "bin/python")
            subprocess.run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", str(archive)],
                           check=True, timeout=600, capture_output=True, text=True)
            executable = env_path / ("Scripts/shiori.exe" if install.platform == "win32" else "bin/shiori")
            subprocess.run([str(py), "-c", "import sqlite3, shiori; assert shiori.__version__ == " + repr(version) + "; c=sqlite3.connect(':memory:'); c.execute('CREATE VIRTUAL TABLE temp.x USING fts5(v)'); c.close()"],
                           check=True, timeout=TIMEOUT, capture_output=True, text=True)
            subprocess.run([str(executable), "--version"], check=True, timeout=TIMEOUT, capture_output=True, text=True)
            subprocess.run([str(executable), "--help"], check=True, timeout=TIMEOUT, capture_output=True, text=True)
        except (OSError, subprocess.SubprocessError) as exc:
            raise UpdateError(f"staged environment validation failed: {exc}") from exc
        active_now = os.readlink(install.current) if install.platform != "win32" else install.current.read_text(encoding="ascii")
        if active_now != previous_target:
            raise UpdateError("the active version pointer changed while staging; no activation was attempted")
        try:
            _activate(install, env_path.name if install.platform == "win32" else str(env_path), run_id)
            version_result = _run_launcher(install, "--version")
            if version_result.stdout.strip() != f"shiori {version}":
                raise UpdateError("new launcher did not report the expected SHIORI version")
            _run_launcher(install, "--help")
        except BaseException as exc:
            rollback_error = None
            try:
                if install.platform == "win32":
                    temp_pointer = install.current.with_name(f".{install.current.name}.{run_id}.rollback")
                    temp_pointer.write_text(previous_target, encoding="ascii")
                    os.replace(temp_pointer, install.current)
                else:
                    temp_link = install.current.with_name(f".{install.current.name}.{run_id}.rollback")
                    temp_link.unlink(missing_ok=True)
                    temp_link.symlink_to(previous_target)
                    os.replace(temp_link, install.current)
                restored = _run_launcher(install, "--version")
                if restored.stdout.strip() != f"shiori {install.version}":
                    raise UpdateError("restored launcher did not report the previous version")
            except Exception as rollback_exc:
                rollback_error = rollback_exc
            detail = f"activation failed: {exc}"
            detail += "; previous version restored and verified" if rollback_error is None else f"; rollback could not be verified: {rollback_error}"
            raise UpdateError(detail) from exc


def run_update(*, check: bool = False, yes: bool = False,
               confirm: Callable[[str], bool] | None = None) -> str:
    install = discover_install()
    release = latest_release()
    latest = _version(release["version"])
    current = _version(install.version)
    if latest == current:
        return f"SHIORI {install.version} is up to date."
    if latest < current:
        return f"Installed SHIORI {install.version} is newer than the latest stable release {release['version']}; no downgrade was performed."
    if check:
        return f"SHIORI {release['version']} is available (installed: {install.version})."
    if not yes and (confirm is None or not confirm(f"Update SHIORI {install.version} to {release['version']}?")):
        return "Update cancelled."
    perform_update(install, release)
    return f"SHIORI updated to {release['version']}."
