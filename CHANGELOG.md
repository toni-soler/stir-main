# Changelog

## Identity verification: a closed cage and keys in OpenBao

The engine's network has no address of the host any more (its SSH could be reached) and no `/dev/shm`; `stir`, with the overlay, is read-only, without capabilities, swap or dumps. `deploy/compose.identity-openbao.yml` (`touch .local/identity-openbao`) and `scripts/openbao_kyc.py`: set up beside other tenants of the instance, credentials that travel wrapped, rotation, retirement and incident switches. `identity_keys.py hand-over`. `openbao_kyc_e2e.py`, `identity_redteam_e2e.py`, `openbao_test_server.py`.

## Identity verification overlay

`deploy/compose.identity.yml` (opt-in: `touch .local/identity`) adds the isolated `identity-engine`, its internal network and the evidence volume. `initialize.py` creates the keyring; `identity_keys.py` rotates it. `backup.py` never contains identity pictures or their keys. `compose_files.py` decides the compose files for deploy, status, backup and restore. `identity_e2e.py`, `identity_browser.py`.

## Turn on your own two-step sign-in from My account

The idax-shell pin moves to the release with **My account** (`/api/shell/v1/me/mfa`): anyone, the platform superuser included, turns on their own two-step sign-in, gets one-time recovery codes, and turns it off with the password and a code. The Core never forces it on a superuser, so this is how that account is protected. `scripts/account_two_step_e2e.py`.

## Two-step sign-in can be turned on per instance

`initialize.py` creates `.local/secrets/mfa_encryption_key` (32 random bytes, base64; never regenerated), the Shell receives it as a secret, and `STIR_MFA_ENABLED=true` in `.env` turns two-step sign-in on (off by default: nothing changes until then). A workspace then requires it through its `mfa_required` flag. DEPLOYMENT.md, "Two-step sign-in" (and its "Status" heading, lost in the previous change, is back); `scripts/two_step_sign_in_e2e.py`.

## Platform administrator refusal E2E

`scripts/platform_admin_refusal_e2e.py`: the superuser's write is refused with 403 `PLATFORM_ADMIN_NOT_PARTICIPANT` (never a 500) while the workspace owner's succeeds; in the browser the superuser sees the notice and the owner does not.

## Production: restart after a reboot; co-hosted applications behind the same proxy

No service had a restart policy: after a reboot or a Docker restart a production stack stayed down until someone ran it again. Every long-running service now has `restart: unless-stopped` in `compose.production.yml`; the one-shot migration and provisioning jobs do not. The production Caddyfile keeps STIR's routes in a `stir_routes` snippet and imports `.local/caddy-sites/*.caddy` (never versioned), so another application on the same host can publish its own hostname, with its own certificate, and reach STIR internally. With no file there, nothing changes. DEPLOYMENT.md, "Co-hosting another application".

## Every browser script passes against an isolated stack; WebAuthn follows the public URL

The fourteen browser scripts that used to hardcode the shared stack's address had silently drifted from the UI and the security model. All of them, with the four that already ran, now pass together against an isolated stack:

- labels are matched by their start (`scripts/browser_ui.py` `field()`), since a required marker or a hint follows the label text;
- a new listing is saved with "Guardar y añadir fotos" and left with "Listo";
- reference publishers and market-integrity deciders are made workspace administrators, the community authority while ordinary governance is off, as the HTTP E2E scripts already did;
- the electorate is built before ordinary governance is switched on;
- `browser-smoke.py` publishes as an ordinary member (who joins as a STIR participant through the role template), since a platform administrator cannot write STIR data since V17;
- `public_pilot_browser_smoke.py` renders its own test images (`browser_ui.test_images`);
- a failed run prints what each page showed (`browser_ui.explain`).

`compose.yml` now passes `STIR_WEBAUTHN_RP_ID` (default `localhost`) and `STIR_WEBAUTHN_ALLOWED_ORIGINS` (default: the public URL) to `stir` and `governed-verifier`; `compose.production.yml` requires `STIR_PUBLIC_HOSTNAME` as the relying-party id and gives `governed-verifier` the public URL. Before this, the backend's defaults (`localhost`, `http://localhost:8089`) applied everywhere, so hardware keys for the Seven Keys were rejected on any other host, stir.es included.

## E2E scripts honour STIR_TEST_URL

Sixteen scripts hardcoded `http://localhost:8089`, the shared local stack's address, instead of `smoke.BASE`: run against an isolated stack, their browser went to whatever answered on the shared port. They now all use `smoke.BASE`. The WebAuthn origin the relying party accepts stays configurable on its own (`STIR_WEBAUTHN_ORIGIN`). `scripts/test_e2e_targets.py` fails if a script hardcodes the shared address again.
## STIR role templates

