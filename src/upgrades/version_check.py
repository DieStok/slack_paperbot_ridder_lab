"""Check installed vs. latest versions for bot dependencies.

Hits PyPI (`/pypi/{pkg}/json`) and GitHub Releases. Results cached in diskcache
(`data/upgrade_cache/`) for 24h by default so cron runs aren't hammering
upstreams. Silent on any network error — this is a nice-to-have, never a
blocker for paper resolution.
"""

from __future__ import annotations

import importlib.metadata as _im
from pathlib import Path
from typing import List, Optional

import requests
from packaging.version import InvalidVersion, Version

from ..diagnostics import UpgradeAvailable
from ..utils.logger import get_logger


# Packages that live on PyPI and whose installed version we can introspect.
# (package name, upgrade_hint_fmt)
_PYPI_PACKAGES = [
    ('crawl4ai',  "uv pip install -U 'crawl4ai>={latest}'"),
    ('ollama',    "uv pip install -U 'ollama>={latest}'"),
    ('playwright', "uv pip install -U 'playwright>={latest}'"),
    ('pytest-recording', "uv pip install -U 'pytest-recording>={latest}'"),
    ('vcrpy',     "uv pip install -U 'vcrpy>={latest}'"),
    ('slack-sdk', "uv pip install -U 'slack-sdk>={latest}'"),
]

# GitHub repos to consult for binary/server releases.
_GITHUB_REPOS = {
    'ollama-server': ('ollama/ollama',
                      "cd /hpc/compgen/projects/ollama/ollama_run/analysis/dstoker && "
                      "./ollama_installer_for_deridder_hpc_folder.sh --version {latest}"),
}


class UpgradeChecker:
    def __init__(
        self,
        *,
        cache_dir: Path,
        cache_ttl_s: int = 24 * 3600,
        network_timeout_s: float = 5.0,
        packages: Optional[List[str]] = None,
        check_ollama_server: bool = True,
    ):
        self._cache = _make_diskcache(cache_dir)
        self._ttl = cache_ttl_s
        self._timeout = network_timeout_s
        self._packages = packages or [p for p, _ in _PYPI_PACKAGES]
        self._check_server = check_ollama_server
        self._log = get_logger()

    def check_all(self, *, ollama_endpoint: Optional[str] = None) -> List[UpgradeAvailable]:
        out: List[UpgradeAvailable] = []
        # PyPI
        for pkg, fmt in _PYPI_PACKAGES:
            if pkg not in self._packages:
                continue
            try:
                installed = _im.version(pkg)
            except _im.PackageNotFoundError:
                continue
            latest = self._latest_pypi(pkg)
            if latest and _newer(latest, installed):
                out.append(UpgradeAvailable(
                    package=pkg,
                    installed_version=installed,
                    latest_version=latest,
                    upgrade_cmd=fmt.format(latest=latest),
                    source='PyPI',
                ))
        # Ollama server binary (separate from python client)
        if self._check_server and ollama_endpoint:
            srv = self._check_ollama_server(ollama_endpoint)
            if srv is not None:
                out.append(srv)
        return out

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _latest_pypi(self, pkg: str) -> Optional[str]:
        key = f'pypi:{pkg}'
        if self._cache is not None:
            cached = self._cache.get(key)
            if cached:
                return cached
        try:
            r = requests.get(
                f'https://pypi.org/pypi/{pkg}/json',
                timeout=self._timeout,
                headers={'Accept': 'application/json'},
            )
        except requests.RequestException as e:
            self._log.debug(f"[upgrades] PyPI fetch failed for {pkg}: {e}")
            return None
        if not r.ok:
            return None
        try:
            v = r.json().get('info', {}).get('version')
        except ValueError:
            return None
        if v and self._cache is not None:
            self._cache.set(key, v, expire=self._ttl)
        return v

    def _latest_github_tag(self, repo: str) -> Optional[str]:
        key = f'gh:{repo}'
        if self._cache is not None:
            cached = self._cache.get(key)
            if cached:
                return cached
        try:
            r = requests.get(
                f'https://api.github.com/repos/{repo}/releases/latest',
                timeout=self._timeout,
                headers={'Accept': 'application/vnd.github+json'},
            )
        except requests.RequestException as e:
            self._log.debug(f"[upgrades] GitHub fetch failed for {repo}: {e}")
            return None
        if not r.ok:
            return None
        try:
            tag = (r.json().get('tag_name') or '').lstrip('v')
        except ValueError:
            return None
        if tag and self._cache is not None:
            self._cache.set(key, tag, expire=self._ttl)
        return tag or None

    def _check_ollama_server(self, endpoint: str) -> Optional[UpgradeAvailable]:
        try:
            r = requests.get(f"{endpoint.rstrip('/')}/api/version", timeout=self._timeout)
        except requests.RequestException:
            return None
        if not r.ok:
            return None
        try:
            installed = r.json().get('version')
        except ValueError:
            return None
        if not installed:
            return None
        repo, fmt = _GITHUB_REPOS['ollama-server']
        latest = self._latest_github_tag(repo)
        if not latest or not _newer(latest, installed):
            return None
        return UpgradeAvailable(
            package='ollama-server',
            installed_version=installed,
            latest_version=latest,
            upgrade_cmd=fmt.format(latest=latest),
            source='GitHub Releases',
        )


def _make_diskcache(cache_dir: Path):
    """Return a diskcache.Cache, or None if diskcache isn't importable."""
    try:
        import diskcache
    except ImportError:
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    return diskcache.Cache(str(cache_dir))


def _newer(candidate: str, installed: str) -> bool:
    try:
        return Version(candidate) > Version(installed)
    except InvalidVersion:
        # Fall back to lexical compare if either version is non-PEP440
        return candidate != installed and candidate > installed
