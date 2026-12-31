"""Admin / Member badges in the Members list.

The badge reads the stored per-account ``is_admin`` flag, so the
sync paths that feed it must agree with each client's delete
protection: Audiobookshelf ``root`` counts as admin, Kavita's
``Admin`` role and RomM's ``admin`` role must reach the flag.
"""

import pytest

from app.blueprints.admin.routes import _delete_accounts
from app.extensions import db
from app.models import Identity, MediaServer, User
from app.services.media.audiobookshelf import AudiobookshelfClient
from app.services.media.client_base import ProtectedAccountError
from app.services.media.kavita import KavitaClient
from app.services.media.romm import RommClient


def _abs_permissions(user_type):
    client = AudiobookshelfClient.__new__(AudiobookshelfClient)
    return client._extract_abs_permissions({"type": user_type, "permissions": {}})


@pytest.mark.parametrize(
    "user_type,expected",
    [("root", True), ("admin", True), ("user", False), ("guest", False)],
)
def test_abs_root_counts_as_admin(user_type, expected):
    assert _abs_permissions(user_type)["is_admin"] is expected


def test_kavita_sync_reads_the_admin_role():
    client = KavitaClient.__new__(KavitaClient)
    boss = User(token="1", username="boss", code="empty", is_admin=False)
    reader = User(token="2", username="reader", code="empty", is_admin=True)

    client._apply_remote_user(boss, {"roles": ["Admin"]}, {})
    client._apply_remote_user(reader, {"roles": ["Login", "Bookmark"]}, {})

    assert boss.is_admin is True
    assert reader.is_admin is False


def test_romm_sync_reads_the_admin_role():
    client = RommClient.__new__(RommClient)
    boss = User(token="1", username="boss", code="empty", is_admin=False)
    viewer = User(token="2", username="viewer", code="empty", is_admin=True)

    client._apply_remote_user(boss, {"role": "admin"}, {})
    client._apply_remote_user(viewer, {"role": "VIEWER"}, {})

    assert boss.is_admin is True
    assert viewer.is_admin is False


def test_members_list_shows_admin_and_member_badges(app, admin_client):
    with app.app_context():
        server = MediaServer(
            name="Jellyfin", server_type="jellyfin", url="http://jellyfin.local"
        )
        db.session.add(server)
        db.session.commit()
        db.session.add_all(
            [
                User(
                    token="a1",
                    username="boss",
                    code="empty",
                    server_id=server.id,
                    is_admin=True,
                ),
                User(
                    token="m1",
                    username="member",
                    code="empty",
                    server_id=server.id,
                    is_admin=False,
                ),
            ]
        )
        db.session.commit()

    body = admin_client.get("/users/table").data.decode()
    # Icon-only badges: the words live in the tooltip / aria-label,
    # not as visible text.
    assert 'title="Admin"' in body
    assert 'title="Member"' in body
    assert "role-badge--admin" in body
    assert "role-badge--member" in body


def test_bulk_delete_keeps_admin_account_and_removes_the_member(session, monkeypatch):
    server = MediaServer(name="Jellyfin", server_type="jellyfin", url="http://j.local")
    session.add(server)
    session.commit()
    identity = Identity(primary_username="alice")
    session.add(identity)
    session.commit()
    admin = User(
        token="a1", username="alice", code="empty", server_id=server.id,
        identity_id=identity.id, is_admin=True,
    )
    member = User(
        token="m1", username="alice", code="empty", server_id=server.id,
        identity_id=identity.id, is_admin=False,
    )
    session.add_all([admin, member])
    session.commit()

    def fake_delete_user(uid, **kwargs):
        if uid == admin.id:
            raise ProtectedAccountError("administrator of the server")

    monkeypatch.setattr(
        "app.blueprints.admin.routes.delete_user", fake_delete_user
    )

    removed, kept = _delete_accounts([admin.id], expand_identity=True)

    assert removed == 1
    assert len(kept) == 1
    assert kept[0].username == "alice"
