"""Bulk delete must remove every account of a person in one go.

The Members table renders one checkbox per person (the primary
account), so ``/users/bulk-delete`` posts one id. ``_delete_accounts``
expands that id to all accounts sharing its identity, so deleting
one person deletes their Jellyfin, Audiobookshelf and Uchiyomi
accounts at once instead of one per click.
"""

from app.extensions import db
from app.models import Identity, MediaServer, User
from app.blueprints.admin.routes import _delete_accounts


def _servers(app):
    for i, name in enumerate(("jellyfin", "audiobookshelf", "uchiyomi"), start=1):
        db.session.add(MediaServer(name=name, server_type=name, url=f"http://{name}.local"))
    db.session.commit()


def _accounts(identity_id):
    return [
        User(
            token=f"{identity_id}-{i}",
            username="alice",
            code="empty",
            server_id=i,
            identity_id=identity_id,
        )
        for i in (1, 2, 3)
    ]


def test_expand_identity_deletes_all_accounts_of_the_person(app, monkeypatch):
    _servers(app)
    identity = Identity(primary_username="alice")
    db.session.add(identity)
    db.session.commit()

    users = _accounts(identity.id)
    db.session.add_all(users)
    db.session.commit()
    ids = [user.id for user in users]

    deleted = []

    def fake_delete_user(uid, **kwargs):
        deleted.append(uid)

    monkeypatch.setattr(
        "app.blueprints.admin.routes.delete_user", fake_delete_user
    )

    removed, kept = _delete_accounts([ids[0]], expand_identity=True)

    assert kept == []
    assert removed == 3
    assert deleted == ids


def test_without_expand_identity_only_the_posted_account_is_deleted(app, monkeypatch):
    _servers(app)
    identity = Identity(primary_username="alice")
    db.session.add(identity)
    db.session.commit()

    users = _accounts(identity.id)
    db.session.add_all(users)
    db.session.commit()

    deleted = []
    monkeypatch.setattr(
        "app.blueprints.admin.routes.delete_user",
        lambda uid, **kwargs: deleted.append(uid),
    )

    removed, kept = _delete_accounts([users[0].id], expand_identity=False)
    assert removed == 1
    assert deleted == [users[0].id]


def test_expand_identity_dedupes_when_two_ids_of_one_person_are_posted(app, monkeypatch):
    _servers(app)
    identity = Identity(primary_username="alice")
    db.session.add(identity)
    db.session.commit()

    users = _accounts(identity.id)
    db.session.add_all(users)
    db.session.commit()

    deleted = []
    monkeypatch.setattr(
        "app.blueprints.admin.routes.delete_user",
        lambda uid, **kwargs: deleted.append(uid),
    )

    removed, kept = _delete_accounts(
        [users[0].id, users[1].id], expand_identity=True
    )
    assert removed == 3
    assert len(deleted) == len(set(deleted)) == 3
