import json
import os

from packaging.version import InvalidVersion, parse as vparse


def get_app_version() -> str:
    """Return the installed Wizarr version, or "dev" for a local build."""
    return os.getenv("APP_VERSION", "dev")


def _manifest() -> dict:
    """Get cached manifest data from database."""
    from app.models import Settings

    try:
        manifest_setting = Settings.query.filter_by(key="cached_manifest").first()
        if manifest_setting and manifest_setting.value:
            return json.loads(manifest_setting.value)
        return {}
    except Exception:
        # on failure, return empty manifest
        return {}


def check_update_available(current_version: str) -> bool:
    """True if a newer semantic version exists in the manifest.

    Fork/local builds (``dev``, ``0.0.0+<sha>``) are not upstream
    releases, so they never show an update banner — their version
    would otherwise always compare as older than upstream.
    """
    if current_version == "dev" or current_version.startswith("0.0.0"):
        return False
    latest = _manifest().get("latest_version")
    if not latest:
        return False  # can't compare
    try:
        return vparse(latest) > vparse(current_version)
    except InvalidVersion:
        # A non-PEP-440 APP_VERSION (e.g. a fork build label) must never
        # crash the dashboard; treat it as "unknown, no update known".
        return False


def get_sponsors() -> list[dict]:
    """Returns list like [{'login': 'alice', 'url': '…', 'avatarUrl': '…'}, …]."""
    return _manifest().get("sponsors", [])


def get_manifest_last_fetch() -> str | None:
    """Get the timestamp of the last manifest fetch."""
    from app.models import Settings

    try:
        timestamp_setting = Settings.query.filter_by(key="manifest_last_fetch").first()
        return timestamp_setting.value if timestamp_setting else None
    except Exception:
        return None
