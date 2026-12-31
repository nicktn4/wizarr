"""Audiobookshelf: recent-items filter and identity linking on join.

Two regressions the other clients do not have:

* ``get_recent_items`` filtered by Wizarr-enabled library names, so an
  empty set (libraries scanned, none enabled) hid every library and the
  wizard step showed "No recent content available". An empty set must
  behave like ``None`` (no filter), like Jellyfin and Kavita.
* ``_do_join`` stored the account with plain ``store_joined_user()``,
  so a bulk invite never linked the ABS account to the other servers'
  accounts. Every other client uses
  ``_create_user_with_identity_linking``.
"""

from app.services.media.audiobookshelf import AudiobookshelfClient


def _client_with_libraries():
    client = AudiobookshelfClient.__new__(AudiobookshelfClient)
    client.libraries = lambda: {"lib1": "Audiobooks", "lib2": "Podcasts"}
    client._library_recent_items = lambda lib_id: [
        {"title": f"item-{lib_id}", "thumb": "", "added_at": ""}
    ]
    return client


def test_get_recent_items_empty_library_names_uses_all_libraries():
    client = _client_with_libraries()
    items = client.get_recent_items(limit=10, library_names=set())
    assert [item["title"] for item in items] == ["item-lib1", "item-lib2"]


def test_get_recent_items_none_uses_all_libraries():
    client = _client_with_libraries()
    items = client.get_recent_items(limit=10, library_names=None)
    assert [item["title"] for item in items] == ["item-lib1", "item-lib2"]


def test_get_recent_items_filters_by_library_name():
    client = _client_with_libraries()
    items = client.get_recent_items(limit=10, library_names={"Podcasts"})
    assert [item["title"] for item in items] == ["item-lib2"]


def test_do_join_uses_identity_linking_helper():
    """_do_join must store through _create_user_with_identity_linking.

    Every other client does; plain store_joined_user() never links
    identities, which is why bulk invites split ABS from the rest.
    """
    import inspect

    from app.services.media import audiobookshelf

    source = inspect.getsource(audiobookshelf.AudiobookshelfClient._do_join)
    assert "_create_user_with_identity_linking" in source
    assert "self.store_joined_user(" not in source
