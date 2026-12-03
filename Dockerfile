FROM docker.io/weynwebworks/mailu-admin:b6744e37c7943e7371b97b751e87c93bde5519f8

# CSRF fix overlay — see README.md. Stale .pyc removal so the patched
# configuration.py is guaranteed to be the one that runs.
RUN find /app -name __pycache__ -type d -prune -exec rm -rf {} +
COPY app/mailu/configuration.py /app/mailu/configuration.py
COPY app/mailu/ui/templates/user/create.html /app/mailu/ui/templates/user/create.html

# Sieve-mediated forwarding overlay — see README.md. Relies on the __pycache__
# purge above: a stale models.pyc would shadow the patched models.py.
COPY app/mailu/models.py /app/mailu/models.py
COPY app/mailu/internal/templates/default.sieve /app/mailu/internal/templates/default.sieve

# Per-user spam allowlist + DEFAULT_SPAM_THRESHOLD overlay (2026-11-13) - see
# README.md. models.py, configuration.py and default.sieve above already carry
# their part; the migration adds user.spam_allowlist on `flask db upgrade`.
COPY app/mailu/internal/views/dovecot.py /app/mailu/internal/views/dovecot.py
COPY app/mailu/schemas.py /app/mailu/schemas.py
COPY app/mailu/ui/forms.py /app/mailu/ui/forms.py
COPY app/mailu/ui/views/users.py /app/mailu/ui/views/users.py
COPY app/mailu/ui/templates/user/settings.html /app/mailu/ui/templates/user/settings.html
COPY app/migrations/versions/7d2f1c0a9b31_spam_allowlist.py /app/migrations/versions/7d2f1c0a9b31_spam_allowlist.py

# Single sign-on through an authenticating proxy (2026-12-03) - see README.md.
# configuration.py above already carries the SSO_PROXY_* defaults; the feature
# stays off until SSO_PROXY_SECRET is set.
COPY app/mailu/ui/views/base.py /app/mailu/ui/views/base.py
COPY app/mailu/ui/templates/login.html /app/mailu/ui/templates/login.html

# Several single-sign-on identities per mailbox (2026-12-03) - see README.md.
# models.py, schemas.py, forms.py, users.py, dovecot.py and user/create.html
# above already carry their part; the migration adds user.sso_identities on a
# manual `flask db upgrade`.
COPY app/mailu/utils.py /app/mailu/utils.py
COPY app/mailu/ui/templates/sso_choose.html /app/mailu/ui/templates/sso_choose.html
COPY app/migrations/versions/9e4b6d2a7c15_sso_identities.py /app/migrations/versions/9e4b6d2a7c15_sso_identities.py

# Product name ImagiroMail (2026-12-03) - see README.md. configuration.py
# above carries the PRODUCT_NAME / SITENAME defaults.
COPY app/mailu/ui/templates/base.html /app/mailu/ui/templates/base.html
