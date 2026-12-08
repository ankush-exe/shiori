from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from shiori import updater


def release(version="1.2.3", *, draft=False, prerelease=False, assets=None):
    base = f"https://github.com/{updater.REPOSITORY}/releases/download/v{version}/"
    archive = f"shiori-{version}.tar.gz"
    return {"tag_name": f"v{version}", "draft": draft, "prerelease": prerelease,
            "assets": assets if assets is not None else [{"name": archive, "browser_download_url": base + archive},
                                                          {"name": "SHA256SUMS", "browser_download_url": base + "SHA256SUMS"}]}


class Response:
    def __init__(self, body): self.body = body
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, size=-1):
        if size < 0:
            body, self.body = self.body, b""
            return body
        body, self.body = self.body[:size], self.body[size:]
        return body


class HeaderResponse(Response):
    def __init__(self, body, headers):
        super().__init__(body)
        self.headers = headers


class PageResponse(Response):
    status = 200
    def __init__(self, url, body=b""):
        super().__init__(body)
        self.url = url
    def geturl(self): return self.url


def test_semantic_versions_and_malformed_values():
    assert updater._version("0.10.0") > updater._version("0.9.9")
    with pytest.raises(updater.UpdateError): updater._version("v1.2.3")
    with pytest.raises(updater.UpdateError): updater._version("1.2.3-rc.1")


def test_release_metadata_validation_and_api_errors():
    assert updater.latest_release(opener=lambda *a, **k: Response(json.dumps([release()]).encode()))["version"] == "1.2.3"
    for payload in (release(draft=True), release(prerelease=True)):
        with pytest.raises(updater.UpdateError, match="no compatible"):
            updater.latest_release(opener=lambda *a, **k: Response(json.dumps([payload]).encode()),
                                   page_opener=_fallback_opener([]))
    malformed = release(assets=[])
    with pytest.raises(updater.UpdateError, match="no compatible"):
        updater.latest_release(opener=lambda *a, **k: Response(json.dumps([malformed]).encode()),
                               page_opener=_fallback_opener([]))
    def limited(*a, **k):
        raise urllib.error.HTTPError("url", 403, "limited", {"X-RateLimit-Remaining": "0", "Retry-After": "60"}, None)
    assert updater.latest_release(opener=limited, page_opener=_fallback_opener(["v1.2.3"]))["version"] == "1.2.3"
    body_limited = urllib.error.HTTPError("url", 403, "forbidden", {}, io.BytesIO(b"API rate limit exceeded"))
    assert updater.latest_release(opener=lambda *a, **k: (_ for _ in ()).throw(body_limited),
                                 page_opener=_fallback_opener(["v1.2.3"]))["version"] == "1.2.3"
    def limited_429(*a, **k): raise urllib.error.HTTPError("url", 429, "limited", {}, None)
    assert updater.latest_release(opener=limited_429, page_opener=_fallback_opener(["1.2.3"]))["tag"] == "1.2.3"
    def unrelated_403(*a, **k): raise urllib.error.HTTPError("url", 403, "forbidden", {}, None)
    with pytest.raises(updater.UpdateError, match="HTTP 403"):
        updater.latest_release(opener=unrelated_403)
    def network_failure(*a, **k): raise urllib.error.URLError("offline")
    assert updater.latest_release(opener=network_failure, page_opener=_fallback_opener(["v1.2.3"]))["version"] == "1.2.3"
    with pytest.raises(updater.UpdateError, match="fallback failed"):
        updater.latest_release(opener=limited_429, page_opener=lambda *a, **k: (_ for _ in ()).throw(
            urllib.error.URLError("offline")))
    for url in ("https://github.com/other/repo/releases/tag/v1.2.3",
                "https://github.com/ankush-exe/shiori/releases/v1.2.3",
                "https://github.com:99999/ankush-exe/shiori/releases"):
        with pytest.raises(updater.UpdateError):
            updater.latest_release(opener=limited_429, page_opener=lambda *a, u=url, **k: PageResponse(u))
    assert updater.latest_release(opener=lambda *a, **k: Response(b"{"),
                                  page_opener=_fallback_opener(["v1.2.3"]))["version"] == "1.2.3"


def _fallback_opener(tags, *, notch_tags=(), prerelease_tags=()):
    listing = "".join(
        f'<div><a href="/{updater.REPOSITORY}/releases/tag/{tag}">{tag}</a>'
        f'{"<span>Pre-release</span>" if tag in prerelease_tags else ""}</div>' for tag in tags)
    def open_page(request, **kwargs):
        url = request.full_url
        if url == updater.LATEST_RELEASE_PAGE:
            return PageResponse(url, listing.encode())
        match = re.search(r"/releases/expanded_assets/(.+)$", url)
        if match:
            tag = urllib.parse.unquote(match.group(1))
            version = tag.removeprefix("v")
            base = f"/{updater.REPOSITORY}/releases/download/{tag}/"
            archive = f"notch-{version}.tar.gz" if tag in notch_tags else f"shiori-{version}.tar.gz"
            body = (f'<a href="{base}{archive}">archive</a>'
                    f'<a href="{base}SHA256SUMS">checksums</a>').encode()
            return PageResponse(url, body)
        raise AssertionError(f"unexpected fallback request: {url}")
    return open_page


