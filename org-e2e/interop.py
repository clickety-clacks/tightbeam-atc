"""Exercise this checkout against the current stable, verified gateway package."""
import runpy
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
gate = runpy.run_path(str(root / "scripts/release-gate.py"))
release = gate["api"](f'repos/{gate["TIGHTBEAM"]}/releases/latest')
package = gate["package_identity"](release)
print(f"Gateway {package['tag']} {package['gateway_source']} SHA256 {package['sha256']}", flush=True)
with tempfile.TemporaryDirectory() as scratch:
    gate["test_package"](release, package, root, Path(scratch))
