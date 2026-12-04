"""Run reproducible planner and product checks in the pre-provisioned Python environment."""
from argparse import ArgumentParser
import os
from pathlib import Path
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
_OS_ENV = (
    "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR",
    "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
)
PRECHECK = """
import os
import socket
import subprocess
import sys
assert os.environ.get("PLANNER_SOCKET_AUDIT") == "active"
assert os.environ.get("PROJ_NETWORK") == "OFF"
try:
    socket.getaddrinfo("127.0.0.1", 9)
except PermissionError as error:
    assert str(error) == "Offline test guard blocked socket.getaddrinfo"
else:
    raise AssertionError("Python socket audit hook did not block address resolution")
for address in ("127.0.0.1", "192.0.2.1"):
    with socket.socket() as client:
        try:
            client.connect((address, 9))
        except PermissionError as error:
            assert str(error) == "Offline test guard blocked socket.connect"
        else:
            raise AssertionError("Python socket audit hook did not block a direct connection")
with socket.socket() as listener:
    try:
        listener.bind(("127.0.0.1", 0))
    except PermissionError as error:
        assert str(error) == "Offline test guard blocked socket.bind"
    else:
        raise AssertionError("Python socket audit hook did not block a direct bind")
reader, writer = socket.socketpair()
with reader, writer:
    writer.sendall(b"local-wakeup")
    assert reader.recv(12) == b"local-wakeup"
print("Python DNS, direct connections and binds blocked. Local socketpair works. PROJ_NETWORK=OFF.")
"""

KERNEL_PRECHECK = """
import errno
import os
import socket
import sys

assert os.readlink("/proc/self/ns/net") == sys.argv[1], "Child escaped the test network namespace"
assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Unexpected child network interface"
with open("/proc/self/status", encoding="ascii") as status:
    capabilities = [line.split()[1] for line in status if line.startswith("CapEff:")]
assert capabilities == ["0000000000000000"], "Test child has effective capabilities"

# UDP connect checks the route and sends no packets. TEST-NET-1 is documentation space.
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
    try:
        client.connect(("192.0.2.53", 53))
    except OSError as error:
        assert error.errno in {errno.ENETUNREACH, errno.EHOSTUNREACH}, error
    else:
        raise AssertionError("Kernel has a route outside loopback")

with socket.socket() as server, socket.socket() as client:
    server.settimeout(2)
    client.settimeout(2)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    client.connect(server.getsockname())
    peer, _ = server.accept()
    peer.close()

print("Linux kernel verified in Python child without site hooks: same namespace, only lo, no capabilities, no external route, loopback works.")
"""

FROZEN = r"""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
from product_app.ingestion import validate_csv_pilot

with tempfile.TemporaryDirectory(prefix="fake-planner-regression-") as directory:
    dest = Path(directory) / "demo-results.json"
    command = [sys.executable, "-B", "src/demo.py", "--config", "configs/demo.json", "--output", str(dest)]
    subprocess.run(command, check=True)
    research = dest.read_bytes()
assert (len(research), hashlib.sha256(research).hexdigest()) == (
    6685, "bc5ad9541b79869e3ba0973d1922866edc318ac9442a4d3ec36f3c479b267cd5"
)
fixture = "product_app/tests/fixtures/user_data_csv_synthetic"
report, _ = validate_csv_pilot(fixture)
command = [sys.executable, "-B", "-X", "utf8", "-m", "product_app.ingestion", fixture,
           "--acknowledge-revision", report.revision]
csv = subprocess.run(command, capture_output=True, check=True).stdout
normalized = csv.replace(b"\r\n", b"\n")
assert (len(normalized), hashlib.sha256(normalized).hexdigest()) == (
    6409, "bc5da168718aa3faab9678255eac067b485750a2911f319fa430f9f6fcc93066"
)
if sys.platform == "win32":
    assert (len(csv), hashlib.sha256(csv).hexdigest()) == (
        6651, "1541fd9b830f029c6254594e56b88952b8f8343e168f6e11bd9b0019052680ed"
    )
for label, output in (("research", research), ("CSV pilot", csv), ("CSV pilot LF", normalized)):
    print(label, len(output), hashlib.sha256(output).hexdigest())
"""


def offline_environment():
    # Do not enumerate or forward provider secrets, proxy settings or Python startup overrides.
    environment = {name: os.environ[name] for name in _OS_ENV if name in os.environ}
    return environment | {
        "PYTHONPATH": str(ROOT / "ci/offline_python"),
        "PROJ_NETWORK": "OFF",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--require-network-namespace", action="store_true")
    parser.add_argument("--ledger", type=Path, help="Optionally write the new synthetic Planner Eval results.")
    args = parser.parse_args()
    if args.require_network_namespace:
        if sys.platform != "linux" or {name for _, name in socket.if_nameindex()} != {"lo"}:
            parser.error("The CI validation process requires an isolated Linux network namespace")
        namespace = os.readlink("/proc/self/ns/net")
        # Isolated mode and no site make this intentionally independent of the audit hook.
        subprocess.run([sys.executable, "-I", "-S", "-B", "-c", KERNEL_PRECHECK, namespace],
                       cwd=ROOT, env=offline_environment(), check=True)

    env = offline_environment()
    subprocess.run([sys.executable, "-B", "--version"], cwd=ROOT, env=env, check=True)
    planner = ["-m", "product_app.tests.test_real_llm_planner_evals"]
    if args.ledger is not None:
        planner.extend(("--ledger", str(args.ledger.resolve())))
    checks = (
        ("Socket preflight", ["-c", PRECHECK + "\nsubprocess.run([sys.executable, '-B', '-c', "
                              + repr(PRECHECK) + "], check=True)"]),
        ("Research", ["-m", "unittest", "discover", "-s", "tests", "-v"]),
        ("Product", ["-m", "unittest", "discover", "-s", "product_app/tests", "-v"]),
        ("User-data Copilot Evals", ["-m", "unittest", "product_app.tests.test_user_copilot_evals", "-v"]),
        ("Numeric and Demo Evals", ["-m", "unittest",
          "product_app.tests.test_contracts.NumericFidelityTests",
          "product_app.tests.test_copilot.CopilotTests.test_eval_matrix", "-v"]),
        ("Fake Planner Evals", planner),
        ("Frozen CLI outputs", ["-c", FROZEN]),
    )
    for name, command in checks:
        print(f"\n--- {name} ---", flush=True)
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", *command], cwd=ROOT, env=env)
        print(f"{name} exit {result.returncode}", flush=True)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
