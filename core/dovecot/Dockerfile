# ImagiroMail imap: Dovecot 2.4 on Alpine 3.23 (2026-12-17).
#
# Was Mailu 1.9's alpine:3.14.5 / Dovecot 2.3.15 (Alpine EOL 2023-05). Dovecot
# 2.4 dropped the dict passdb/userdb, so auth now goes through auth.lua (HTTP to
# the admin's /internal/dovecot API); podop stays for the quota_clone and the
# default-sieve dicts. fts-xapian 1.9.3 is Alpine's package (no custom build).
#   podman build --format docker -t <AR>/imagiromail-imap:<tag> .
ARG DISTRO=alpine:3.23

FROM $DISTRO
ARG VERSION
ENV TZ=Etc/UTC

LABEL version=$VERSION

# Python for start.py (socrate templating) and podop (dict -> admin HTTP).
# Deps from apk where Alpine has them, so pip only adds the two small packages.
RUN apk add --no-cache \
    python3 py3-pip py3-aiohttp py3-jinja2 py3-tenacity bash tzdata curl tini \
  && pip3 install --no-cache-dir --break-system-packages socrate==0.2.0 "podop>0.2.5"

RUN apk add --no-cache \
    dovecot dovecot-lmtpd dovecot-pop3d dovecot-submissiond dovecot-pigeonhole-plugin \
    dovecot-lua lua5.3-cjson dovecot-fts-xapian xapian-core rspamd-client \
  && mkdir /var/lib/dovecot

COPY conf /conf
COPY start.py podop_dict24.py /

EXPOSE 110/tcp 143/tcp 993/tcp 4190/tcp 2525/tcp
VOLUME ["/mail"]

# tini as PID 1 reaps the hook scripts' orphans (else dovecot logs
# "waitpid() returned unknown PID" for every spam/ham move).
CMD ["/sbin/tini", "--", "/start.py"]

HEALTHCHECK --start-period=350s CMD echo QUIT|nc localhost 110|grep "Dovecot ready."
RUN echo $VERSION >> /version