`deploy/extensions.json` declares STIR's roles as module role templates (idax-shell `docs/MODULE_ROLE_TEMPLATES.md`): Participante STIR (default for new members: the 16 `stir.*` permissions of ordinary use and the 7 osTRIS ones to sign exchanges), Revisor de casos, Moderación, Publicación de referencias and Electorado. The idax-shell pin moves to the release that keeps them in every workspace. `scripts/role_templates_e2e.py` and `scripts/role_templates_browser.py` prove a new workspace and a new member need no hand-made role, a disabled template role is given to nobody, existing members get it on request, and a template role is renamed but never deleted or duplicated.

## User manual browser check

`scripts/manual_browser_check.py` opens the user manual from the STIR tabs in a real browser and checks its chapters, styles and print layout, that every screenshot loads, and that the English copy is one link away. `scripts/manual_screenshots.py` builds an isolated synthetic community and takes the manual's screenshots from the real UI in Spanish and English; rerun it whenever an MVP changes those screens.

## Agreement cases E2E and osTRIS resolution pin

`scripts/agreement_cases_e2e.py` (50 checks) and `scripts/agreement_cases_browser.py` prove cases end to end against a real osTRIS, including an adjudicated reversal signed by two reviewers. The osTRIS pin moves to the commit with the resolution authority and basis surface.

## feat: IDAX Shell with two-step sign-in and per-operation approvals

The Shell pin moves to `449dcc9` (idax-shell `main`, built on IDAX Core Runtime 0.5.0):

- The Shell login screen supports two-step sign-in: authenticator or recovery code, and forced
  setup with one-time recovery codes when a workspace requires it. Wrong, reused and expired
  codes are explained; no session exists before the flow completes.
- MFA outcomes are relayed with stable codes instead of a bare 500.
- `POST /api/shell/v1/tenants/{tenantId}/operation-approvals` issues a short-lived approval for
  exactly one operation after a fresh authenticator code (members of that workspace only). STIR's
  device panel uses it when osTRIS requires an approval for device changes.

Two-step sign-in stays off unless `IDAX_SECURITY_MFA_ENABLED=true` and
`IDAX_SECURITY_ENCRYPTION_KEY` (32 bytes, base64) are configured for the Shell service; the
osTRIS approval requirement stays off (`OSTRIS_SECURITY_CREDENTIAL_APPROVAL_REQUIRED`).

Requires stir-backend with the governed-verifier boundary (V20/V21) merged: the governed-verifier
service in this deployment cannot be provisioned without it.

## security: osTRIS 0.5.0 and IDAX Core Runtime 0.5.0; the osTRIS application-surface patch is retired

osTRIS 0.5.0 ships the public application surface itself (discovery, participant activation,
credential management, transaction status), so `patches/ostris-0.4-public-application-surface.patch`
is removed; the reviewed migration-switch patches for osTRIS and Ledger remain.

This also closes a finding in that surface: osTRIS recorded no owner for a controller and
authorised credential add/revoke on the tenant-wide `OSTRIS_CREDENTIAL_MANAGE` permission alone,
so a participant calling osTRIS directly through the public proxy could add a key to, or revoke a
device from, another participant's controller. osTRIS now records the owner at activation and
checks it on every credential change, independently of permissions and superuser status.

Operational consequences of upgrading an existing deployment:

- osTRIS migrations V6 (controller ownership) and V7 (operation-approval consumption) run.
- Controllers created before the upgrade have no recorded owner and are locked for device
  management (`CONTROLLER_OWNERSHIP_UNASSIGNED`): their participants keep signing with their
  existing devices but cannot add or revoke one until the participant is re-provisioned.
- `ostris.security.credential-approval.required` stays off: requiring an authenticator code for
  device changes needs two-step sign-in enabled and the matching Shell/STIR versions.

## fix: MinIO registry dead again (quay.io), switched to a maintained fork

The previous fix (switching `minio/minio` from `docker.io` to `quay.io`, 2026-09-24) was
already obsolete the same day: MinIO Inc. archived the upstream repo (2026-04) and then pulled
the compiled binaries from both `docker.io` and `quay.io` entirely (2026-09-11 / 2026-09-24) -
not a registry migration this time, a full retirement of free binary distribution in favor of
their commercial AIStor product. `quay.io/minio/minio` now returns `401 Unauthorized` on every
tag, with no anonymous-login workaround (confirmed: authentication credentials for that
repository are not publicly available at all).

