"""The server's TLS certificate: self-signed, made on first start, and recognised by the
phone through its SHA-256 fingerprint, which the pairing QR code carries."""

import hashlib
import os
import ssl
import subprocess

from .paths import config_dir, private_dir

DAYS = 3650


def paths(folder=None):
    folder = folder or config_dir()
    return os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")


def ensure(folder=None):
    """The certificate and key files, made if missing: (cert path, key path)."""
    folder = private_dir(folder or config_dir())
    cert, key = paths(folder)
    if not (os.path.exists(cert) and os.path.exists(key)):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec",
             "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", key, "-out", cert,
             "-days", str(DAYS), "-subj", "/CN=mosaic-remote",
             "-addext", "basicConstraints=critical,CA:FALSE"],
            check=True, capture_output=True,
        )  # fmt: skip
        os.chmod(key, 0o600)
    return cert, key


def fingerprint(cert):
    """The certificate's SHA-256 fingerprint, in lowercase hex, as the phone checks it."""
    with open(cert) as f:
        der = ssl.PEM_cert_to_DER_cert(f.read())
    return hashlib.sha256(der).hexdigest()


def server_context(cert, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(cert, key)
    return context
