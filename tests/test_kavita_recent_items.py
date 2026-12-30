"""Kavita recently-added items.

Independent source of truth: Kareadita/Kavita openapi.json (develop).
``POST /api/Series/recently-added-v2`` takes PageNumber/PageSize query
parameters and a SeriesFilterV2Dto body; the response is a list of
SeriesDto with ``id``, ``name``, ``libraryId`` and ``created``.
Covers are ``/api/Image/series-cover?seriesId=<id>``.
"""

from app.services.media.kavita import KavitaClient


class _Response:
    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        return None


def _client(home_body=None, libraries_body=None):
    client = KavitaClient.__new__(KavitaClient)
    client.url = "https://kavita.example.com"
    client.calls = []

    def fake_post(path, **kwargs):
        client.calls.append(("POST", path, kwargs))
        return _Response(home_body if home_body is not None else [])

    def fake_get(path, **kwargs):
        client.calls.append(("GET", path, kwargs))
        return _Response(libraries_body if libraries_body is not None else [])

    client.post = fake_post
    client.get = fake_get
    client.generate_image_proxy_url = lambda url: f"/image-proxy?src={url}"
    client.libraries = lambda: {
        "1": "Manga",
        "2": "Comics",
    }
    return client


_SERIES = [
    {
        "id": 42,
        "name": "Newest Series",
        "libraryId": 1,
        "created": "2026-12-06T04:26:38.599Z",
    },
    {
        "id": 7,
        "name": "Older Series",
        "libraryId": 2,
        "created": "2026-10-19T07:40:03.416Z",
    },
]


def test_get_recent_items_posts_documented_filter_and_paging():
    client = _client(home_body=_SERIES)

    items = client.get_recent_items(limit=5)

    assert client.calls[0][0:2] == ("POST", "/api/Series/recently-added-v2")
    kwargs = client.calls[0][2]
    assert kwargs["params"] == {"PageNumber": 1, "PageSize": 5}
    body = kwargs["json"]
    assert body["combination"] == 1  # And
    assert body["entityType"] == 0  # Series
    assert body["statements"] == []
    assert items[0]["title"] == "Newest Series"
    assert items[0]["thumb"] == (
        "/image-proxy?src=https://kavita.example.com/api/Image/series-cover?seriesId=42"
    )
    assert items[0]["added_at"] == "2026-12-06T04:26:38.599Z"


def test_get_recent_items_filters_by_library_name():
    client = _client(home_body=_SERIES)

    assert [
        item["title"] for item in client.get_recent_items(library_names={"Comics"})
    ] == ["Older Series"]
    assert client.get_recent_items(library_names={"Unknown"}) == []


def test_get_recent_items_empty_response_returns_empty_list():
    assert _client(home_body=[]).get_recent_items() == []
    assert _client(home_body=None).get_recent_items() == []
