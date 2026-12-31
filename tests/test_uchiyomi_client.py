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


def _recent_client(home_body, libraries_body):
    """A client whose GETs answer ``/api/home`` and ``/api/admin/libraries``."""
    client = UchiyomiClient.__new__(UchiyomiClient)
    client.url = "https://uchiyomi.example.com"
    client.calls = []

    def fake_get(path, **kwargs):
        client.calls.append(("GET", path, None))
        if path == "/api/home":
            return _Response(home_body)
        if path == "/api/admin/libraries":
            return _Response(libraries_body)
        raise AssertionError(f"unexpected GET {path}")

    client.get = fake_get
    client.generate_image_proxy_url = lambda url: f"/image-proxy?src={url}"
    return client


_HOME = {
    "new": [
        {
            "id": "s_new",
            "libraryId": "lib-1",
            "name": "Newest Series",
            "created": "2026-12-06T04:26:38.599Z",
        },
        {
            "id": "s_old",
            "libraryId": "lib-2",
            "name": "Older Series",
            "created": "2026-10-19T07:40:03.416Z",
        },
    ]
}
_LIBRARIES = {"content": [{"id": "lib-1", "name": "Manga"}, {"id": "lib-2", "name": "Manhwa"}]}


def test_get_recent_items_reads_home_new_rail():
    items = _recent_client(_HOME, _LIBRARIES).get_recent_items(limit=10)

    assert [item["title"] for item in items] == ["Newest Series", "Older Series"]
    assert items[0]["thumb"] == (
        "/image-proxy?src=https://uchiyomi.example.com/img/series/s_new/thumb"
    )


def test_get_recent_items_filters_by_library_name():
    client = _recent_client(_HOME, _LIBRARIES)

    assert [item["title"] for item in client.get_recent_items(library_names={"Manhwa"})] == [
        "Older Series"
    ]


def test_get_recent_items_empty_home_returns_empty_list():
    assert _recent_client({"new": []}, _LIBRARIES).get_recent_items() == []
    assert _recent_client({}, _LIBRARIES).get_recent_items() == []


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


def test_statistics_uses_total_users_key():
    """The health card reads user_stats['total_users'] (client_base);
    statistics() must not put the count under a different key."""
    client = _client()
    client.get = lambda path, **kwargs: _Response(
        {
            "content": [
                {"id": "u1", "disabled": False},
                {"id": "u2", "disabled": True},
            ]
        }
    )
    # libraries() goes through self.get too; keep it empty.
    client.libraries = lambda: {}

    stats = client.statistics()
    assert stats["user_stats"]["total_users"] == 2
    assert stats["user_stats"]["active"] == 1


def _sessions_client(body):
    client = _client()

    def fake_get(path, **kwargs):
        if path == "/api/admin/sessions":
            return _Response(body)
        return _Response({"content": []})

    client.get = fake_get
    return client


def test_active_sessions_counts_bare_list():
    assert _sessions_client([{"id": "s1"}, {"id": "s2"}]).active_sessions() == 2


def test_active_sessions_counts_content_wrapper():
    assert (
        _sessions_client({"content": [{"id": "s1"}]}).active_sessions() == 1
    )


def test_active_sessions_non_list_is_zero():
    assert _sessions_client({"unexpected": True}).active_sessions() == 0


def test_active_sessions_failure_is_zero():
    client = _client()

    def boom(path, **kwargs):
        raise RuntimeError("403 Forbidden")

    client.get = boom
    assert client.active_sessions() == 0


def test_statistics_reports_active_sessions():
    client = _sessions_client([{"id": "s1"}])
    client.get = lambda path, **kwargs: _Response(
        {"content": [{"id": "u1", "disabled": False}]}
    ) if path != "/api/admin/sessions" else _Response([{"id": "s1"}])
    client.libraries = lambda: {}

    stats = client.statistics()
    assert stats["user_stats"]["active_sessions"] == 1


def test_get_readonly_statistics_reports_active_sessions():
    """The health card uses get_readonly_statistics(), not statistics();
    the base class hardcodes active_sessions to 0 there."""
    client = _client()

    def fake_get(path, **kwargs):
        if path == "/api/admin/sessions":
            return _Response([{"id": "s1"}, {"id": "s2"}])
        return _Response({"content": [{"id": "u1"}, {"id": "u2"}]})

    client.get = fake_get

    stats = client.get_readonly_statistics()
    assert stats["user_stats"]["total_users"] == 2
    assert stats["user_stats"]["active_sessions"] == 2


def test_get_readonly_statistics_users_failure_is_zero():
    client = _client()

    def boom(path, **kwargs):
        raise RuntimeError("403 Forbidden")

    client.get = boom
    stats = client.get_readonly_statistics()
    assert stats["user_stats"]["total_users"] == 0
    assert stats["user_stats"]["active_sessions"] == 0


def test_delete_user_confirms_gone_after_delete():
    client = _client()
    calls = []
    state = {"u1": {"id": "u1", "role": "user"}}

    def fake_get(path, **kwargs):
        return _Response({"content": list(state.values())})

    def fake_delete(path):
        calls.append(path)
        state.pop("u1", None)
        return _Response({})

    client.get = fake_get
    client.delete = fake_delete
    client._do_join = lambda *a, **k: None
    client.delete_user("u1")
    assert calls == ["/api/admin/users/u1"]


def test_delete_user_raises_when_still_listed():
    client = _client()
    client.get = lambda path, **kwargs: _Response(
        {"content": [{"id": "u1", "role": "user"}]}
    )
    client.delete = lambda path: _Response({})
    with pytest.raises(Exception):
        client.delete_user("u1")


def test_delete_user_404_means_already_gone():
    import requests as _requests

    client = _client()
    client.get = lambda path, **kwargs: _Response(
        {"content": [{"id": "u1", "role": "user"}]}
    )

    def fake_delete(path):
        response = _requests.Response()
        response.status_code = 404
        raise _requests.HTTPError(response=response)

    client.delete = fake_delete
    client.account_was_gone = False
    client.delete_user("u1")
    assert client.account_was_gone is True


def test_delete_user_409_raises_not_confirmed():
    import requests as _requests

    from app.services.media.client_base import NotConfirmedError

    client = _client()
    client.get = lambda path, **kwargs: _Response(
        {"content": [{"id": "u1", "role": "user"}]}
    )

    def fake_delete(path):
        response = _requests.Response()
        response.status_code = 409
        raise _requests.HTTPError(response=response)

    client.delete = fake_delete
    with pytest.raises(NotConfirmedError):
        client.delete_user("u1")


def test_headers_content_type_only_with_body():
    client = _client()
    client.token = "uy_test"
    delete_headers = client._headers("DELETE")
    assert "Content-Type" not in delete_headers
    assert delete_headers["Authorization"] == "Bearer uy_test"
    assert client._headers("GET").get("Content-Type") is None
    assert client._headers("POST")["Content-Type"] == "application/json"
    assert client._headers("PATCH")["Content-Type"] == "application/json"
