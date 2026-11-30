"""Keep the registration key and Chrome profile across update restarts."""
from pathlib import Path
import os
import secrets
import subprocess
import sys


def main():
    env = {**os.environ, "ALLBARO_REGISTRATION_KEY": secrets.token_urlsafe(18)}
    root = Path(__file__).resolve().parent
    args = [sys.executable, "-X", "utf8", str(root / "server.py"), "--register", "--auto-update"]
    try:
        while True:
            result = subprocess.run(args, env=env, cwd=root)
            if result.returncode != 75:
                return result.returncode
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
