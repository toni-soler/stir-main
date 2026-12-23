# STIR deployment operations

Single-host Docker Compose. One operator, few commands - you should not need to know any
module's internals to run these. All commands run from this directory (`stir-main`).

## Initial deploy (production)

1. Provision a host reachable at the domain you'll use, with Docker Engine + the Compose plugin
   installed and that domain's DNS A/AAAA record already pointing at it. See HOST_PROVISIONING.md
   for the full bare-VM procedure (Rocky Linux 9 and Ubuntu) if Docker is not installed yet.
2. `python scripts/initialize.py` - pins public sources, generates local secrets (once; never
   regenerates an existing secret).
3. `mkdir -p .local && touch .local/production` - the marker every other script in this directory
   checks before touching the production compose project or its volumes.
4. Create `.env` in this directory (never commit it) with at minimum:
   ```
   STIR_PUBLIC_HOSTNAME=stir.es
   STIR_PUBLIC_BASE_URL=https://stir.es
   STIR_SITE_NAME=STIR
   STIR_TENANT_CODE=stir
   STIR_ADMIN_EMAIL=you@yourdomain.example
   STIR_SUPPORT_CONTACT=you@yourdomain.example
   ```
5. `docker compose -f compose.yml -f compose.production.yml up -d`
6. Wait for health: `python scripts/status.py` until every service reads `OK`.
7. `python scripts/prod_smoke.py` - read-only check that the site is up: services ready, page and bundles
   load, protected routes refuse callers without a session. It signs no one in and writes nothing.
   (`scripts/smoke.py` is the development smoke test: it creates a role, a participant and a listing, so it
   refuses to run on a production host.)
8. Set up the backup cron job (see Backup below).

The FIRST admin account (email/tenant from `.env` above) is provisioned automatically on first
boot - this is "bootstrap instance", not "create a normal user". Every subsequent real user is
created by that admin through the Shell's own user-management screen (or
`POST /api/shell/v1/tenants/{tenant}/users`), which is "create normal user". STIR 0.5 ships no
public self-registration form - see stir-doc/VALIDATION.md's 0.5 section for why, and treat the
first public beta as invitation-only: don't publish the login URL more widely than you intend to
actually admit people.

## Co-hosting another application

The production proxy owns ports 80/443, so an application that runs on the same host (its own
Compose project) is published through it instead of starting a second proxy:

1. Attach the application's public container to this stack's network: declare `stir-prod_edge` as an
   external network in the application's Compose file.
2. Put one file per application in `.local/caddy-sites/` (never versioned). It is imported at the end of
   `deploy/Caddyfile.production`, so it can add the application's own hostname - Caddy issues and
   renews its certificate like STIR's - and, when the application talks to STIR from inside the host,
   an internal plain-HTTP site that reuses STIR's routes without publishing any port:

   ```
   app.example.org {
     encode zstd gzip
     header Strict-Transport-Security "max-age=31536000"
     reverse_proxy app-edge:8080
   }
   :8088 {
     import stir_routes
   }
   ```
3. Point the application's DNS at this host, then `docker compose -f compose.yml -f compose.production.yml up -d proxy`.

With no file in `.local/caddy-sites/`, the proxy serves STIR alone, exactly as before.

Every long-running service has `restart: unless-stopped` in `compose.production.yml`: after a reboot or a
Docker restart the stack comes back by itself. The one-shot migration and provisioning jobs run only on
`up`.

## Two-step sign-in

Off by default. To offer it on an instance:

1. `python scripts/initialize.py` (once) creates `.local/secrets/mfa_encryption_key`, which encrypts each person's
   authenticator secret at rest. **Keep it with the other secrets and never regenerate it**: with another key every
   enrolled authenticator stops working. `backup.py` does not copy `.local/secrets/`; keep a copy of that directory
   somewhere safe and separate.
2. Add `STIR_MFA_ENABLED=true` to `.env` and recreate the Shell:
   `docker compose -f compose.yml -f compose.production.yml up -d shell`.
3. Require it per workspace. There is no screen for this yet; on the host:
   `docker compose -f compose.yml -f compose.production.yml exec postgres psql -U postgres -d idax -c "update idax_core.tenant set mfa_required=true where code='<workspace code>'"`.

From then on each member of that workspace sets up an authenticator app on their next sign-in (and keeps the
one-time recovery codes it shows), then enters a code every time. The platform superuser is exempt from the forced
setup (an IDAX Core rule), so it must turn it on itself: sign in, open **My account** from the avatar and turn on
two-step sign-in. Anyone can do the same for their own account, in any workspace. `scripts/account_two_step_e2e.py`
proves it.
`scripts/two_step_sign_in_e2e.py` proves the flow against an isolated stack started with `STIR_MFA_ENABLED=true`.

## Welcome email

