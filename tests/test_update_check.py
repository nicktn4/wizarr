"""Regression tests for app.services.update_check.

A non-PEP-440 APP_VERSION (e.g. a fork build label such as
``wizarr-custom-<sha>``) must never raise InvalidVersion and 500
the admin dashboard.
"""

import pytest

from app.services import update_check


def _patch_manifest(monkeypatch, latest_version):
    monkeypatch.setattr(
        update_check, "_manifest", lambda: {"latest_version": latest_version}
    )


def test_invalid_current_version_returns_false(monkeypatch):
    _patch_manifest(monkeypatch, "2026.12.2")
    assert (
        update_check.check_update_available(
            "wizarr-custom-52970072464ef2cb0e42db68b783f8ae67686ede"
        )
        is False
    )


def test_invalid_latest_version_returns_false(monkeypatch):
    _patch_manifest(monkeypatch, "not-a-version")
    assert update_check.check_update_available("2026.12.1") is False


def test_dev_version_returns_false(monkeypatch):
    _patch_manifest(monkeypatch, "2026.12.2")
    assert update_check.check_update_available("dev") is False


def test_newer_release_is_detected(monkeypatch):
    _patch_manifest(monkeypatch, "2026.12.2")
    assert update_check.check_update_available("2026.12.1") is True


def test_same_release_is_not_an_update(monkeypatch):
    _patch_manifest(monkeypatch, "2026.12.2")
    assert update_check.check_update_available("2026.12.2") is False


def test_fork_local_version_shows_no_update_banner(monkeypatch):
    _patch_manifest(monkeypatch, "2026.12.2")
    assert update_check.check_update_available("0.0.0+529700724") is False