def test_release_selection_skips_legacy_and_incompatible_releases():
    versions = [release("0.2.0", assets=[
        {"name": "notch-0.2.0.tar.gz", "browser_download_url": "https://example.invalid/notch"},
        {"name": "SHA256SUMS", "browser_download_url": "https://example.invalid/sums"}]),
        release("1.4.0"), release("1.9.0", assets=[{"name": "shiori-1.9.0.tar.gz"}]),
        release("1.8.0", assets=[{"name": "shiori-1.8.0.tar.gz",
                                  "browser_download_url": f"https://github.com/{updater.REPOSITORY}/releases/download/v1.8.0/shiori-1.8.0.tar.gz"}])]
    selected = updater.latest_release(opener=lambda *a, **k: Response(json.dumps(versions).encode()))
    assert selected["version"] == "1.4.0"


def test_api_release_pages_are_combined_before_selecting_highest_version():
    def open_api(request, **kwargs):
        if "page=2" in request.full_url:
            return HeaderResponse(json.dumps([release("2.0.0")]).encode(), {})
        return HeaderResponse(json.dumps([release("1.9.0")]).encode(),
                              {"Link": f'<{updater.RELEASES_API_URL}&page=2>; rel="next"'})
    assert updater.latest_release(opener=open_api)["version"] == "2.0.0"


@pytest.mark.parametrize("assets", [
    [{"name": "SHA256SUMS", "browser_download_url": f"https://github.com/{updater.REPOSITORY}/releases/download/v1.9.0/SHA256SUMS"}],
    [{"name": "shiori-1.9.0.tar.gz", "browser_download_url": f"https://github.com/{updater.REPOSITORY}/releases/download/v1.9.0/shiori-1.9.0.tar.gz"}],
])
def test_newer_release_missing_archive_or_checksum_is_skipped(assets):
    payload = [release("1.8.0"), release("1.9.0", assets=assets)]
    assert updater.latest_release(opener=lambda *a, **k: Response(json.dumps(payload).encode()))["version"] == "1.8.0"


def test_release_selection_ignores_drafts_prereleases_and_malformed_tags():
    payload = [release("2.0.0", draft=True), release("2.1.0", prerelease=True),
               {**release(), "tag_name": "v2.2.0-rc.1"}, release("1.7.0")]
    assert updater.latest_release(opener=lambda *a, **k: Response(json.dumps(payload).encode()))["version"] == "1.7.0"


def test_rate_limit_fallback_skips_notch_and_selects_highest_shiori():
    def limited(*args, **kwargs):
        raise urllib.error.HTTPError("url", 429, "limited", {}, None)
    fallback = _fallback_opener(["v0.2.0", "v1.3.0", "v1.9.0"], notch_tags=("v0.2.0",))
    assert updater.latest_release(opener=limited, page_opener=fallback)["version"] == "1.9.0"


def test_fallback_ignores_prerelease_and_errors_when_no_compatible_release():
    def limited(*args, **kwargs):
        raise urllib.error.HTTPError("url", 429, "limited", {}, None)
    fallback = _fallback_opener(["v2.0.0", "v1.5.0"], notch_tags=("v2.0.0",), prerelease_tags=("v1.5.0",))
    with pytest.raises(updater.UpdateError, match="no compatible stable SHIORI"):
        updater.latest_release(opener=limited, page_opener=fallback)


def test_network_failure_keeps_existing_installation_untouched(tmp_path, monkeypatch):
    install = updater.Install("linux", tmp_path / "root", tmp_path / "launcher", tmp_path / "current",
                              tmp_path / "venv-1.0.0", "1.0.0")
    marker = tmp_path / "current"
    marker.write_text("existing pointer")
    monkeypatch.setattr(updater, "discover_install", lambda: install)
    def offline(*args, **kwargs):
        raise urllib.error.URLError("offline")
    latest_release = updater.latest_release
    monkeypatch.setattr(updater, "latest_release", lambda: latest_release(opener=offline, page_opener=offline))
    with pytest.raises(updater.UpdateError, match="GitHub API is unavailable"):
        updater.run_update()
    assert marker.read_text() == "existing pointer"


def test_malformed_checksum_manifest_is_rejected(tmp_path):
    archive = tmp_path / "archive.tar.gz"
    sums = tmp_path / "SHA256SUMS"
    archive.write_bytes(b"anything")
    sums.write_text("not-a-checksum  shiori-1.2.3.tar.gz\n")
    with pytest.raises(updater.UpdateError, match="exactly one checksum"):
        updater.validate_archive(archive, sums, "1.2.3")


