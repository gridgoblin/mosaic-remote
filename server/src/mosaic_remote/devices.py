"""Paired phones, and the tokens that pair new ones.

A pairing token is shown once in the QR code: it works for 5 minutes, and only once.
Pairing gives the phone a secret of its own, which it sends on later connections. The
server keeps only the secret's hash, in devices.json, so the file alone lets no one
in. A phone is unpaired by removing its entry there.
"""

import hashlib
import hmac
import json
import os
import secrets
import time

from .paths import config_dir, private_dir, write_private

TOKEN_LIFE = 300  # s


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class Devices:
    def __init__(self, path=None, clock=time.monotonic):
        self.path = path or os.path.join(config_dir(), "devices.json")
        self.clock = clock
        self.tokens = {}  # token → when it stops working
        self.devices = {}  # device id → {"name", "secret" (its hash), "paired"}
        try:
            with open(self.path, encoding="utf-8") as f:
                self.devices = json.load(f).get("devices", {})
        except FileNotFoundError:
            pass

    def new_token(self):
        """A pairing token, working once in the next 5 minutes."""
        token = secrets.token_urlsafe(18)
        self.tokens[token] = self.clock() + TOKEN_LIFE
        return token

    def pair(self, token, device, name):
        """The new secret of a phone that brings a valid token (which then stops
        working), or None."""
        now = self.clock()
        self.tokens = {t: until for t, until in self.tokens.items() if until > now}
        match = next((t for t in self.tokens if hmac.compare_digest(t, str(token))), None)
        if match is None or not device:
            return None
        del self.tokens[match]
        secret = secrets.token_urlsafe(32)
        self.devices[str(device)] = {
            "name": str(name or "Phone")[:100],
            "secret": digest(secret),
            "paired": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.save()
        return secret

    def allowed(self, device, secret):
        """Whether the phone's secret is the one it was given."""
        entry = self.devices.get(str(device))
        return entry is not None and hmac.compare_digest(entry["secret"], digest(str(secret)))

    def name(self, device):
        return self.devices.get(str(device), {}).get("name", "Phone")

    def remove(self, device):
        if self.devices.pop(str(device), None) is not None:
            self.save()

    def save(self):
        private_dir(os.path.dirname(self.path))
        data = json.dumps({"devices": self.devices}, indent=1, ensure_ascii=False).encode()
        write_private(self.path, data)
