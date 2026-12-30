# Fork changes vs upstream `main`

This fork is **wizarrrr/wizarr + the Uchiyomi server type** (and the
small fixes that made it work end-to-end). Everything else is upstream.

Base: upstream `main` @ `2909891be` ("fix: link preview of invites in
chat apps, and names with special characters (#1610)").

## What is different from upstream `main`

### Added: Uchiyomi as a server type

- `app/services/media/uchiyomi.py` — `UchiyomiClient` (JSON REST,
  `Authorization: Bearer <uy_ token>`). Accounts, enable/disable,
  library grants and permissions use the documented OpenAPI field
  names (`username`/`password`/`role`, `libraryIds`, top-level
  `canDownload`).
- Connection check `check_uchiyomi()` in `app/services/servers.py`
  (setup-form help text / default URL `http://192.168.1.10:60151`,
  `uy_` token help).
- Guest wizard steps in `wizard_steps/uchiyomi/` (`01_intro.md`,
  `02_install.md`, `99_tips.md`).
- Logo `app/static/img/svg-logos/uchiyomi.png` and brand colour
  `--color-uchiyomi: #7c5cff` in `app/static/src/style.css`.

### Fixed: recently-added covers (Uchiyomi)

- `UchiyomiClient.get_recent_items()` reads the `new` rail of
  `GET /api/home`; covers are `/img/series/{id}/thumb` through the
  image proxy. Previously the widget fell back to "No recent content".
- `ImageProxyService.get_server_headers()` now re-attaches a
  `Bearer` token for `uchiyomi` (covers were 401 → proxy 502).

### Fixed: image-proxy auth for CWNG and Kavita

- `cwng` → `Authorization: Bearer <service token>`.
- `kavita` → `x-api-key` header plus an `apiKey` query param
  re-signed per fetch (`get_server_params`), since Kavita's
  `/api/Image/*` actions bind that parameter.
- `KavitaClient.get_recent_items()` reads
  `POST /api/Series/recently-added-v2`; covers are
  `/api/Image/series-cover` through the image proxy.
  (CWNG stays `[]` by design: service tokens are scoped to
  `/api/v1/admin/users` only, so no books endpoint is reachable.)

### Tests

`tests/test_uchiyomi_client.py`, `tests/test_kavita_recent_items.py`,
and image-proxy / widget / wizard-seed coverage for the above.

## Docker image

Upstream publishes `ghcr.io/wizarrrr/wizarr` (`:dev`, `:latest`,
`:vYYYY.M.D`). This fork publishes its own image from the
`wizarr-custom` branch:

- `ghcr.io/nicktn4/wizarr:wizarr-custom` — latest build of this branch
- `ghcr.io/nicktn4/wizarr:latest` — same as `wizarr-custom`; every push
  to this branch updates it
- `ghcr.io/nicktn4/wizarr:wizarr-custom-<short-sha>` — that exact build

Use the `latest` tag (or `wizarr-custom`) in your compose instead of
`ghcr.io/wizarrrr/wizarr`:

```yaml
  wizarr:
    image: ghcr.io/nicktn4/wizarr:latest
    container_name: wizarr
    networks:
      mediarrnetwork: null
      revproxy: null
    volumes:
      - ./wizarr/data:/data
    environment:
      - PUID=${PUID}
      - PGID=${PGID}
      - TZ=${TZ}
      - DISABLE_BUILTIN_AUTH=true
      - TRUST_PROXY_HEADERS=true
```

Keep the same volume — the database is preserved; the image runs
migrations on startup. The `uchiyomi` service itself
(`ghcr.io/angelosha/uchiyomi`) is unchanged and is not part of this
image.