def test_redirect_handler_rejects_tls_downgrade_and_credentials():
    handler = updater._HTTPSOnlyRedirectHandler()
    request = updater.urllib.request.Request("https://github.com/release")
    with pytest.raises(updater.UpdateError, match="not HTTPS"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.invalid/file")
    with pytest.raises(updater.UpdateError, match="not HTTPS"):
        handler.redirect_request(request, None, 302, "Found", {}, "https://user:pass@example.invalid/file")


def test_release_fallback_redirect_handler_is_limited_to_official_github_host():
    handler = updater._OfficialReleaseRedirectHandler()
    request = updater.urllib.request.Request(updater.LATEST_RELEASE_PAGE)
    for target in ("http://github.com/ankush-exe/shiori/releases/tag/v1.2.3",
                   "https://github.com.evil.example/ankush-exe/shiori/releases/tag/v1.2.3",
                   "https://user@github.com/ankush-exe/shiori/releases/tag/v1.2.3"):
        with pytest.raises(updater.UpdateError):
            handler.redirect_request(request, None, 302, "Found", {}, target)


def test_installer_release_discovery_fallback_contracts():
    root = Path(__file__).parents[1]
    shell = (root / "install.sh").read_text(encoding="utf-8")
    powershell = (root / "install.ps1").read_text(encoding="utf-8")
    for source in (shell, powershell):
        assert "per_page=100" in source
        assert "releases/tag/" in source
        assert "rate limit" in source.lower()
        assert "retry-after" in source.lower()
        assert "secondary rate" in source
        assert "https" in source.lower()
        assert "shiori-" in source and "SHA256SUMS" in source
        assert "releases/expanded_assets/" in source
        assert "no compatible stable SHIORI release" in source
    assert "/releases/latest" not in shell
    assert "/releases/latest" not in powershell
    assert _installer_discovery_sources()["POSIX"] == _installer_discovery_sources()["PowerShell"]


def _installer_discovery_sources():
    root = Path(__file__).parents[1]
    shell = (root / "install.sh").read_text(encoding="utf-8")
    shell_marker = 'if ! "$python_bin" - "$repository" "$release_json" <<\'PY\'\n'
    shell_start = shell.index(shell_marker) + len(shell_marker)
    shell_code = shell[shell_start:shell.index("\nPY\nthen", shell_start)]
    powershell = (root / "install.ps1").read_text(encoding="utf-8")
    ps_start = powershell.index("@'\n", powershell.index("$DiscoveryPath =")) + 3
    ps_code = powershell[ps_start:powershell.index("\n'@ | Set-Content -LiteralPath $DiscoveryPath -Encoding UTF8", ps_start)]
    return {"POSIX": shell_code, "PowerShell": ps_code}


class InstallerResponse(Response):
    def __init__(self, url, body, headers=None):
        super().__init__(body)
        self.url = url
        self.headers = headers or {}
    def geturl(self): return self.url
    def getcode(self): return 200


def _installer_api_release(version, *, tag=None, archive=True, sums=True, draft=False, prerelease=False):
    tag = tag or f"v{version}"
    base = f"https://github.com/{updater.REPOSITORY}/releases/download/{tag}/"
    assets = []
    if archive:
        assets.append({"name": f"shiori-{version}.tar.gz", "browser_download_url": base + f"shiori-{version}.tar.gz"})
    if sums:
        assets.append({"name": "SHA256SUMS", "browser_download_url": base + "SHA256SUMS"})
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": assets}


def _run_installer_discovery(code, platform, tmp_path, monkeypatch, *, api_records=None,
                             rate_limited=False, html_releases=None, network_failure=False):
    output = tmp_path / f"{platform}-release.json"
    class FakeOpener:
        def open(self, request, timeout):
            url = request.full_url
            if url.startswith("https://api.github.com/"):
                if network_failure:
                    raise urllib.error.URLError("offline")
                if rate_limited:
                    raise urllib.error.HTTPError(url, 429, "limited", {}, io.BytesIO(b"API rate limit exceeded"))
                return InstallerResponse(url, json.dumps(api_records or []).encode())
            if url.startswith(f"https://github.com/{updater.REPOSITORY}/releases"):
                if network_failure:
                    raise urllib.error.URLError("offline")
                if "/expanded_assets/" in url:
                    tag = urllib.parse.unquote(url.rsplit("/", 1)[-1])
                    records = html_releases or []
                    record = next((item for item in records if item["tag_name"] == tag), None)
                    if record is None:
                        raise urllib.error.HTTPError(url, 404, "not found", {}, None)
                    assets_html = "".join(
                        f'<a href="{asset["browser_download_url"]}">{asset["name"]}</a>'
                        for asset in record["assets"])
                    return InstallerResponse(url, assets_html.encode())
                records = html_releases or []
                links = "".join(
                    f'<div><a href="/{updater.REPOSITORY}/releases/tag/{item["tag_name"]}">{item["tag_name"]}</a>'
                    f'{"<span>Pre-release</span>" if item.get("prerelease") else ""}</div>'
                    for item in records)
                return InstallerResponse(url, links.encode())
            raise AssertionError(f"unexpected installer discovery request: {url}")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: FakeOpener())
    argv = ["discover_release.py", updater.REPOSITORY]
    if platform == "PowerShell":
        argv.extend([f"https://api.github.com/repos/{updater.REPOSITORY}/releases",
                     f"https://github.com/{updater.REPOSITORY}/releases"])
    argv.append(str(output))
    monkeypatch.setattr(sys, "argv", argv)
    exec(compile(code, f"{platform} installer release discovery", "exec"), {"__name__": "__main__"})
    return json.loads(output.read_text(encoding="utf-8"))


@pytest.mark.parametrize("platform,code", list(_installer_discovery_sources().items()))
def test_installers_select_shiori_from_legacy_notch_release_history(platform, code, tmp_path, monkeypatch):
    notch = {"tag_name": "v0.2.0", "draft": False, "prerelease": False,
             "assets": [{"name": "notch-0.2.0.tar.gz", "browser_download_url": "https://example.invalid/notch"}]}
    records = [notch, _installer_api_release("0.6.0", archive=False, sums=True),
               _installer_api_release("0.5.0", archive=True, sums=False),
               _installer_api_release("0.4.1"), _installer_api_release("0.4.0"),
               _installer_api_release("0.9.0", draft=True), _installer_api_release("0.8.0", prerelease=True),
               _installer_api_release("0.7.0", tag="v0.7.0-rc.1")]
    selected = _run_installer_discovery(code, platform, tmp_path, monkeypatch, api_records=records)
    assert selected["tag_name"] == "v0.4.1"
    assert {asset["name"] for asset in selected["assets"]} == {"shiori-0.4.1.tar.gz", "SHA256SUMS"}


