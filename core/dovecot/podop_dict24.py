""" Dovecot 2.4 dict protocol (4.x) support for podop 0.2.6.

podop speaks protocol 3.x, where the user arrives once in the hello line. In
4.x the hello carries an empty user and every lookup and transaction names its
own user instead (wire capture, Dovecot 2.4.5):

    H4\t0\t0\t\tsieve
    Lpriv/sieve/name/default\talice@test.lan
    B<tid>\t<user>  S<tid>\t<key>\t<value>  C<tid>

Imported for its side effect by start.py before podop starts. Only the
argument handling changes; replies and the admin HTTP mapping stay podop's.
"""

import json
import logging

from podop.dovecot import DictProtocol


def _ns(self, key_type, user):
    if key_type != "priv":
        return None
    return user.decode("utf8") if user else self.user


async def process_lookup(self, key, user=None, *_):
    logging.debug("Looking up %s for %s", key, user)
    key_type, key = key.decode("utf8").split("/", 1)
    try:
        result = await self.dict.get(key, ns=_ns(self, key_type, user))
        if type(result) is str:
            response = result.encode("utf8")
        elif type(result) is bytes:
            response = result
        else:
            response = json.dumps(result).encode("ascii")
        return self.reply(b"O", response)
    except KeyError:
        return self.reply(b"N")


def process_begin(self, transaction_id, user=None, *_):
    self.transactions[transaction_id] = {}
    self.transaction_users = getattr(self, "transaction_users", {})
    self.transaction_users[transaction_id] = user


async def process_commit(self, transaction_id, *_):
    user = getattr(self, "transaction_users", {}).pop(transaction_id, None)
    for key, value in self.transactions[transaction_id].items():
        logging.debug("Storing %s=%s for %s", key, value, user)
        key_type, key = key.decode("utf8").split("/", 1)
        await self.dict.set(key, json.loads(value), ns=_ns(self, key_type, user))
    del self.transactions[transaction_id]
    return self.reply(b"O", transaction_id)


DictProtocol.process_lookup = process_lookup
DictProtocol.process_begin = process_begin
DictProtocol.process_commit = process_commit
DictProtocol.COMMANDS.update({
    ord("L"): process_lookup,
    ord("B"): process_begin,
    ord("C"): process_commit,
})
