"""Generate credentials once, without replacing a developer's configuration."""

import os
import secrets
from pathlib import Path

if __name__ == "__main__":
    path = Path(".env")
    if not path.exists():
        template = Path(".env.example").read_text()
        for label in ("POSTGRES_PASSWORD", "SIGNING_MASTER", "BOOTSTRAP_KEY"):
            template = template.replace(f"{label}=GENERATE", f"{label}={secrets.token_hex(32)}")
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
            file.write(template)