`compose.yml`'s `minio` service now pulls `pgsty/minio` instead - a maintained AGPLv3 fork of
MinIO CE (github.com/pgsty/minio, the Pigsty project) that continues building and publishing the
same upstream source after the archival, still anonymously pullable. Verified as a true drop-in
before switching: runs as root by default and `/data` pre-exists in the image, matching this
compose file's existing `deploy/run-minio.sh` (`exec minio server /data ...`) exactly, unlike
`bitnamilegacy/minio` (also tried, rejected - runs as a non-root user with no `/data` directory
by default, which this compose file's entrypoint override doesn't accommodate). No fork tag
matches the old pin (`RELEASE.2025-04-08T15-41-24Z`; the fork only republishes from 2026-02
onward), so this also bumps the running MinIO CE version, not just the registry. Pinned by
digest rather than tag, since this is a third-party rebuild rather than the official image.
Verified by bringing the full `docker compose up -d --build` stack up healthy against it.

## fix: proxy healthcheck always failed in production

`compose.yml`'s `proxy` healthcheck hits `http://localhost:8088/actuator/health/readiness` -
correct for the dev Caddyfile's `:8088` site block, but `Caddyfile.production` only ever defines
`{$STIR_PUBLIC_HOSTNAME}` on 80/443. `compose.production.yml` never overrode it, so Caddy was
unconditionally "unhealthy" in every production deploy regardless of actual health - found
2026-09-24 when a redeploy's `deploy.py` health wait looked stuck for over an hour against an
otherwise fully working stir.es. `compose.production.yml` now checks Caddy's own admin API
instead (`127.0.0.1:2019/config/` - not `localhost`, which failed to resolve inside the Alpine
container in testing), present regardless of which site blocks are configured. Verified the exact
wget command against a real `caddy:2.9-alpine` container.

## One-command update: `scripts/update.py`

