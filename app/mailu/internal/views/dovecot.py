from mailu import models, utils
from mailu.internal import internal
from flask import current_app as app

import flask
import socket
import os

@internal.route("/dovecot/passdb/<path:user_email>")
def dovecot_passdb_dict(user_email):
    user = models.User.query.get(user_email) or flask.abort(404)
    allow_nets = []
    allow_nets.append(app.config["SUBNET"])
    if app.config["SUBNET6"]:
        allow_nets.append(app.config["SUBNET6"])
    if app.config["POD_ADDRESS_RANGE"]:
        allow_nets.append(app.config["POD_ADDRESS_RANGE"])
    return flask.jsonify({
        "password": None,
        "nopassword": "Y",
        "allow_nets": ",".join(allow_nets)
    })


@internal.route("/dovecot/userdb/<path:user_email>")
def dovecot_userdb_dict(user_email):
    user = models.User.query.get(user_email) or flask.abort(404)
    return flask.jsonify({
        "quota_rule": "*:bytes={}".format(user.quota_bytes)
    })


@internal.route("/dovecot/quota/<ns>/<path:user_email>", methods=["POST"])
def dovecot_quota(ns, user_email):
    user = models.User.query.get(user_email) or flask.abort(404)
    if ns == "storage":
        user.quota_bytes_used = flask.request.get_json()
        models.db.session.commit()
    return flask.jsonify(None)


@internal.route("/dovecot/sieve/name/<script>/<path:user_email>")
def dovecot_sieve_name(script, user_email):
    return flask.jsonify(script)


@internal.route("/dovecot/sieve/data/default/<path:user_email>")
def dovecot_sieve_data(user_email):
    user = models.User.query.get(user_email) or flask.abort(404)
    return flask.jsonify(flask.render_template("default.sieve", user=user))


@internal.route("/dovecot/allowlist/<action>/<path:user_email>", methods=["POST"])
def dovecot_allowlist(action, user_email):
    """ Add or remove one sender on a user's spam allowlist. Called by the
    imapsieve hook when a message is moved out of (add) or into (remove)
    Junk. /internal has no authentication of its own and is reachable from
    any pod, so this write path is signed with a key derived from SECRET_KEY
    and limited to a 5-minute window.
    """
    if action not in ("add", "remove"):
        flask.abort(404)
    sender = flask.request.get_data(as_text=True).strip()
    stamp = flask.request.headers.get("X-Mailu-Timestamp", "")
    signature = flask.request.headers.get("X-Mailu-Signature", "")
    # key: the one the imap container derives in core/dovecot/start.py
    if not utils.signed_recently(signature, stamp, "mailu-allowlist",
                                 action, user_email, sender):
        flask.abort(403)
    user = models.User.query.get(user_email) or flask.abort(404)
    try:
        changed = user.allowlist_update(action, sender)
    except ValueError as exc:
        return flask.jsonify({"error": str(exc)}), 400
    if changed:
        models.db.session.commit()
    return flask.jsonify({"changed": changed})
