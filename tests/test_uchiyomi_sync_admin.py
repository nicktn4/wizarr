"""Uchiyomi sync must refresh the stored is_admin flag.

Promoting an account to admin in Uchiyomi must flip the Members
list badge after a sync, just as demoting it must flip it back.
"""

from app.models import MediaServer, User
from app.services.media.uchiyomi import UchiyomiClient


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


def _client(session, remote):
    server = MediaServer(
        name="Uchiyomi", server_type="uchiyomi", url="http://uchiyomi.local", api_key="k"
    )
    session.add(server)
    session.commit()

    client = UchiyomiClient.__new__(UchiyomiClient)
    client.server_id = server.id
    client.url = server.url
    client.token = server.api_key

    def fake_get(path, **_kw):
        if path == "/api/admin/users":
            return _Resp(remote)
        if path == "/api/admin/libraries":
            return _Resp({"content": []})
        raise AssertionError(f"unexpected GET {path}")

    client.get = fake_get
    return client


def test_sync_flips_member_to_admin_and_back(session):
    client = _client(
        session,
        {"content": [{"id": "u1", "username": "alice", "role": "admin", "perms": {}}]},
    )
    session.add(
        User(
            token="u1",
            username="alice",
            code="empty",
            server_id=client.server_id,
            is_admin=False,
        )
    )
    session.commit()

    client.list_users()
    session.expire_all()
    assert User.query.filter_by(server_id=client.server_id).one().is_admin is True

    # Demote on the server: the stored flag must follow.
    client.get = lambda path, **_kw: _Resp(
        {"content": [{"id": "u1", "username": "alice", "role": "user", "perms": {}}]}
        if path == "/api/admin/users"
        else {"content": []}
    )
    client.list_users()
    session.expire_all()
    assert User.query.filter_by(server_id=client.server_id).one().is_admin is False
