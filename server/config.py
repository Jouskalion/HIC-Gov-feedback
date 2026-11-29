import os
import secrets
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent


def session_key(directory):
    """Publish a complete key once, including when two processes start together."""
    directory.mkdir(parents=True, exist_ok=True)
    key = directory / "session.key"
    if not key.exists():
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=directory, delete=False) as handle:
            handle.write(secrets.token_hex(32))
        staging = Path(handle.name)
        try:
            # On Windows rename never replaces an existing destination. POSIX link
            # supplies that same create-if-absent guarantee.
            if os.name == "nt":
                staging.rename(key)
            else:
                os.link(staging, key)
        except FileExistsError:
            pass
        finally:
            staging.unlink(missing_ok=True)
    return key.read_text(encoding="ascii").strip()