Off by default. When it is on, creating a LOCAL user from **Users** emails them their sign-in details, as IDAX does
(sent by the IDAX Core after the user is saved; the message is the Shell's: the address, a temporary password, the
sign-in link and where to change the password). The password
field may then be left empty: the Core generates a temporary one and only the email tells it (with welcome emails off,
an empty password is refused). The person replaces it under **My account → Change password** (at least 10
characters).

1. `python scripts/initialize.py` creates an empty `.local/secrets/mail_password`. Write the SMTP password into it
   without it ever appearing on screen or in the shell history:
   `read -rs P && printf '%s' "$P" > .local/secrets/mail_password && unset P`. It is a secret like the others:
   `backup.py` does not copy it.
2. In `.env`:
   ```
   STIR_MAIL_ENABLED=true
   STIR_MAIL_HOST=mail.example.org
   STIR_MAIL_PORT=587                  # STARTTLS; it is required unless STIR_MAIL_STARTTLS=false
   STIR_MAIL_USERNAME=admin@example.org  # the SMTP login, which is not always the address: Virtualmin, for
                                         # instance, signs admin@example.org in as admin.example.org
   STIR_MAIL_FROM=admin@example.org    # defaults to the username
   STIR_MAIL_FROM_NAME=STIR            # defaults to STIR_SITE_NAME
   STIR_MAIL_LOGIN_URL=https://...     # the link in the email; defaults to STIR_PUBLIC_BASE_URL
   STIR_MAIL_WELCOME_BCC=              # optional copy of every welcome email
   STIR_MAIL_PRODUCT_NAME=             # "Welcome to ..." in each language; defaults to STIR_SITE_NAME
   STIR_MAIL_ACCENT_COLOR=             # heading colour, #hex
   STIR_MAIL_PASSWORD_HINT=            # where the temporary password is changed, per language
                                       # ("es=Mi perfil → Cambiar contraseña|en=My profile → Change password|...");
                                       # defaults to the Shell's My account
   STIR_DEFAULT_LANGUAGE=es            # language for members with none chosen
   ```
   A front end of its own (a market built on STIR, say) points the link at itself with `STIR_MAIL_LOGIN_URL` and says
   where it changes passwords with `STIR_MAIL_PASSWORD_HINT`.
3. Recreate the Shell: `docker compose -f compose.yml -f compose.production.yml up -d shell`.

The email is sent after the user is saved; if the SMTP server cannot be reached the Core retries a few times and
logs the failure, and the user still exists (give them a password by hand then). A wrong SMTP login shows in
`docker logs <project>-shell-1` as `535 ... authentication failed`.

