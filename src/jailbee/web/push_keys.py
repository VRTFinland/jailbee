"""Lazy, atomic host-local VAPID identity. Only the public point leaves the host."""
from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def default_key_path() -> Path:
    from jailbee.global_config import default_global_config_path

    return default_global_config_path().parent / "web-push-vapid.pem"


class VapidKeys:
    def __init__(self, path: Path) -> None:
        self.path = path

    def public_key(self) -> str:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            key = ec.generate_private_key(ec.SECP256R1())
            pem = key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
            fd, temporary = tempfile.mkstemp(prefix=".web-push-", dir=self.path.parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(pem)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    # A fully written inode wins once, even across server processes.
                    os.link(temporary, self.path)
                except FileExistsError:
                    pass
            finally:
                os.unlink(temporary)
        if self.path.stat().st_mode & 0o077:
            raise ValueError("VAPID key must be private (mode 0600)")
        loaded = serialization.load_pem_private_key(self.path.read_bytes(), password=None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey) or not isinstance(loaded.curve, ec.SECP256R1):
            raise ValueError("VAPID key must use P-256")
        public = loaded.public_key().public_bytes(serialization.Encoding.X962,
                                                serialization.PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(public).rstrip(b"=").decode("ascii")
