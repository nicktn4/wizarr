"""Uchiyomi manga server client for Wizarr.

Uchiyomi is a self-hosted manga, manhwa and webtoon server. It speaks JSON over
REST and authenticates with API tokens (``Authorization: Bearer uy_…``). The
admin API (``/api/admin/*``) needs a token with the ``admin`` scope, plus
``write`` for the calls that change data — Profile → Connections → API tokens
on the Uchiyomi account Wizarr administers.

Notes on how the admin API shapes its answers, all of which the client follows:

- List endpoints return ``{"content": [...]}`` and errors return
  ``{"error": "<code>", "message": "…"}`` with a non-2xx status.
- Login is the **username**; Uchiyomi accounts have no e-mail, so the join form
  collects a username and password only (``needs_email = False``).
- Passwords need at least 8 characters and no special characters
  (``password_needs_special = False``).
- Library access on PATCH ``{"libraryIds": …}`` has three states: ``null`` means
  every library (including future ones), ``[]`` means none, and a list means
  exactly those ids. A member with no grants at all therefore has to get the
  explicit empty list — writing "no rows" would read as "every library".
- Downloads are denied with the top-level ``canDownload`` PATCH field; the
  account row carries it under ``perms.canDownload``.
- Disabling is real: PATCH ``{"disabled": true}`` suspends the account and
  kicks out its sessions, and ``false`` reverses it. The answer is the updated
  account row, which carries the ``disabled`` field, so the change is confirmed
  by the answer itself.
"""

import logging
import re
from collections.abc import Collection
from typing import TYPE_CHECKING, Any

import requests

from app.extensions import db
from app.models import Invitation, Library, MediaServer, User
from app.services.invites import is_invite_valid

from .client_base import (
    NotConfirmedError,
    ProtectedAccountError,
    RestApiMixin,
    get_http_session,
    register_media_client,
)
from .utils import library_name_selected, newest_first

if TYPE_CHECKING:
    from app.services.media.user_details import MediaUserDetails

# The username rule of POST /api/admin/users, 2-64 characters.
USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


