"""refresh_admin_flags flips only is_admin, from the live user list.

Promoting an account on the server must show in the Members list
without waiting for a full (throttled) sync, and the refresh must
not prune, demote or otherwise touch the other stored fields.
"""

from app.models import MediaServer, User
from app.services.media import service as media_service


class _FakeClient:
    _user_key = "token"

    def __init__(self, remote):
        self._remote = remote

    def _fetch_remote_users(self):
        return self._remote

    def _is_administrator(self, account):
        return account.get("role") == "admin"


def _seed(session, remote, stored_admin=False):
    server = MediaServer(
        name="Uchiyomi", server_type="uchiyomi", url="http://uchiyomi.local", api_key="k"
    )
    session.add(server)
    session.commit()
    session.add(
        User(
            token="u1",
            username="alice",
            code="empty",
            server_id=server.id,
            is_admin=stored_admin,
            allow_downloads=False,
        )
    )
    session.commit()
    return server


def test_refresh_flips_member_to_admin(session, monkeypatch):
    server = _seed(session, None, stored_admin=False)
    monkeypatch.setattr(
        media_service,
        "get_client_for_media_server",
        lambda _srv: _FakeClient(
            {"u1": {"id": "u1", "username": "alice", "role": "admin"}}
        ),
    )

    assert media_service.refresh_admin_flags(server) is True

    session.expire_all()
    user = User.query.filter_by(server_id=server.id).one()
    assert user.is_admin is True
    # Nothing else changed.
    assert user.username == "alice"
    assert user.allow_downloads is False


def test_refresh_keeps_admin_when_server_says_admin(session, monkeypatch):
    server = _seed(session, None, stored_admin=True)
    monkeypatch.setattr(
        media_service,
        "get_client_for_media_server",
        lambda _srv: _FakeClient(
            {"u1": {"id": "u1", "username": "alice", "role": "admin"}}
        ),
    )

    assert media_service.refresh_admin_flags(server) is False
    session.expire_all()
    assert User.query.filter_by(server_id=server.id).one().is_admin is True


def test_refresh_keeps_stored_flag_when_fetch_fails(session, monkeypatch):
    server = _seed(session, None, stored_admin=False)

    def broken(_srv):
        class _Broken(_FakeClient):
            def _fetch_remote_users(self):
                raise RuntimeError("server down")

        return _Broken({})

    monkeypatch.setattr(media_service, "get_client_for_media_server", broken)

    assert media_service.refresh_admin_flags(server) is False
    session.expire_all()
    assert User.query.filter_by(server_id=server.id).one().is_admin is False