@pytest.mark.parametrize("platform,code", list(_installer_discovery_sources().items()))
def test_installers_rate_limit_fallback_skips_notch_and_selects_shiori(platform, code, tmp_path, monkeypatch):
    notch = {"tag_name": "v0.2.0", "draft": False, "prerelease": False,
             "assets": [{"name": "notch-0.2.0.tar.gz", "browser_download_url": "https://github.com/ankush-exe/shiori/releases/download/v0.2.0/notch-0.2.0.tar.gz"}]}
    releases = [notch, _installer_api_release("0.5.0", archive=True, sums=False),
                _installer_api_release("0.4.1"), _installer_api_release("0.4.0")]
    selected = _run_installer_discovery(code, platform, tmp_path, monkeypatch, rate_limited=True,
                                        html_releases=releases)
    assert selected["tag_name"] == "v0.4.1"


@pytest.mark.parametrize("platform,code", list(_installer_discovery_sources().items()))
def test_installers_fail_safely_without_compatible_release(platform, code, tmp_path, monkeypatch):
    output = tmp_path / f"{platform}-release.json"
    output.write_text("preserve-me", encoding="utf-8")
    notch = {"tag_name": "v0.2.0", "draft": False, "prerelease": False,
             "assets": [{"name": "notch-0.2.0.tar.gz", "browser_download_url": "https://example.invalid/notch"}]}
    with pytest.raises(SystemExit, match="no compatible stable SHIORI"):
        _run_installer_discovery(code, platform, tmp_path, monkeypatch,
                                 api_records=[notch], rate_limited=True, html_releases=[notch])
    assert output.read_text(encoding="utf-8") == "preserve-me"


@pytest.mark.parametrize("platform,code", list(_installer_discovery_sources().items()))
def test_installers_do_not_replace_state_when_both_discovery_paths_fail(platform, code, tmp_path, monkeypatch):
    output = tmp_path / f"{platform}-release.json"
    output.write_text("existing release state", encoding="utf-8")
    with pytest.raises(SystemExit, match="release fallback failed"):
        _run_installer_discovery(code, platform, tmp_path, monkeypatch, network_failure=True)
    assert output.read_text(encoding="utf-8") == "existing release state"


def managed_posix(tmp_path: Path, version="0.9.0"):
    root = tmp_path / ".local/opt/notch"
    env = root / f"venv-{version}-old"
    (env / "bin").mkdir(parents=True)
    launcher = tmp_path / ".local/bin/shiori"
    launcher.parent.mkdir(parents=True)
    launcher.write_text('#!/bin/sh\n# SHIORI-MANAGED-LAUNCHER v1\nexec "$HOME/.local/opt/notch/current/bin/shiori" "$@"\n')
    (root / ".notch-managed").write_text(updater.MARKER)
    (env / "bin/shiori").write_text("")
    (env / "site-packages/shiori").mkdir(parents=True)
    current = root / "current"
    current.symlink_to(env)
    install = updater.Install("linux", root, launcher, current, env, version)
    return install


def managed_windows(tmp_path: Path, version="0.9.0"):
    root = tmp_path / "local/Programs/NOTCH"
    env = root / "versions" / f"venv-{version}-old"
    (env / "Scripts").mkdir(parents=True)
    (env / "Scripts/shiori.exe").write_bytes(b"launcher")
    package = env / "Lib/site-packages/shiori"
    package.mkdir(parents=True)
    (root / ".notch-managed").write_text(updater.MARKER)
    current = root / "current.txt"
    current.write_text(env.name + "\n", encoding="ascii")
    home = tmp_path / "user"
    launcher = home / ".local/bin/shiori.cmd"
    launcher.parent.mkdir(parents=True)
    launcher.write_text(
        "rem SHIORI-MANAGED-LAUNCHER v1\n"
        "set NOTCH_INSTALL_ROOT=%LOCALAPPDATA%\\Programs\\NOTCH\n"
        "current.txt\nversions\\%NOTCH_VERSION%\n"
    )
    install = updater.Install("win32", root, launcher, current, env, version)
    environ = {"LOCALAPPDATA": str(tmp_path / "local"), "USERPROFILE": str(home)}
    return install, home, environ, package


def managed_current_platform(tmp_path: Path, version="0.9.0"):
    if sys.platform == "win32":
        return managed_windows(tmp_path, version)
    install = managed_posix(tmp_path, version)
    return install, tmp_path, {}, install.active / "site-packages/shiori"


def test_install_state_requires_valid_marker_pointer_and_launcher(tmp_path, monkeypatch):
    install, home, environ, package = managed_current_platform(tmp_path)
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    detected = updater.discover_install(home=home, environ=environ, platform=install.platform,
                                        runtime_prefix=install.active, package_path=package)
    assert detected.version == "0.9.0"
    assert not list(tmp_path.rglob("*.db"))
    (install.root / ".notch-managed").write_text("unknown")
    with pytest.raises(updater.UpdateError, match="not recognized"):
        updater.discover_install(home=home, environ=environ, platform=install.platform,
                                 runtime_prefix=install.active, package_path=package)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX relative symlink targets are tested on POSIX runners")