@register_media_client("uchiyomi")
class UchiyomiClient(RestApiMixin):
    """Media client for a Uchiyomi server."""

    # The login is the username. There is no e-mail on a Uchiyomi account.
    needs_email = False
    # At least 8 characters, nothing else required.
    password_needs_special = False

    @classmethod
    def check_connection(cls, url: str, token: str) -> tuple[bool, str]:
        from app.services.servers import check_uchiyomi

        return check_uchiyomi(url, token)

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("url_key", "server_url")
        kwargs.setdefault("token_key", "api_key")
        super().__init__(*args, **kwargs)

    def _headers(self, method: str | None = None) -> dict[str, str]:
        # Content-Type only when a body is sent: Uchiyomi rejects a
        # bodiless DELETE that declares application/json with a 400
        # ("Body cannot be empty when content-type is set").
        headers = {"Accept": "application/json"}
        if method and method.upper() in {"POST", "PUT", "PATCH"}:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    # --- libraries ------------------------------------------------------

    @staticmethod
    def _libraries_from(body: Any) -> dict[str, str]:
        rows = body.get("content", []) if isinstance(body, dict) else body
        if not isinstance(rows, list):
            raise ValueError("Unexpected Uchiyomi libraries response format")
        return {str(lib["id"]): lib["name"] for lib in rows}

    def libraries(self) -> dict[str, str]:
        try:
            response = self.get("/api/admin/libraries")
            return self._libraries_from(response.json())
        except Exception as exc:
            logging.error("Failed to get Uchiyomi libraries: %s", exc)
            return {}

    def scan_libraries(
        self, url: str | None = None, token: str | None = None
    ) -> dict[str, str]:
        """Scan available libraries on this Uchiyomi server.

        With explicit *url* and *token* it uses them for one request only, so
        a scan of a server that is being set up works before anything is saved.
        Without them it falls back to the client's saved credentials.
        """
        if url and token:
            try:
                headers = {
                    "Accept": "application/json",
                    "Authorization": f"Bearer {token}",
                }
                response = get_http_session().get(
                    f"{url.rstrip('/')}/api/admin/libraries", headers=headers, timeout=10
                )
                response.raise_for_status()
                return self._libraries_from(response.json())
            except Exception as exc:
                logging.error("Failed to scan Uchiyomi libraries: %s", exc)
                return {}

        # No explicit credentials — fall back to saved ones
        try:
            response = self.get("/api/admin/libraries")
            return self._libraries_from(response.json())
        except Exception as exc:
            logging.error("Failed to get Uchiyomi libraries with saved credentials: %s", exc)
            return {}

    def get_recent_items(
        self,
        library_id: str | None = None,  # noqa: ARG002 — Uchiyomi keys by libraryId
        limit: int = 10,
        library_names: Collection[str] | None = None,
    ) -> list[dict]:
        """Recently added series, from the ``new`` rail of ``GET /api/home``.

        The rail is newest-first by each series' ``created`` date, and a
        series' cover is the webp at ``/img/series/{id}/thumb`` — behind
        the API token, so it goes through the image proxy like every other
        client. Filtering is by library *name*, so ``libraryId`` is mapped
        through ``libraries()``.
        """
        try:
            response = self.get("/api/home")
            body = response.json()
            series = body.get("new", []) if isinstance(body, dict) else []
            if not isinstance(series, list):
                return []
        except Exception as exc:
            logging.error("Failed to get Uchiyomi recent items: %s", exc)
            return []

        names_by_id = self.libraries()
        items = [
            {
                "title": entry.get("name") or "",
                "thumb": self.generate_image_proxy_url(
                    f"{self.url.rstrip('/')}/img/series/{entry['id']}/thumb"
                ),
                "added_at": entry.get("created", ""),
            }
            for entry in series
            if isinstance(entry, dict) and entry.get("id") and entry.get("name")
            and library_name_selected(
                names_by_id.get(str(entry.get("libraryId", ""))), library_names
            )
        ]
        return newest_first(items, limit)

    # --- accounts ---------------------------------------------------------

    def create_user(
        self,
        username: str,
        password: str,
        email: str = "",  # noqa: ARG002 — Uchiyomi accounts have no e-mail
        *,
        is_admin: bool = False,
        allow_downloads: bool = True,
    ) -> str:
        """Create a member and return the Uchiyomi user ID.

        The library grants come after the create: ``apply_invite_libraries``
        in the join flow sends the explicit list, which also closes the window
        in which a brand-new account can see everything.
        """
        payload: dict[str, Any] = {
            "username": username,
            "password": password,
            "role": "admin" if is_admin else "user",
        }
        # The create schema has no permission field, so a download ban is
        # applied afterwards with the PATCH field the schema documents.
        try:
            response = self.post("/api/admin/users", json=payload)
            data = response.json()
            user_id = data.get("id")
            if not user_id:
                raise Exception("No user ID returned from server")
            if not allow_downloads:
                self.patch(
                    f"/api/admin/users/{user_id}", json={"canDownload": False}
                )
            return str(user_id)
        except requests.HTTPError as exc:
            # The server answers with the reason: a taken name (409), a weak
            # password or a bad body (400), and SSO-only mode (403).
            body = {}
            try:
                body = exc.response.json()
            except Exception:
                pass
            code = body.get("error", "")
            message = body.get("message", str(exc))
            if code == "username_taken":
                raise Exception(f"Username '{username}' is already taken on the server") from exc
            if code == "sso_only":
                raise Exception(
                    "This Uchiyomi server signs in through single sign-on only; "
                    "accounts with a password cannot be created here"
                ) from exc
            raise Exception(f"Uchiyomi refused the user creation: {message}") from exc
        except Exception as exc:
            logging.error("Uchiyomi: failed to create user – %s", exc)
            raise

    def _is_administrator(self, account: dict[str, Any]) -> bool:
        return account.get("role") == "admin"

    def enable_user(self, user_id: str) -> bool:
        """Re-enable a suspended account (PATCH ``{"disabled": false}``)."""
        try:
            response = self.patch(f"/api/admin/users/{user_id}", json={"disabled": False})
            return self._confirms_state(response.json(), str(user_id), "disabled", False)
        except Exception as exc:
            logging.error("Failed to enable Uchiyomi user %s: %s", user_id, exc)
            return False

    def disable_user(self, user_id: str) -> bool:
        """Suspend an account (PATCH ``{"disabled": true}``).

        Uchiyomi kicks the account's sessions out at the same time, and every
        credential of a disabled account is refused until it is enabled again.
        """
        try:
            response = self.patch(f"/api/admin/users/{user_id}", json={"disabled": True})
            return self._confirms_state(response.json(), str(user_id), "disabled", True)
        except Exception as exc:
            logging.error("Failed to disable Uchiyomi user %s: %s", user_id, exc)
            return False

    def delete_user(self, user_id: str) -> None:
        """Delete the account, or raise when the server does not confirm it.

        Uchiyomi's DELETE answers 200 ``{"ok": true}``, so the generic
        ``_delete_account`` check (which needs a body to confirm state)
        cannot work here. Instead: refuse to delete an administrator,
        send the DELETE, then re-fetch the user list and confirm the
        account is gone. A 404 from the DELETE means the account is
        already gone, like the generic helper treats it.
        """
        try:
            account = self._fetch_remote_users().get(str(user_id))
            if account is not None and self._is_administrator(account):
                raise ProtectedAccountError(
                    f"Wizarr does not delete the account '{user_id}': "
                    "it is an administrator of the server"
                )
            try:
                self.delete(f"/api/admin/users/{user_id}")
            except requests.HTTPError as exc:
                if getattr(exc.response, "status_code", None) == 404:
                    self.account_was_gone = True
                    return
                detail = ""
                try:
                    body = exc.response.json() if exc.response is not None else {}
                    detail = body.get("message") or body.get("error") or ""
                except Exception:
                    detail = ""
                raise NotConfirmedError(
                    f"Uchiyomi refused to delete the account '{user_id}' "
                    f"({getattr(exc.response, 'status_code', '?')} {detail})"
                ) from exc
            if str(user_id) in self._fetch_remote_users():
                raise NotConfirmedError(
                    f"The server did not confirm that it removed the account '{user_id}'"
                )
        except Exception as exc:
            logging.error("Uchiyomi: failed to delete user %s – %s", user_id, exc)
            raise

    def update_user(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Update a member through the admin API (PATCH /api/admin/users/:id).

        Accepts the field names the OpenAPI schema documents for
        PATCH ``/api/admin/users/{id}``: ``role``, ``canDownload``,
        ``maxAgeRating``, ``libraryIds`` and ``disabled``.
        """
        response = self.patch(f"/api/admin/users/{user_id}", json=updates)
        response.raise_for_status()
        return response.json()

    def now_playing(self) -> list[dict]:
        """Uchiyomi has no shared "now watching" feed; the dashboard shows none."""
        return []

    def active_sessions(self) -> int:
        """Number of live sessions across accounts.

        ``GET /api/admin/sessions`` needs an admin-scoped token; a 403 or
        any other failure means "unknown", so report 0 and never raise —
        the health card must not 500 over a stats probe.
        """
        try:
            response = self.get("/api/admin/sessions")
            body = response.json()
            rows = body.get("content", []) if isinstance(body, dict) else body
            return len(rows) if isinstance(rows, list) else 0
        except Exception as exc:
            logging.warning("Uchiyomi active sessions: %s", exc)
            return 0

    def statistics(self) -> dict[str, Any]:
        """Lightweight dashboard statistics for the server card.

        Built from the admin user, library and session lists only — no
        per-user or per-series queries — so it stays cheap and never
        triggers a user sync.
        """
        stats: dict[str, Any] = {
            "library_stats": {},
            "user_stats": {},
            "server_stats": {},
            "content_stats": {},
        }
        try:
            libraries = self.libraries()
            stats["library_stats"] = {
                "total": len(libraries),
                "libraries": list(libraries.values()),
            }
        except Exception as exc:
            logging.warning("Uchiyomi statistics: libraries failed: %s", exc)
        try:
            users = self._fetch_remote_users()
            active = sum(1 for row in users.values() if not row.get("disabled"))
            stats["user_stats"] = {
                "total_users": len(users),
                "active": active,
                "disabled": len(users) - active,
                "active_sessions": self.active_sessions(),
            }
        except Exception as exc:
            logging.warning("Uchiyomi statistics: users failed: %s", exc)
        return stats

    def get_readonly_statistics(self) -> dict[str, Any]:
        """Health-card statistics, including the live session count.

        The base class hardcodes ``active_sessions: 0`` here, so the
        card would never see the count ``statistics()`` computes.
        """
        try:
            users = self._fetch_remote_users()
        except Exception as exc:
            logging.warning("Uchiyomi readonly statistics: users failed: %s", exc)
            users = {}
        return {
            "user_stats": {
                "total_users": len(users),
                "active_sessions": self.active_sessions(),
            },
            "server_stats": {"version": "Unknown", "transcoding_sessions": 0},
            "library_stats": {},
            "content_stats": {},
        }

    def reset_password(self, user_identifier: str, new_password: str) -> bool:
        try:
            self.patch(
                f"/api/admin/users/{user_identifier}", json={"password": new_password}
            )
            return True
        except Exception as exc:
            logging.error(
                "Uchiyomi: failed to reset password for %s – %s", user_identifier, exc
            )
            return False

    def update_user_libraries(self, user_id: str, library_ids: list[str] | None) -> bool:
        """Set which libraries the member can open.

        ``None`` sends ``null`` — every library, including ones created later.
        A list sends exactly those ids; an empty list sends ``[]``, which means
        none. Uchiyomi treats these as three different states, and the client
        keeps them apart.
        """
        try:
            self.patch(
                f"/api/admin/users/{user_id}",
                json={"libraryIds": None if library_ids is None else list(library_ids)},
            )
            return True
        except Exception as exc:
            logging.error(
                "Uchiyomi: failed to update libraries for %s – %s", user_id, exc
            )
            raise

    def update_user_permissions(
        self, user_id: str, permissions: dict[str, bool]
    ) -> bool:
        """Update the member's permissions (downloads allowed or not)."""
        allow_downloads = permissions.get("allow_downloads", True)
        try:
            self.patch(
                f"/api/admin/users/{user_id}", json={"canDownload": allow_downloads}
            )
            return True
        except Exception as exc:
            logging.error(
                "Uchiyomi: failed to update permissions for %s – %s", user_id, exc
            )
            raise

    # --- user sync ----------------------------------------------------------

    def _fetch_remote_users(self) -> dict[str, dict]:
        response = self.get("/api/admin/users")
        body = response.json()
        rows = body.get("content", []) if isinstance(body, dict) else body
        return {str(row["id"]): row for row in rows}

    def _new_user_row(self, remote_user: dict) -> User:
        return User(
            username=remote_user.get("username", ""),
            email="",
            code="empty",
        )

    def _user_sync_context(self, remote_users: dict[str, dict]) -> dict[str, str]:
        """Library id → name, for building the rows without per-user queries."""
        return self.libraries()

    def _details_for(
        self,
        account: dict[str, Any],
        library_names_by_id: dict[str, str] | None = None,
    ) -> "MediaUserDetails":
        """Standardized details for one account row of the admin user list.

        ``library_names_by_id`` (``{external_id: name}`` for this server) spares
        the lookup a library query per restricted member; ``None`` reads them.
        """
        from app.services.media.utils import (
            DateHelper,
            LibraryAccessHelper,
            StandardizedPermissions,
            create_standardized_user_details,
        )

        is_admin = account.get("role") == "admin"
        perms = account.get("perms") or {}
        allow_downloads = perms.get("canDownload") is not False
        permissions = StandardizedPermissions.for_basic_server(
            "uchiyomi", is_admin=is_admin, allow_downloads=allow_downloads
        )

        grants = account.get("libraries")
        if grants is None:
            # No grant rows: every library, including ones created later.
            library_access = None
        elif grants:
            library_access = LibraryAccessHelper.create_restricted_access(
                [str(grant) for grant in grants],
                getattr(self, "server_id", 0),
                library_names_by_id=(
                    library_names_by_id
                    if library_names_by_id is not None
                    else self.libraries()
                ),
            )
        else:
            # The explicit empty selection: nothing.
            library_access = []

        return create_standardized_user_details(
            user_id=str(account.get("id", "")),
            username=account.get("username", "Unknown"),
            email=None,  # Uchiyomi accounts have no e-mail
            permissions=permissions,
            library_access=library_access,
            created_at=DateHelper.parse_iso_date(account.get("created_at")),
            last_active=DateHelper.parse_iso_date(account.get("last_active")),
            is_enabled=not account.get("disabled", False),
        )

    def _apply_remote_user(
        self, user: User, remote_user: dict, context: dict[str, str]
    ) -> None:
        try:
            details = self._details_for(remote_user, context)
        except Exception as exc:
            logging.warning(
                f"Failed to build details for Uchiyomi account "
                f"{remote_user.get('id')}: {exc}"
            )
            return
        user.update_standardized_metadata(details)

    # --- details ------------------------------------------------------------

    def get_user(self, user_identifier: str) -> dict | None:
        try:
            accounts = self._fetch_remote_users()
            return accounts.get(str(user_identifier))
        except Exception as exc:
            logging.error("Failed to get Uchiyomi user %s: %s", user_identifier, exc)
            return None

    def get_user_details(self, user_identifier: str | int) -> "MediaUserDetails":
        user_id = str(user_identifier)
        account = self._fetch_remote_users().get(user_id)
        if account is None:
            raise ValueError(f"User {user_id} not found on the Uchiyomi server")
        return self._details_for(account)

    # --- join flow ------------------------------------------------------------

    def _do_join(
        self,
        username: str,
        password: str,
        confirm: str,
        email: str,  # noqa: ARG002 — not collected for this server type
        code: str,
    ):
        """Public invite flow for Uchiyomi accounts."""
        if not username or not USERNAME_RE.fullmatch(username) or not 2 <= len(username) <= 64:
            return False, "Username must be 2–64 characters: letters, numbers, and . _ - only."
        if not 8 <= len(password) <= 200:
            return False, "Password must be 8–200 characters."
        if password != confirm:
            return False, "Passwords do not match."

        ok, msg = is_invite_valid(code)
        if not ok:
            return False, msg

        server_id = getattr(self, "server_id", None)
        if server_id is None:
            return False, "Server configuration error"

        existing = User.query.filter(
            User.username == username, User.server_id == server_id
        ).first()
        if existing:
            return False, "User already exists."

        try:
            inv = Invitation.query.filter_by(code=code).first()

            allow_downloads = getattr(inv, "allow_downloads", True)
            if allow_downloads is None:
                allow_downloads = True

            user_id = self.create_user(
                username, password, allow_downloads=allow_downloads
            )
            if not user_id:
                return False, "Failed to create user on server"

            # Grant the libraries after the create, always with an explicit
            # setting: a brand-new member with no grant rows at all would open
            # every library. Uchiyomi tells three states apart — null (every
            # library, including future ones), [] (none) and a list (exactly
            # these). No library picked on the invite means every library,
            # the same default as Kavita has here.
            library_ids: list[str] | None = None
            if inv and inv.libraries:
                library_ids = [
                    str(lib.external_id)
                    for lib in inv.libraries
                    if lib.server_id == server_id
                ]

            self.update_user_libraries(user_id, library_ids)

            from app.services.expiry import calculate_user_expiry

            expires = (
                calculate_user_expiry(inv, server_id) if inv else None
            )

            self._create_user_with_identity_linking(
                {
                    "token": user_id,
                    "username": username,
                    "email": "",
                    "code": code,
                    "expires": expires,
                    "server_id": server_id,
                }
            )
            db.session.commit()

            return True, ""

        except Exception as exc:
            logging.error("Uchiyomi join failed: %s", exc)
            db.session.rollback()
            return False, "Failed to create user"
