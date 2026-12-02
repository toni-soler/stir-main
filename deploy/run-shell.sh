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
# Extra Spring arguments may be supplied as the container command (used by the IDAX Ledger integration for the
# platform service-token key); with no arguments the behaviour is unchanged.
exec java -jar /app/app.jar --spring.web.resources.static-locations=file:/app/public/ "$@"
