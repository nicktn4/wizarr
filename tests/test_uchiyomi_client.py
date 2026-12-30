"""Uchiyomi payloads must use the field names the OpenAPI schema documents.

Independent source of truth: ../uchiyomi-openapi.yaml.
POST /api/admin/users accepts only username/password/displayName/role.
PATCH /api/admin/users/{id} accepts only role/canDownload/maxAgeRating/
libraryIds/disabled. The previous client sent ``perms`` and ``libraries``
instead, which the schema does not define.
"""

import pytest

from app.services.media.uchiyomi import UchiyomiClient


class _Response:
    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        return None


def _client():
    client = UchiyomiClient.__new__(UchiyomiClient)
    client.calls = []

    def record(method):
        def fake(path, **kwargs):
            client.calls.append((method, path, kwargs.get("json")))

            if method == "POST":
                return _Response({"id": "u1"})
            return _Response({"id": "u1"})

        return fake

    client.post = record("POST")
    client.patch = record("PATCH")
    client.get = record("GET")
    client.delete = record("DELETE")
    return client


def test_create_user_sends_only_documented_fields():
    client = _client()

    assert client.create_user("alice", "password123") == "u1"
    assert client.calls == [
        (
            "POST",
            "/api/admin/users",
            {"username": "alice", "password": "password123", "role": "user"},
        )
    ]


def test_create_user_denies_downloads_with_a_patch_after_create():
    client = _client()

    assert client.create_user("alice", "password123", allow_downloads=False) == "u1"
    assert client.calls[1] == (
        "PATCH",
        "/api/admin/users/u1",
        {"canDownload": False},
    )


@pytest.mark.parametrize(
    ("library_ids", "expected"),
    [
        (None, {"libraryIds": None}),
        (["lib-1", "lib-2"], {"libraryIds": ["lib-1", "lib-2"]}),
        ([], {"libraryIds": []}),
    ],
)
def test_update_user_libraries_uses_library_ids(library_ids, expected):
    client = _client()

    assert client.update_user_libraries("u1", library_ids) is True
    assert client.calls == [("PATCH", "/api/admin/users/u1", expected)]


@pytest.mark.parametrize(
    ("allow_downloads", "expected"),
    [
        (True, {"canDownload": True}),
        (False, {"canDownload": False}),
    ],
)
def test_update_user_permissions_uses_top_level_can_download(
    allow_downloads, expected
):
    client = _client()

    assert client.update_user_permissions(
        "u1", {"allow_downloads": allow_downloads}
    ) is True
    assert client.calls == [("PATCH", "/api/admin/users/u1", expected)]
