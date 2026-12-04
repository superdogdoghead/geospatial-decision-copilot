"""Check the real app's loopback health endpoint using the release launcher."""

from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener


def main():
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    command = [sys.executable, "-B", "run_app.py", "--port", str(port)]
    opener = build_opener(ProxyHandler({}))
    with subprocess.Popen(command, cwd=root) as process:
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Launcher stopped with exit {process.returncode}")
                try:
                    with opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=1) as response:
                        if response.status == 200 and response.read().strip() == b"ok":
                            print("Streamlit loopback startup passed (HTTP 200).")
                            return
                except OSError:
                    pass
                time.sleep(0.25)
            raise RuntimeError("Streamlit loopback startup timed out")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
