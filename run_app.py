"""Start the Streamlit workbench on loopback with telemetry and PROJ networking off."""

from argparse import ArgumentParser
from pathlib import Path
import os
import runpy
import sys


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8501, help="Local port (default: 8501)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if sys.version_info < (3, 12):
        parser.error("Use Python 3.12 or newer for the product runtime")

    os.chdir(Path(__file__).resolve().parent)
    os.environ["PROJ_NETWORK"] = "OFF"
    sys.argv = ["streamlit", "run", "product_app/app.py", "--server.address=127.0.0.1",
                f"--server.port={args.port}", "--server.headless=true", "--browser.gatherUsageStats=false"]
    runpy.run_module("streamlit", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
