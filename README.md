# Recovered source of the deployed mailu-admin image

`app/` is the `/app` tree extracted on **2026-07-06** from the running pod
`mailu-admin-7b6cbf9869-tgkss` (namespace `mailu-mailserver`, cluster `gke-shared`),
i.e. the exact code of the deployed image:

    weynwebworks/mailu-admin:b6744e37c7943e7371b97b751e87c93bde5519f8

The original build source (git commit `b6744e37…`) is not present in the
Archipel/Mailu clone — it was most likely only on a machine that is no longer
available. This branch is the authoritative reference for what runs in
production; `__pycache__` directories were excluded, everything else is
verbatim.

## CSRF patch (Dockerfile in this directory)

Incident 2026-07-06 (mthotelstore.be quota edit "does nothing"): the admin UI
signs form CSRF tokens with a 1-hour lifetime (flask-wtf default) while the
login session lives 24 h. Submitting a form from a page older than 1 h
returns HTTP 200, re-renders the form with the submitted values, saves
nothing and shows **no error** (`hidden_tag()` errors are never rendered).

The overlay image built by `Dockerfile` fixes this on top of the deployed
image, without rebuilding from (lost) source:

1. `mailu/configuration.py` — `WTF_CSRF_TIME_LIMIT: None`: the CSRF token no
   longer has its own expiry; it stays valid for the lifetime of the session
   (24 h), after which the login redirect makes the failure visible anyway.
2. `mailu/ui/templates/user/create.html` (also used by user edit) — renders
   `form.csrf_token.errors` as a visible alert, so any residual CSRF failure
   is no longer silent.

Build & deploy:

    podman build -t weynwebworks/mailu-admin:b6744e37-csrf1 .
    podman push weynwebworks/mailu-admin:b6744e37-csrf1
    kubectl -n mailu-mailserver set image deploy/mailu-admin \
        admin=weynwebworks/mailu-admin:b6744e37-csrf1

Verify after rollout (from inside the admin pod): POST the user-edit form
with a garbage `csrf_token` — the re-rendered page must contain an
`alert-danger` block; a POST with a fresh token must still 302 to the user
list.

## Sieve-mediated forwarding patch (2026-08-31)

Forwarding moved out of Postfix alias expansion and into the per-user sieve, so a
spam verdict can gate the forward. An alias has no Junk folder, so previously spam
addressed to a forwarder was relayed off-platform under our own IP — the traffic
that got the Mailgun account disabled on 2026-08-25.

Two files:

- `app/mailu/models.py` — `User.resolve_destination` returns only the local mailbox
  for a forwarding user, so Postfix delivers locally instead of expanding to the
  off-platform address.
- `app/mailu/internal/templates/default.sieve` — a `redirect` per destination, plus
  `keep` when `forward_keep`, placed **after** both the spam stage and the `X-Virus`
  check.

The ordering is load-bearing. RFC 5228 §4.4: `discard` cancels only the *implicit*
keep, not an explicit `redirect`. With the forward block above the virus check, an
infected message would be redirected onward and only the local copy dropped.

Why patched here rather than built from `master`: the fork's master is roughly five
years ahead of this image (`models.py` alone differs by 1923 lines, and master
carries an `sso/` package this tree does not have), so building from it would put
five years of unrelated change in front of all mail. The deployed `default.sieve`
and `resolve_destination` are functionally identical to master's for the parts being
changed, so the patch applies cleanly to this tree. The equivalent change on master
(`a72a2a2e`) carries unit tests for the spam-then-virus-then-redirect ordering.

Verified before deploy: the rendered sieve for all 18 forwarding users compiles
under `sievec` in the live imap pod — 18/18.

Image: `europe-west1-docker.pkg.dev/shared-199814/tools/mailu-admin:b6744e37-csrf1-sieve1`
Revert: re-pin `admin.yaml` to `weynwebworks/mailu-admin:b6744e37-csrf1`.

## Per-user spam allowlist + DEFAULT_SPAM_THRESHOLD (2026-11-13)

Deployed as `europe-west1-docker.pkg.dev/shared-199814/tools/mailu-admin:b6744e37-csrf1-sieve1-allow1`
together with `mailu-imap:git-1b4509e1-allow1` (`core/dovecot/Dockerfile.overlay` on
branch `feat/spam-allowlist`) and rspamd's `milter_headers.conf` custom routine
`x-mailu-dmarc` (servertools `mailu/rspamd-local-d/`).