Every upstream pin bump so far meant hand-running the same sequence on the target host: `git
pull` this repo and every sibling repo, re-fetch/checkout whichever `vendor/` clone(s) moved to a
new pinned commit (`initialize.py` only ever verified a pin, it never updated a stale one - the
exact "idax-shell: wrong upstream commit" failure hit deploying the previous entry's fixes), then
`deploy.py`. `initialize.py` now self-heals a stale vendor checkout to whatever `upstream.lock.json`
currently pins (discarding only its own previously-applied patch state, never real work - the
reviewed patches get reapplied fresh right after). New `scripts/update.py` chains the whole
sequence: pull stir-main + present siblings (refusing over any uncommitted tracked change) →
`initialize.py` → `deploy.py [--prod]`, deriving the production smoke check's target URL/login
from `.env` instead of requiring them exported by hand.

## Upstream pin bump: fixes found in the first real E2E review of stir.es

Real browser E2E testing against production stir.es (see stir-doc/manual-usuario/) found several
bugs and gated `deploy/extensions.json`'s `ledger` entry behind `"requiredPermission":"LEDGER_READ"`
(hides the module card from users who can't use it - idax-shell's `ExtensionController` now
filters by the caller's effective permissions; an entry without `requiredPermission` stays
visible to everyone, unchanged). `upstream.lock.json` bumped to the commits carrying the fixes:

- `idax-shell` -> `f2c92b1`: the active tenant never reached module extensions (Ledger's Proofs
  rejected every call with "Tenant context is required"); the Users editor could change a user's
  display-only "role" label without ever granting real permissions (the actual grant, a separate
  roleIds assignment, had no UI at all until now); the extension manifest gained permission
  filtering.
- `idax-ledger` -> `ca17714`: Overview/Nodes/Ledgers/Transactions crashed or 500'd with every
  network disabled instead of showing an empty state; the 403 error vocabulary was English-only
  even under the Spanish locale.
- `ostris` -> `5c0d1d2`: opening osTRIS left the whole Shell blank (a second, bundled copy of
  React broke hooks) - now consumes Shell's shared React instance, same as Ledger already did.

Also bumps to `stir-frontend` (separate repo, not upstream-pinned) for the same review's
Marketplace/negotiations contrast and first-publication-flow findings - see its own CHANGELOG.

Verified against the full rebuilt dev stack: `smoke.py` and `multitenant.py` both PASS.

## smoke.py: configurable login email for production

DEPLOYMENT.md's "Initial deploy (production)" step 7 instructs running `python scripts/smoke.py`
against a real production deployment, but the script hardcoded the dev bootstrap login
(`admin@stir.test`) with no way to override it - it could never actually pass against a real
`.env` with a different `STIR_ADMIN_EMAIL`, making that step silently wrong for any real
deployment. Added `STIR_TEST_LOGIN_EMAIL` (defaults to `admin@stir.test`, so the existing dev
flow and README.md's quick start are unaffected). Still needs `STIR_TEST_URL` set to the real
public HTTPS origin in production - `http://localhost:8089` (the dev-only proxy port) is never
published by `compose.production.yml`.

## Secret file permissions fix (real Linux deployment)

On a real Linux host, `scripts/initialize.py` generated `.local/secrets/*` at mode 0600. Docker
Compose (non-Swarm) `secrets:` bind-mounts that exact host file into a container's
`/run/secrets/<name>`, preserving host permissions - and `shell`/`stir`/`ostris`/`ledger` each run
as non-root (`USER 10001` in their Dockerfiles), a different UID than whichever host user ran
`initialize.py`. Result: `cat: /run/secrets/runtime_password: Permission denied` inside those
containers, surfacing as a Postgres `SCRAM-based authentication, but no password was provided`
crash loop - reproducible on Rocky 9, and identically on any real Linux host (this is plain POSIX
file permissions, not SELinux or Rocky-specific; a Windows/macOS Docker Desktop dev clone never
hits it because `initialize.py` skips `chmod` entirely off POSIX). Fixed by generating these
secret files at 0644 instead of 0600 - re-running `initialize.py` re-applies the new mode to
already-generated files without changing their values. Verified the exact permission behavior
(0600 denied, 0644 allowed for a non-owning UID) in a real Linux container.

## MinIO image source fix

`docker.io/minio/minio` now denies anonymous pulls of the pinned `RELEASE.2025-04-08T15-41-24Z`
tag (`pull access denied ... repository does not exist or may require 'docker login'`) - MinIO
moved distribution to `quay.io/minio/minio`, same official image and tag. `compose.yml`'s `minio`
service now pulls from `quay.io/minio/minio:RELEASE.2025-04-08T15-41-24Z` instead. Verified by
pulling the corrected image and bringing `minio`+`postgres` up healthy against it. Affects both
the dev stack and the production overlay, since `compose.production.yml` does not override the
`minio` service.

## Host provisioning documentation

New `HOST_PROVISIONING.md`: the bare-VM prerequisite step before DEPLOYMENT.md's "Initial deploy
(production)" - installing Docker Engine + the Compose plugin, opening the firewall, and (Rocky
Linux 9-specific) the SELinux relabel `compose.production.yml`'s read-only Caddyfile bind mount
needs under Enforcing. Documents Rocky Linux 9 as the primary target with Ubuntu 22.04/24.04
noted wherever the procedure differs. No product/runtime change. DEPLOYMENT.md step 1's dangling
"(see DNS section below)" reference (no such section existed) now points here instead.

## Upstream 0.4 baseline

Pinned the reproducible public stack to IDAX Core Runtime, IDAX Shell, IDAX Ledger and osTRIS 0.4.0. Shell 0.4 now provides the generic manifest-driven extension and session-permission contracts, so both temporary Shell patches were removed after reverse-application equivalence checks against the exact public tag. The reviewed Ledger migration switch and osTRIS migration/public-application-surface patches remain because those capabilities are not part of their 0.4 releases.

## 0.3.0-SNAPSHOT

`compose.yml`: `stir` service gains `OSTRIS_BASE_URL` and now depends on `ostris` being healthy (it calls osTRIS's HTTP API directly at runtime, as the sole gateway - see OSTRIS_INTEGRATION.md in stir-doc). New `scripts/economic_exchange_e2e.py` (HTTP: OFFER and WANTED direction, reconciliation, idempotency, a real credit-floor policy rejection) and `scripts/economic_browser_smoke.py` (two real Playwright browser sessions, each generating and holding its own Ed25519 key) prove the full economic exchange end to end against the real running stack. `stir` schema now migrates through V3 (economic exchange). `vendor/ostris` synced from the separate `github-public/ostris` repository's 0.3 working tree (discovery/provisioning/status endpoints) so the Docker build includes them - `vendor/ostris` remains read-only reproducibility only, never edited directly.

## 0.2.0-SNAPSHOT

New `scripts/marketplace_e2e.py` (HTTP) and `scripts/marketplace_browser_smoke.py` (two real Playwright browser sessions) prove the marketplace flow end to end: publish, discover, propose, counter, accept, Agreement + AgreementSnapshot, third-party/foreign-tenant denial. `docker compose build --no-cache` and empty-volume `up -d` re-verified against the 0.2 backend/frontend; `stir` schema now migrates through V2 (marketplace). No compose/deploy changes were needed - the existing module-migrations volume mount and healthcheck-gated startup already covered it.

## 0.1.0-SNAPSHOT

Initial public marketplace foundation; development preview.
