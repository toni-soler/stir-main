#!/bin/sh
set -eu
export IDAX_LOCAL_DEMO_PASSWORD="$(cat /run/secrets/login_password)"
export DATABASE_PASSWORD="$(cat /run/secrets/runtime_password)"
# Encrypts TOTP secrets at rest; only read by the Core when two-step sign-in is enabled (IDAX_SECURITY_MFA_ENABLED).
if [ -s /run/secrets/mfa_encryption_key ]; then export IDAX_SECURITY_ENCRYPTION_KEY="$(cat /run/secrets/mfa_encryption_key)"; fi
# Welcome emails (IDAX_MAIL_ENABLED): the SMTP password is a secret file, never an environment value in compose. The
# JavaMail switches are passed as arguments, since a map key such as mail.smtp.auth does not bind reliably from env.
if [ "${IDAX_MAIL_ENABLED:-false}" = "true" ]; then
  if [ -s /run/secrets/mail_password ]; then export SPRING_MAIL_PASSWORD="$(cat /run/secrets/mail_password)"; fi
  set -- "--spring.mail.properties.mail.smtp.auth=${STIR_MAIL_SMTP_AUTH:-true}" \
    "--spring.mail.properties.mail.smtp.starttls.enable=${STIR_MAIL_STARTTLS:-true}" \
    "--spring.mail.properties.mail.smtp.starttls.required=${STIR_MAIL_STARTTLS:-true}" "$@"
fi
# Service clients (STIR_SERVICE_AUTH_ENABLED): issue client-credentials tokens with the dedicated service key pair and
# accept those addressed to the Shell itself (audience idax-shell, member notices). People's tokens are unaffected:
# Core picks the validator by the token's issuer.
if [ "${STIR_SERVICE_AUTH_ENABLED:-false}" = "true" ]; then
  set -- --idax.service-auth.issuer-enabled=true --idax.service-auth.validation-enabled=true \
    --idax.service-auth.accepted-audience=idax-shell --idax.service-auth.issuer=idax-service \
    --idax.service-auth.private-key-location=file:/run/secrets/service_private_key \
    --idax.service-auth.public-key-location=file:/run/secrets/service_public_key \
    "--idax.shell.member-notices.link-origins=${STIR_MEMBER_NOTICE_LINK_ORIGINS:-}" "$@"
fi
# Extra Spring arguments may be supplied as the container command (used by the IDAX Ledger integration for the
# platform service-token key); with no arguments the behaviour is unchanged.
exec java -jar /app/app.jar --spring.web.resources.static-locations=file:/app/public/ "$@"
