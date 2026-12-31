"""Verify _join_identity against the real models, in memory.

Covers: limited invite first account (no email), limited invite
second account (inherits), unlimited same email, unlimited
different email, and the max_people path staying unchanged.
"""

import pytest

from app.extensions import db
from app.models import Identity, Invitation, MediaServer, User
from app.services.media.client_base import MediaClient


class _StubClient(MediaClient):
    _user_key = "token"

    def __init__(self):
        pass

    def libraries(self):
        return {}

    def create_user(self, *args, **kwargs):
        raise NotImplementedError

    def update_user(self, *args, **kwargs):
        raise NotImplementedError

    def enable_user(self, user_id):
        raise NotImplementedError

    def disable_user(self, user_id):
        raise NotImplementedError

    def delete_user(self, *args, **kwargs):
        raise NotImplementedError

    def get_recent_items(self, *args, **kwargs):
        return []

    def join(self, *args, **kwargs):
        raise NotImplementedError

    def _do_join(self, *args, **kwargs):
        raise NotImplementedError

    def statistics(self):
        return {}

    def _apply_remote_user(self, *args, **kwargs):
        raise NotImplementedError

    def _fetch_remote_users(self, *args, **kwargs):
        raise NotImplementedError

    def _new_user_row(self, *args, **kwargs):
        raise NotImplementedError

    def get_user(self, *args, **kwargs):
        raise NotImplementedError

    def now_playing(self, *args, **kwargs):
        raise NotImplementedError

    def scan_libraries(self, *args, **kwargs):
        raise NotImplementedError


def _invitation(code, *, unlimited=False, max_people=None):
    inv = Invitation(code=code, unlimited=unlimited, max_people=max_people)
    db.session.add(inv)
    db.session.commit()
    return inv


@pytest.fixture()
def servers(app):
    for i in (1, 2, 3):
        db.session.add(
            MediaServer(name=f"server-{i}", server_type="jellyfin", url=f"http://s{i}.local")
        )
    db.session.commit()
    yield


def _store(client, **kwargs):
    return client._create_user_with_identity_linking(kwargs)


def _invitation_and_store(client, code, *, unlimited=False, max_people=None, **kwargs):
    """Store one account with a token namespaced by the invitation code.

    ``store_joined_user`` reuses a row when (server_id, token) matches,
    so reusing ``u1`` across tests would leak the previous test's
    identity_id into the next one.
    """
    _invitation(code, unlimited=unlimited, max_people=max_people)
    kwargs.setdefault("token", f"{code}-u1")
    kwargs.setdefault("code", code)
    return _store(client, **kwargs)


def test_limited_no_email_first_and_second_share_identity(app, servers):
    client = _StubClient()
    first = _invitation_and_store(
        client,
        "LIMITED1",
        username="alice",
        email="",
        server_id=1,
    )
    db.session.commit()
    second = _invitation_and_store(
        client,
        "LIMITED1",
        username="alice",
        email="",
        server_id=2,
        token="LIMITED1-u2",
    )
    db.session.commit()
    assert first.identity_id is not None
    assert second.identity_id == first.identity_id


def test_unlimited_same_email_shares_identity(app, servers):
    client = _StubClient()
    first = _invitation_and_store(
        client,
        "UNLIM1",
        unlimited=True,
        username="alice",
        email="alice@example.com",
        server_id=1,
    )
    db.session.commit()
    second = _invitation_and_store(
        client,
        "UNLIM1",
        unlimited=True,
        username="alice",
        email="alice@example.com",
        server_id=2,
        token="UNLIM1-u2",
    )
    db.session.commit()
    assert first.identity_id is not None
    assert second.identity_id == first.identity_id


def test_unlimited_different_email_stays_separate(app, servers):
    client = _StubClient()
    first = _invitation_and_store(
        client,
        "UNLIM2",
        unlimited=True,
        username="alice",
        email="alice@example.com",
        server_id=1,
    )
    db.session.commit()
    second = _invitation_and_store(
        client,
        "UNLIM2",
        unlimited=True,
        username="bob",
        email="bob@example.com",
        server_id=2,
        token="UNLIM2-u2",
    )
    db.session.commit()
    assert first.identity_id is not None
    assert second.identity_id is not None
    assert second.identity_id != first.identity_id


def test_max_people_never_assigns_fresh_identity(app, servers):
    client = _StubClient()
    user = _invitation_and_store(
        client,
        "MAX3",
        max_people=3,
        username="alice",
        email="",
        server_id=1,
    )
    db.session.commit()
    assert user.identity_id is None


def test_unlimited_no_email_assigns_no_identity(app, servers):
    client = _StubClient()
    user = _invitation_and_store(
        client,
        "UNLIM3",
        unlimited=True,
        username="alice",
        email="",
        server_id=1,
    )
    db.session.commit()
    assert user.identity_id is None


def test_existing_identity_is_reused_not_duplicated(app, servers):
    client = _StubClient()
    _invitation_and_store(
        client,
        "LIMITED2",
        username="alice",
        email="",
        server_id=1,
    )
    db.session.commit()
    _invitation_and_store(
        client,
        "LIMITED2",
        username="alice",
        email="",
        server_id=2,
        token="LIMITED2-u2",
    )
    db.session.commit()
    _invitation_and_store(
        client,
        "LIMITED2",
        username="alice",
        email="",
        server_id=3,
        token="LIMITED2-u3",
    )
    db.session.commit()
    assert User.query.filter_by(code="LIMITED2").count() == 3
    # All three accounts carry the same identity, and no other identity
    # was created for this code.
    identities = {
        user.identity_id
        for user in User.query.filter_by(code="LIMITED2").all()
    }
    assert len(identities) == 1
    assert next(iter(identities)) is not None