- `user.spam_allowlist` (migration `7d2f1c0a9b31`; **run `flask db upgrade` by hand**:
  this image does not migrate on start). Edited on the user settings page, one
  address or domain per line; `User.normalize_allowlist_entry` refuses anything that
  could break out of a sieve string.
- `default.sieve` skips the Junk rule when From is allowlisted **and** the message
  carries `X-Mailu-DMARC: pass …`. rspamd sets that header after stripping every copy
  the message arrived with. Authentication-Results is deliberately not parsed: its spf
  clause quotes the sender-controlled envelope sender.
- `POST /internal/dovecot/allowlist/<add|remove>/<user>`: called by the imapsieve
  hook (moved out of Junk = add, into Junk = remove). Signed with HMAC-SHA256 under
  `hmac(SECRET_KEY, "mailu-allowlist")`, 5-minute window; /internal itself has no auth.
- `DEFAULT_SPAM_THRESHOLD` (env, default 80) for new users; prod sets 40 in
  `mailu-config`.

## Single sign-on through an authenticating proxy (2026-12-03, ImagiroMail)

Our Mailu fork goes by the working name **ImagiroMail** from here on; image and
deployment names are unchanged.

Mailu 1.8 can only check its own stored passwords. This overlay adds a login that
trusts an authenticating proxy (oauth2-proxy in front of Kanidm), the same
pattern as `shared-hosting-k8config/odoo/oauth2-proxy/`. Upstream Mailu got a
comparable feature in 2.0 (`PROXY_AUTH_*`); ours differs on purpose: it needs a
shared secret instead of an IP allowlist, and it never creates accounts.

What it does:

- `GET /admin/ui/sso/proxy` logs in the mailbox named in `X-Sso-User`, but only
  when the request also carries the shared secret in `X-Sso-Secret`.
- The address must be an existing, enabled mailbox. Nothing is created.
- `/admin/ui/login` keeps working with the mailbox password and shows an extra
  "Sign in with single sign-on" button while the feature is on.
- Logging out after an SSO login redirects to `SSO_PROXY_LOGOUT_URL` if set.
- IMAP, POP3 and SMTP are untouched: mail clients keep using the mailbox
  password or a per-device token.
- Webmail is untouched too; it still asks for the mailbox password.

Settings (all optional; the feature is **off while `SSO_PROXY_SECRET` is empty**):

| Variable | Default | Meaning |
|---|---|---|
| `SSO_PROXY_SECRET` / `SSO_PROXY_SECRET_FILE` | empty | shared secret the proxy must send |
| `SSO_PROXY_USER_HEADER` | `X-Sso-User` | header with the mailbox address |
| `SSO_PROXY_SECRET_HEADER` | `X-Sso-Secret` | header with the shared secret |
| `SSO_PROXY_LOGOUT_URL` | empty | where to go after logging out of an SSO session |
| `SSO_PROXY_LABEL` | `Sign in with single sign-on` | button text on the login page |

Files: `app/mailu/ui/views/base.py`, `app/mailu/ui/templates/login.html`,
`app/mailu/configuration.py`.

Wiring it up (not done; nothing is deployed):

1. A Kanidm OAuth2 client for the mail admin, with a scope map for the group
   that may use it. The `email` claim must be the mailbox address.
2. An oauth2-proxy with `injectResponseHeaders` for `X-Sso-User` (claim `email`)
   and `X-Sso-Secret` (from a Secret file), as in the Odoo `alpha.yaml`.
3. A separate Ingress for the single path `/admin/ui/sso/proxy` with
   `auth-url`, `auth-signin` and
   `auth-response-headers: "X-Sso-User,X-Sso-Secret"`. Every other path stays
   on the existing Ingress, so password login is not affected.
4. `SSO_PROXY_SECRET_FILE` on the admin deployment, pointing at the same Secret.

Why the secret: the admin is reachable through other Ingress paths and from
inside the cluster. Without it, anyone who can reach the admin could send
`X-Sso-User` themselves.

### Several sign-on addresses per mailbox

Owner's requirement: "Multiple mail addresses should be able to be coupled to
one account. Logging in with any of these mail addresses should work."

- `user.sso_identities` (migration `9e4b6d2a7c15`): full e-mail addresses
  whose single-sign-on identity may also open this mailbox. Stored like
  `spam_allowlist` (comma-separated, lower case), edited one per line in the
  **Single sign-on** card of the admin user form (`/ui/user/edit/<mailbox>`),
  i.e. only by global admins and managers of the mailbox's domain. The user's
  own settings page does not offer it: the list grants access to the mailbox.
