# ImagiroMail imap: Dovecot 2.4 on Alpine 3.25 (2026-12-17).
#
# Was Mailu 1.9's alpine:3.14.5 / Dovecot 2.3.15 (Alpine EOL 2023-05). Dovecot
# 2.4 dropped the dict passdb/userdb, so auth goes through auth.lua (HTTP to the
# admin's /internal/dovecot API). start.py, podop and the allowlist hook are
# replaced by the imagiromail-imap Rust binary, so the image carries no Python.
# fts-xapian 1.9.3 is Alpine's package (no custom build).
#   podman build --format docker --build-arg VERSION=<tag> -t <AR>/imagiromail-imap:<tag> .
ARG DISTRO=alpine:3.25

FROM $DISTRO AS build
RUN apk add --no-cache cargo
WORKDIR /src
COPY imagiromail-imap/Cargo.toml imagiromail-imap/Cargo.lock ./
COPY imagiromail-imap/src ./src
RUN cargo build --release --locked && cargo test --release --locked

FROM $DISTRO
ARG VERSION
ENV TZ=Etc/UTC

LABEL version=$VERSION

RUN apk add --no-cache \
    bash tzdata tini libgcc \
    dovecot dovecot-lmtpd dovecot-pop3d dovecot-submissiond dovecot-pigeonhole-plugin \
    dovecot-lua lua5.4-cjson dovecot-fts-xapian xapian-core rspamd-client \
  && mkdir /var/lib/dovecot

COPY --from=build /src/target/release/imagiromail-imap /usr/local/bin/
COPY conf /conf

EXPOSE 110/tcp 143/tcp 993/tcp 4190/tcp 2525/tcp
VOLUME ["/mail"]

# tini as PID 1 reaps the hook scripts' orphans (else dovecot logs
# "waitpid() returned unknown PID" for every spam/ham move).
CMD ["/sbin/tini", "--", "/usr/local/bin/imagiromail-imap"]

HEALTHCHECK --start-period=350s CMD echo QUIT|nc localhost 110|grep "Dovecot ready."
RUN echo $VERSION >> /version
