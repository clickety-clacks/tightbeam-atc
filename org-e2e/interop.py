"""Stage a verified public gateway package or exercise it from staged inputs."""
import argparse
import importlib.util
import json
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_gate", root / "scripts/release-gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("action", choices=["stage", "test"])
parser.add_argument("inputs", type=Path)
args = parser.parse_args()
manifest = args.inputs / "gateway-package-identity.json"
if args.action == "stage":
    release = gate.api(f"repos/{gate.TIGHTBEAM}/releases/latest")
    package = gate.package_identity(release)
    gate.download_package(release, package, args.inputs)
    manifest.write_text(json.dumps(package) + "\n")
else:
    package = json.loads(manifest.read_text())
    print(f"Gateway {package['tag']} {package['gateway_source']} SHA256 {package['sha256']}", flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        gate.test_package(args.inputs / package["package"], package, root, Path(scratch))