def test_posix_relative_pointer_resolves_against_install_root(tmp_path, monkeypatch):
    install = managed_posix(tmp_path)
    install.current.unlink()
    install.current.symlink_to(install.active.name)
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    detected = updater.discover_install(home=tmp_path, environ={}, platform="linux", runtime_prefix=install.active,
                                        package_path=install.active / "site-packages/shiori")
    assert detected.active == install.active


def test_discovery_rejects_another_python_install_even_if_managed_install_exists(tmp_path, monkeypatch):
    install, home, environ, package = managed_current_platform(tmp_path)
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    with pytest.raises(updater.UpdateError, match="not running from"):
        updater.discover_install(home=home, environ=environ, platform=install.platform, runtime_prefix=tmp_path,
                                 package_path=tmp_path / "site-packages/shiori")


@pytest.mark.parametrize("broken", ["missing-pointer", "invalid-pointer", "missing-launcher", "conflicting-launcher"])
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink layout is tested on POSIX runners")
def test_incomplete_or_conflicting_posix_install_is_rejected(tmp_path, monkeypatch, broken):
    install = managed_posix(tmp_path)
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    if broken == "missing-pointer":
        install.current.unlink()
    elif broken == "invalid-pointer":
        install.current.unlink()
        install.current.symlink_to(tmp_path / "elsewhere")
    elif broken == "missing-launcher":
        install.launcher.unlink()
    else:
        install.launcher.write_text("#!/bin/sh\necho unrelated\n")
    with pytest.raises(updater.UpdateError):
        updater.discover_install(home=tmp_path, environ={}, platform="linux", runtime_prefix=install.active,
                                 package_path=install.active / "site-packages/shiori")


@pytest.mark.parametrize("broken", ["missing-pointer", "invalid-pointer", "missing-launcher", "conflicting-launcher"])
@pytest.mark.skipif(sys.platform != "win32", reason="Windows pointer and launcher layout is tested on Windows runners")
def test_incomplete_or_conflicting_windows_install_is_rejected(tmp_path, monkeypatch, broken):
    install, home, environ, package = managed_windows(tmp_path)
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    if broken == "missing-pointer":
        install.current.unlink()
    elif broken == "invalid-pointer":
        install.current.write_text("../../outside\n", encoding="ascii")
    elif broken == "missing-launcher":
        install.launcher.unlink()
    else:
        install.launcher.write_text("rem unrelated launcher\n")
    with pytest.raises(updater.UpdateError):
        updater.discover_install(home=home, environ=environ, platform="win32", runtime_prefix=install.active,
                                 package_path=package)


def test_windows_managed_layout_detection(tmp_path, monkeypatch):
    root = tmp_path / "local/Programs/NOTCH"
    env = root / "versions/venv-0.9.0-old"
    (env / "Scripts").mkdir(parents=True)
    (env / "Scripts/shiori.exe").write_bytes(b"launcher")
    (env / "site-packages/shiori").mkdir(parents=True)
    (root / ".notch-managed").parent.mkdir(parents=True, exist_ok=True)
    (root / ".notch-managed").write_text(updater.MARKER)
    (root / "current.txt").write_text("venv-0.9.0-old\n")
    home = tmp_path / "user"
    launcher = home / ".local/bin/shiori.cmd"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("rem SHIORI-MANAGED-LAUNCHER v1\nset NOTCH_INSTALL_ROOT=%LOCALAPPDATA%\\Programs\\NOTCH\ncurrent.txt\nversions\\%NOTCH_VERSION%\n")
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    found = updater.discover_install(home=home, environ={"LOCALAPPDATA": str(tmp_path / "local"), "USERPROFILE": str(home)}, platform="win32",
                                     runtime_prefix=env, package_path=env / "site-packages/shiori")
    assert found.platform == "win32" and found.active == env and found.version == "0.9.0"


def test_windows_discovery_rejects_junction_like_environment_alias(tmp_path, monkeypatch):
    root = tmp_path / "local/Programs/NOTCH"
    old = root / "versions/venv-0.9.0-old"
    (old / "Scripts").mkdir(parents=True)
    (old / "Scripts/shiori.exe").write_bytes(b"launcher")
    alias = root / "versions/venv-0.9.0-alias"
    alias.symlink_to(old, target_is_directory=True)
    (root / ".notch-managed").write_text(updater.MARKER)
    (root / "current.txt").write_text(alias.name)
    home = tmp_path / "user"
    launcher = home / ".local/bin/shiori.cmd"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("rem SHIORI-MANAGED-LAUNCHER v1\nset NOTCH_INSTALL_ROOT=%LOCALAPPDATA%\\Programs\\NOTCH\ncurrent.txt\nversions\\%NOTCH_VERSION%\n")
    with pytest.raises(updater.UpdateError, match="resolves outside"):
        updater.discover_install(home=home, environ={"LOCALAPPDATA": str(tmp_path / "local"), "USERPROFILE": str(home)}, platform="win32",
                                 runtime_prefix=alias, package_path=alias / "site-packages/shiori")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX environment symlink layout is tested on POSIX runners")
