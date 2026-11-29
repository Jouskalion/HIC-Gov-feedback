"""Run the real Waitress application on loopback with a disposable seeded database."""

import secrets
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def isolated_server():
    with TemporaryDirectory(prefix="feedback-acceptance-") as folder:
        database = Path(folder) / "test.sqlite3"
        with subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), str(database)],
            stdout=subprocess.PIPE,
            text=True,
        ) as process:
            try:
                line = process.stdout.readline().strip()
                if not line.isdecimal():
                    raise RuntimeError("Waitress did not publish its test port")
                yield f"http://127.0.0.1:{line}", database
            finally:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    from waitress import create_server

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import create_app

    app = create_app({"DATABASE": sys.argv[1], "SECRET_KEY": secrets.token_hex(32)})
    server = create_server(app, host="127.0.0.1", port=0, threads=16)
    print(server.effective_port, flush=True)
    server.run()