- Entries must be full addresses (`User.normalize_sso_identity`: the
  allowlist's address rule, no bare domains, no `*`, `?` or `%`). No
  uniqueness: one identity may open many mailboxes, a mailbox may list many
  identities.
- `/ui/sso/proxy` collects the candidates (`User.sso_candidates`): the enabled
  mailbox with the identity's own address, plus every enabled mailbox listing
  the identity; case-insensitive, trimmed. None: the existing 403. One: log in.
  Several: a chooser page.
- The chooser's links go back to the **same proxy-protected path**
  (`?mailbox=…&ts=…&sig=…`), so a pick passes the proxy and the secret check
  again and is re-checked against that request's candidates (not a candidate:
  403). Each link is signed (HMAC under a key derived from `SECRET_KEY`) for
  the identity and the mailbox and lives 10 minutes; an unsigned, foreign or
  stale pick just shows the chooser again, so a third-party page cannot pick a
  mailbox for a visitor (login CSRF). The page is sent `no-store` and
  `no-referrer`.
- The audit line now reads `SSO proxy login: <identity> as <mailbox>`.
- The text-list handling shared with the spam allowlist lives in
  `forms.LineListField` and `User.normalize_address`; the HMAC helpers shared
  with the allowlist hook in `utils.sign` / `utils.signed_recently` (the
  hook's key and signature format are unchanged, and tested).

**Manual migration step** (this image does not migrate on start), once, after
the new image is running:

    kubectl -n mailu-mailserver exec deploy/mailu-admin -- flask db upgrade

It only adds the nullable column `user.sso_identities` (`flask db current`
should then print `9e4b6d2a7c15 (head)`; `flask db downgrade` drops it
again). Until it has run, every page that loads a user fails, so run it right
after the rollout. The old pod cannot run it (its image lacks the revision);
to add the column before the rollout instead, which the old code ignores, run
in the database `ALTER TABLE "user" ADD COLUMN sso_identities TEXT;` and
`UPDATE alembic_version SET version_num = '9e4b6d2a7c15';`.

With this, the Kanidm `email` claim no longer has to equal a mailbox address:
it can be any address an admin has coupled to the mailboxes.

Files: `app/mailu/models.py`, `app/mailu/schemas.py`, `app/mailu/utils.py`,
`app/mailu/ui/forms.py`, `app/mailu/ui/views/base.py`,
`app/mailu/ui/views/users.py`, `app/mailu/internal/views/dovecot.py`,
`app/mailu/ui/templates/user/create.html`,
`app/mailu/ui/templates/sso_choose.html`,
`app/migrations/versions/9e4b6d2a7c15_sso_identities.py`.

Tests (27 with the product-name ones below; run inside the image because of
its pinned Flask stack):

    podman build -t localhost/mailu-admin:sso-test .
    podman run --rm -v ./tests:/tests:ro,z -w /app -e PYTHONPATH=/app \
        --entrypoint python3 localhost/mailu-admin:sso-test /tests/test_sso_proxy.py

## Product name ImagiroMail (2026-12-03)

The admin shows the fork's name instead of Mailu where users see it; nothing
functional is renamed (packages, env variables, image, cookie and DB names,
the `X-Mailu-*` headers all stay).

- `PRODUCT_NAME` (new default `ImagiroMail`): browser title
  `ImagiroMail Admin[ - <SITENAME>]` (was `Mailu-Admin - <SITENAME>`) and the
  footer, which now reads "ImagiroMail, based on Mailu (MIT licence)" and
  keeps the link to github.com/Mailu/Mailu.
- `SITENAME` default `Mailu` → `ImagiroMail`: the sidebar brand. **The
  environment overrides this default**: if `mailu-config` sets `SITENAME`
  (upstream's setup writes one), the sidebar shows that value until it is
  changed there too.
- Left alone: `WEBSITE` (default `https://mailu.io`, the sidebar's "Website"
  link) and the hard-coded "Help" link to mailu.io, since there is no
  ImagiroMail site or documentation yet; the `Project-Id-Version: Mailu`
  headers of the translation catalogues (not shown anywhere).
- Outside this image: webmail (Roundcube `product_name` is `Mailu Webmail` in
  `webmails/roundcube/config.inc.php` of the fork).

Files: `app/mailu/configuration.py`, `app/mailu/ui/templates/base.html`.