def test_discovery_rejects_environment_symlink_alias(tmp_path, monkeypatch):
    install = managed_posix(tmp_path)
    alias = install.root / "venv-alias"
    alias.symlink_to(install.active, target_is_directory=True)
    install.current.unlink()
    install.current.symlink_to(alias)
    with pytest.raises(updater.UpdateError, match="unexpected location"):
        updater.discover_install(home=tmp_path, environ={}, platform="linux", runtime_prefix=install.active,
                                 package_path=install.active / "site-packages/shiori")


def test_update_lock_serializes_and_releases(tmp_path):
    root = tmp_path / "managed"
    root.mkdir()
    block = f"with _update_lock(Path({str(root)!r})):\n    pass"
    code = "from pathlib import Path; from shiori.updater import _update_lock; exec(" + repr(block) + ")"
    with updater._update_lock(root):
        busy = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], capture_output=True, text=True)
        assert busy.returncode != 0 and "installation or update is in progress" in busy.stderr
    released = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], capture_output=True, text=True)
    assert released.returncode == 0, released.stderr
    assert (tmp_path / "managed.install.lock").is_file()


def test_update_lock_is_released_when_holder_process_terminates(tmp_path):
    root = tmp_path / "managed"
    root.mkdir()
    ready = tmp_path / "ready"
    block = f"with _update_lock(Path({str(root)!r})):\n    Path({str(ready)!r}).write_text('locked')\n    time.sleep(60)"
    code = "from pathlib import Path; import time; from shiori.updater import _update_lock; exec(" + repr(block) + ")"
    holder = subprocess.Popen([sys.executable, "-c", code], cwd=Path(__file__).parents[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if ready.exists():
                break
            if holder.poll() is not None:
                pytest.fail("lock holder exited before acquiring the lock")
            time.sleep(0.02)
        assert ready.exists()
        holder.terminate()
        holder.wait(timeout=5)
        with updater._update_lock(root):
            pass
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)


def test_posix_installer_flock_protocol_interoperates_with_updater(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX installer lock protocol runs on macOS, Linux, and WSL")
    root = tmp_path / "managed"
    root.mkdir()
    lock_path = root.parent / "managed.install.lock"
    block = (
        f"fd = os.open({str(lock_path)!r}, os.O_CREAT | os.O_RDWR, 0o600)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "print('LOCKED', flush=True)\nsys.stdin.buffer.read()\n"
    )
    code = "import fcntl, os, sys; exec(" + repr(block) + ")"
    holder = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "LOCKED"
        with pytest.raises(updater.UpdateError, match="in progress"):
            with updater._update_lock(root):
                pass
    finally:
        if holder.stdin is not None:
            holder.stdin.close()
        holder.wait(timeout=5)
    with updater._update_lock(root):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FileStream lock interoperability requires Windows")
def test_windows_installer_file_lock_protocol_interoperates_with_updater(tmp_path):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if not powershell:
        pytest.skip("PowerShell is not installed")
    root = tmp_path / "managed"
    root.mkdir()
    lock_path = root.parent / "managed.install.lock"
    escaped = str(lock_path).replace("'", "''")
    busy_script = tmp_path / "busy.ps1"
    busy_script.write_text(
        f"$s=[IO.File]::Open('{escaped}',[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::ReadWrite); "
        "if ($s.Length -eq 0) {$s.SetLength(1)}; try {$s.Lock(0,1); $s.Unlock(0,1); exit 0} "
        "catch {exit 9} finally {$s.Dispose()}"
    )
    with updater._update_lock(root):
        busy = subprocess.run([powershell, "-NoProfile", "-File", str(busy_script)], capture_output=True, text=True)
        assert busy.returncode == 9


@pytest.mark.parametrize("kind", ["traversal", "duplicate", "symlink", "special", "bad-root"])
def test_archive_rejects_unsafe_or_conflicting_members(tmp_path, kind):
    version = "1.2.3"
    archive, sums = tmp_path / "archive.tar.gz", tmp_path / "SHA256SUMS"
    with tarfile.open(archive, "w:gz") as tar:
        members = ["shiori-1.2.3/pyproject.toml", "shiori-1.2.3/shiori/__init__.py"]
        if kind == "traversal": members.append("shiori-1.2.3/../evil")
        if kind == "duplicate": members.append(members[0])
        if kind == "bad-root": members[0] = "other/pyproject.toml"
        for name in members:
            info = tarfile.TarInfo(name)
            if kind == "symlink" and name.endswith("__init__.py"):
                info.type = tarfile.SYMTYPE
                info.linkname = "../../evil"
                tar.addfile(info)
                continue
            if kind == "special" and name.endswith("__init__.py"):
                info.type = tarfile.FIFOTYPE
                tar.addfile(info)
                continue
            body = b"[project]\nname='shiori'\n" if name.endswith("pyproject.toml") else b"__version__ = '1.2.3'\n"
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    sums.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  shiori-{version}.tar.gz\n")
    with pytest.raises(updater.UpdateError): updater.validate_archive(archive, sums, version)


def test_archive_checksum_mismatch(tmp_path):
    archive, sums = tmp_path / "a", tmp_path / "s"
    archive.write_bytes(b"not an archive")
    sums.write_text("0" * 64 + "  shiori-1.2.3.tar.gz\n")
    with pytest.raises(updater.UpdateError, match="SHA-256"):
        updater.validate_archive(archive, sums, "1.2.3")


def make_valid_archive(tmp_path, version="1.0.0"):
    archive = tmp_path / f"shiori-{version}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        contents = {
            f"shiori-{version}/shiori/__init__.py": f"__version__ = '{version}'\n".encode(),
            f"shiori-{version}/pyproject.toml": (
                "[build-system]\nrequires=['setuptools==80.9.0']\nbuild-backend='setuptools.build_meta'\n"
                "[project]\nname='shiori'\ndynamic=['version']\nrequires-python='>=3.11'\n"
                "dependencies=['textual>=0.58,<2','typer>=0.15,<0.16']\n"
                "[project.scripts]\nshiori='shiori.main:main'\n"
            ).encode(),
        }
        for name, body in contents.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
    return archive, sums


def test_valid_archive_and_package_identity_version_build_backend(tmp_path):
    archive, sums = make_valid_archive(tmp_path)
    updater.validate_archive(archive, sums, "1.0.0")
    for replacement, expected in [
        (b"name='shiori'", b"name='not-shiori'"),
        (b"__version__ = '1.0.0'", b"__version__ = '9.9.9'"),
        (b"build-backend='setuptools.build_meta'", b"build-backend='untrusted.backend'"),
        (b"setuptools==80.9.0", b"setuptools==80.8.0"),
    ]:
        changed = tmp_path / "changed.tar.gz"
        with tarfile.open(archive, "r:gz") as source, tarfile.open(changed, "w:gz") as target:
            for member in source.getmembers():
                data = source.extractfile(member).read() if member.isfile() else None
                if data and replacement in data:
                    data = data.replace(replacement, expected)
                    member.size = len(data)
                target.addfile(member, io.BytesIO(data) if data is not None else None)
        changed_sums = tmp_path / "changed.SHA256SUMS"
        changed_sums.write_text(f"{hashlib.sha256(changed.read_bytes()).hexdigest()}  shiori-1.0.0.tar.gz\n")
        os.replace(changed, archive)
        with pytest.raises(updater.UpdateError): updater.validate_archive(tmp_path / "shiori-1.0.0.tar.gz", changed_sums, "1.0.0")
        archive, sums = make_valid_archive(tmp_path)


def test_download_interruption_is_reported_and_partial_file_removed(tmp_path):
    destination = tmp_path / "partial"
    def broken(*args, **kwargs):
        class Partial(Response):
            def read(self, size=-1):
                if not hasattr(self, "done"):
                    self.done = True
                    return b"partial"
                raise OSError("connection interrupted")
        return Partial(b"")
    with pytest.raises(updater.UpdateError, match="download failed"):
        updater._download("https://example.invalid/file", destination, opener=broken)
    assert not destination.exists()


def test_check_current_downgrade_decline_and_yes(monkeypatch):
    install = updater.Install("linux", Path("/install"), Path("/launcher"), Path("/current"), Path("/env"), "1.2.0")
    monkeypatch.setattr(updater, "discover_install", lambda: install)
    monkeypatch.setattr(updater, "latest_release", lambda: {"version": "1.2.0"})
    assert "up to date" in updater.run_update(check=True)
    monkeypatch.setattr(updater, "latest_release", lambda: {"version": "1.1.9"})
    assert "newer than the latest stable" in updater.run_update()
    assert "no downgrade" in updater.run_update(check=True)
    monkeypatch.setattr(updater, "latest_release", lambda: {"version": "1.3.0"})
    assert updater.run_update(check=True).startswith("SHIORI 1.3.0 is available")
    assert updater.run_update(confirm=lambda _: False) == "Update cancelled."
    confirmed = []
    monkeypatch.setattr(updater, "perform_update", lambda *a, **k: confirmed.append(True))
    assert "updated" in updater.run_update(confirm=lambda prompt: prompt.startswith("Update SHIORI 1.2.0"))
    assert confirmed == [True]
    assert "updated" in updater.run_update(yes=True, confirm=lambda _: pytest.fail("--yes must not prompt"))


def test_install_state_recognizes_notch_era_marker(tmp_path, monkeypatch):
    install, home, environ, package = managed_current_platform(tmp_path)
    (install.root / ".notch-managed").write_text("ankush-exe/notch managed-install-v1")
    monkeypatch.setattr(updater, "_run_launcher", lambda i, *a: type("R", (), {"stdout": "shiori 0.9.0\n"})())
    install = updater.discover_install(home=home, environ=environ, platform=install.platform,
                                       runtime_prefix=install.active, package_path=package)
    assert install.version == "0.9.0"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink activation is tested on POSIX runners")
def test_posix_pointer_activation_is_an_atomic_symlink_replacement(tmp_path):
    install = managed_posix(tmp_path)
    before = install.current.resolve()
    updater._activate(install, str(install.root / "venv-1.0.0-new"), "test")
    assert install.current.is_symlink()
    assert install.current.resolve() == install.root / "venv-1.0.0-new"
    assert before.exists()
    assert not (install.root / ".current.test.tmp").exists()


def test_windows_pointer_activation_replaces_regular_pointer(tmp_path):
    root = tmp_path / "Programs/NOTCH"
    root.mkdir(parents=True)
    current = root / "current.txt"
    current.write_text("venv-0.9.0-old\n")
    install = updater.Install("win32", root, tmp_path / "shiori.cmd", current,
                              root / "versions/venv-0.9.0-old", "0.9.0")
    updater._activate(install, "venv-1.0.0-new", "test")
    assert current.read_text(encoding="ascii").strip() == "venv-1.0.0-new"
    assert not current.is_symlink()


def test_update_activation_success_and_rollback_preserve_previous_environment(tmp_path, monkeypatch):
    if sys.platform == "win32":
        install, _, _, _ = managed_windows(tmp_path, "0.9.0")
    else:
        install = managed_posix(tmp_path, "0.9.0")
    old_active = install.active

    def active_target():
        if install.platform == "win32":
            return install.current.read_text(encoding="ascii").strip()
        return install.current.resolve()

    old_pointer = old_active.name if install.platform == "win32" else str(old_active)
    archive, sums = make_valid_archive(tmp_path, "1.0.0")
    files = {f"https://github.com/{updater.REPOSITORY}/releases/download/v1.0.0/shiori-1.0.0.tar.gz": archive.read_bytes(),
             f"https://github.com/{updater.REPOSITORY}/releases/download/v1.0.0/SHA256SUMS": sums.read_bytes()}
    def opener(request, timeout): return Response(files[request.full_url])
    def fake_process(command, **kwargs):
        if command[1:3] == ["-m", "venv"]:
            env = Path(command[3])
            executable_dir = "Scripts" if install.platform == "win32" else "bin"
            (env / executable_dir).mkdir(parents=True)
            (env / executable_dir / ("shiori.exe" if install.platform == "win32" else "shiori")).write_text("")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
    monkeypatch.setattr(updater.subprocess, "run", fake_process)
    outputs = {"fail": False}
    def launcher(current, *args):
        current_target = active_target()
        version = "0.9.0" if current_target in (old_pointer, old_active) else "1.0.0"
        if outputs["fail"] and version == "1.0.0": raise RuntimeError("mock post-switch check failure")
        return subprocess.CompletedProcess([], 0, stdout=f"shiori {version}\n", stderr="")
    monkeypatch.setattr(updater, "_run_launcher", launcher)
    updater.perform_update(install, {"version": "1.0.0", "archive_name": "shiori-1.0.0.tar.gz",
                                     "archive_url": next(iter(files)), "sums_url": list(files)[1]}, opener=opener,
                          work_dir=tmp_path, python="python")
    assert active_target() != (old_active if install.platform != "win32" else old_active.name)
    assert old_active.exists()
    if install.platform == "win32":
        install.current.write_text(old_active.name + "\n", encoding="ascii")
    else:
        install.current.unlink()
        install.current.symlink_to(old_active)
    outputs["fail"] = True
    with pytest.raises(updater.UpdateError, match="previous version restored and verified"):
        updater.perform_update(install, {"version": "1.0.0", "archive_name": "shiori-1.0.0.tar.gz",
                                         "archive_url": next(iter(files)), "sums_url": list(files)[1]}, opener=opener,
                              work_dir=tmp_path, python="python")
    assert active_target() == (old_active if install.platform != "win32" else old_active.name)
    assert old_active.exists()


def test_installer_welcome_and_star_are_fresh_only_and_color_respecting():
    shell = (Path(__file__).parents[1] / "install.sh").read_text(encoding="utf-8")
    powershell = (Path(__file__).parents[1] / "install.ps1").read_text(encoding="utf-8")
    for source in (shell, powershell):
        assert "SHIORI installed successfully" in source
        assert "Enjoying SHIORI?" in source
        assert "shiori update" in source
    assert 'if [ "$fresh_install" -eq 1 ]' in shell
    assert "if ($FreshInstall)" in powershell
    assert "is a link or reparse point; refusing to modify it" in powershell
    assert "$currentItem = Get-Item -LiteralPath $currentFile -Force -ErrorAction SilentlyContinue" in powershell
    assert "[IO.File]::Replace($currentTemp, $currentFile, $CurrentBackup)" in powershell
    assert "[IO.File]::Replace($CurrentBackup, $currentFile, $FailedPointerBackup)" in powershell
    assert "$CreatedShioriLauncher = $true" in powershell
    assert "-not $Activated -and $CreatedShioriLauncher" in powershell
    assert '"${NO_COLOR:-}"' in shell
    assert "$env:NO_COLOR" in powershell
    assert "release contains duplicate" in shell
    assert "release must contain exactly one source archive" in powershell
    assert "$output = @(& $launcher" in powershell
    assert 'previous_target/bin/notch' in shell
    assert "Scripts\\notch.exe" in powershell
    assert '"$shiori_launcher" --help' in shell
    assert '& $ShioriLauncherPath --help' in powershell
    assert "$ShioriLauncherPath = $null" in powershell
    assert "$FtsCheckPath = Join-Path $TemporaryRoot 'check_fts5.py'" in powershell
    assert "$InstalledCheckPath = Join-Path $TemporaryRoot 'validate_installed_package.py'" in powershell
    assert "Invoke-ShioriPython -Python $Python -Arguments @($FtsCheckPath)" in powershell
    assert "Invoke-ShioriPython -Python $venvPython -Arguments @($InstalledCheckPath)" in powershell
    assert 'notch.install.lock' in shell and 'notch.install.lock' in powershell
    assert 'fcntl.flock' in shell and 'exec 9>&-' in shell
    assert '$LockStream.Lock(0, 1)' in powershell and '$LockStream.Unlock(0, 1)' in powershell
    assert shell.index('LOCKED) lock_acquired=1') < shell.index('# Classify only after acquiring the shared lock')
    assert powershell.index('$LockAcquired = $true') < powershell.index('# Classify after locking')