Every member has a language, chosen when they are created (preset to the administrator's) and changed by the member
by picking another one in the interface while signed in. The welcome email, and every later communication, is
written in it; members without one get `STIR_DEFAULT_LANGUAGE`.

The email is only sent when the account is new. Removing a user ends their membership but keeps the account and its
password, so adding them back with an empty password is refused ("this person already had an account"): set a
password for them instead. `scripts/welcome_email_e2e.py`
proves the flow against an isolated stack with the test-only mailbox `deploy/compose.mail-sink.yml`.

## Service clients

Off by default. With `STIR_SERVICE_AUTH_ENABLED=true` (in `.local/production`'s environment, like the mail settings)
the Shell issues client-credentials tokens (`POST /api/service-auth/token`) with its own service key pair,
`.local/secrets/service_private_key` and `service_public_key.pem` (generated once by `initialize.py`, never the people's
JWT key), and accepts those addressed to itself (audience `idax-shell`). People's sign-in is unchanged.

The only use today is **member notices** (idax-shell `docs/MEMBER_NOTICES.md`): a service, such as a market co-hosted
on the same platform, asks the Shell to email one member of a workspace without ever learning the address. Links in
those emails may only point to `STIR_MEMBER_NOTICE_LINK_ORIGINS` (comma-separated, e.g. `https://market.example`).
Mail must be on (Welcome email above).

A client is provisioned per workspace with the vendored script, through Core's own functions; the secret is generated
on the host and only its BCrypt hash reaches the database:

```sh
PG=<project>-postgres-1 CLIENT_ID=<client> TENANT_ID=<workspace id> AUDIENCE=idax-shell \
  PERMISSIONS=shell.member-notices.send SECRET_FILE=<path> [SECRET_MODE=644] sh vendor/idax-shell/scripts/service_client.sh
```

Running it again changes nothing. To stop a client, revoke its grant or credential (`idax_core.service_principal_revoke_grant`
/ `_revoke_credential`). `scripts/member_notices_e2e.py` proves the boundary on an isolated stack with Mailpit.

## Identity verification

Optional and off (stir-doc `IDENTITY_VERIFICATION.md`). `initialize.py` has already created its two secrets, `identity_keyring` and `identity_engine_token`. To install it:

```sh
touch .local/identity                 # deploy.py, status.py, backup.py and restore.py now include deploy/compose.identity.yml
python scripts/deploy.py --prod
```

By hand, add `-f deploy/compose.identity.yml` after the other files. Then each community names who runs it and switches it on. Optional periods for `.env` are in `deploy/identity.env.example`.

- **For real people, keep the keys in OpenBao:** follow stir-doc `OPENBAO_KYC_INTEGRATION.md` (`scripts/openbao_kyc.py`), then `touch .local/identity-openbao` and deploy. With both files present every script uses both overlays. Before opening, go through stir-doc `docs/security/kyc-production-checklist.md`.
- With a keyring instead: keep a copy of `.local/secrets/identity_keyring` off the host, **apart from the database backups**. Without it every credential is void; with it and a backup, document numbers can be guessed.
- `backup.py` leaves identity pictures and their keys out. **Exclude the `identity_evidence` volume from host snapshots yourself.**
- Before uninstalling, use *Delete every picture now* in each community: without the overlay nothing cleans that volume.
- The engine needs up to 1.5 GB of memory while it works, and about 700 MB of disk. `stir` itself is limited to 1.5 GB and never swaps, so leave the host that much.
- A proxy of your own in front of Caddy must not write request bodies to disk: nginx does by default (`proxy_request_buffering off; proxy_max_temp_file_size 0;`).
- Processing faces needs a legal basis and a data protection impact assessment. Do them first.

## Status

`python scripts/status.py` - per-service health, disk space, Postgres/object-storage
reachability, backup count. Read-only.

## Update to a new version

`python scripts/update.py --prod` (or no `--prod` for the dev stack) is the one-command path
after a fix lands upstream (in stir-main itself, stir-frontend, stir-backend, or a public
vendor source pinned in `upstream.lock.json`): `git pull --ff-only` on this repo and every
sibling repo present next to it (`stir-frontend`, `stir-backend`, `stir-doc`) → re-run
`initialize.py` (re-pins `vendor/` to whatever `upstream.lock.json` now says, self-healing a
stale checkout, and reapplies the reviewed patches) → `deploy.py [--prod]`. Refuses to pull over
any repo with uncommitted tracked changes (untracked files, e.g. review notes, don't block it).
In production it reads `STIR_PUBLIC_BASE_URL` from `.env` and the post-deploy check is the read-only
`prod_smoke.py` against the real site: no sign-in, no role, user or listing is created.

`python scripts/deploy.py --prod` (or no `--prod` for the dev stack) alone - skip the git
pulls/re-pin and just rebuild+redeploy whatever is already checked out - builds, recreates
services, waits for health, runs a non-destructive smoke check, and automatically rolls back to
the previous images if either check fails. Never touches volumes.

## Backup

`python scripts/backup.py` - Postgres dump (all schemas) + object storage archive, timestamped
under `.local/backups/`, retaining the last 14 runs by default (`--keep N` to change). Cron
example (daily at 03:15):
```
15 3 * * * cd /path/to/stir-main && python3 scripts/backup.py >> .local/backups/backup.log 2>&1
```
Private browser signing keys are never part of any backup - they never leave the browser.

**`backup.py` does not copy `.local/secrets/`.** Copy that whole directory off the host, somewhere safe and
separate, after `initialize.py` first creates it and again whenever a file in it changes. It holds the database and
service passwords, the session signing keys and `mfa_encryption_key`, which encrypts every enrolled authenticator
secret: restore the data on a new host without the same key and everyone's authenticator codes stop working (see
Two-step sign-in). A backup and its secrets are useless apart; keep them both.

## Restore

`python scripts/restore.py .local/backups/<timestamp>` - **destructive**, replaces all current
data. In production it requires typing the compose project name (`stir-prod`) to confirm; `--yes`
alone is not honored there, so a copy-pasted dev command can never silently wipe live data.
On a new host, put the saved `.local/secrets/` in place **before** the first `initialize.py` (it keeps existing
secrets and only creates missing ones), so the restored data is read with the keys it was written with.

## Logs

`docker compose -f compose.yml -f compose.production.yml logs -f <service>` for one service, or
omit `<service>` for all. Docker's own log rotation is configured per-service (see compose.yml) so
logs never grow unbounded on disk.

## Rollback

Automatic as part of `deploy.py` on a failed health/smoke check. To roll back manually to
whatever `deploy.py` last tagged as `previous`:
```
for s in shell stir stir-ui ostris ostris-ui ledger ledger-ui; do
  docker tag stir-rollback/$s:previous stir-prod-$s
done
docker compose -f compose.yml -f compose.production.yml up -d --no-build
```

## Disaster test

Before trusting this in production, `python scripts/backup_restore_e2e.py` against the
development stack proves the actual round trip (create data+photo -> backup -> destroy both
volumes -> restore -> verify byte-identical). See stir-doc/VALIDATION.md for the last executed
run's evidence. Re-run it if the volume/storage architecture ever changes.
