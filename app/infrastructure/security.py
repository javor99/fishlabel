import base64
import hashlib
import hmac
import secrets

from ..domain.ports import PasswordHasher


class ScryptHasher(PasswordHasher):
    """scrypt (memory-hard, in the standard library). Stored as scrypt$n$r$p$salt$hash; every password gets its own salt."""

    def __init__(self, n: int = 2 ** 14, r: int = 8, p: int = 1):
        self.n, self.r, self.p = n, r, p

    def _derive(self, password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=128 * n * r * 2)

    def hash(self, password: str) -> str:
        salt = secrets.token_bytes(16)
        h = self._derive(password, salt, self.n, self.r, self.p)
        return "$".join(["scrypt", str(self.n), str(self.r), str(self.p),
                         base64.b64encode(salt).decode(), base64.b64encode(h).decode()])

    def verify(self, password: str, hashed: str) -> bool:
        try:
            scheme, n, r, p, salt, h = hashed.split("$")
            if scheme != "scrypt":
                return False
            expected = base64.b64decode(h)
            actual = self._derive(password, base64.b64decode(salt), int(n), int(r), int(p))
            return hmac.compare_digest(actual, expected)           # constant time
        except (ValueError, TypeError):
            return False
