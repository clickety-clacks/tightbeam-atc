"""Serve the production viewer and handler against scratch annotation state."""
import importlib.util
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER))
spec = importlib.util.spec_from_file_location("atc", SERVER / "tb-atc-api.py")
atc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(atc)

with tempfile.TemporaryDirectory() as scratch:
    atc.STATE_FILE = Path(scratch) / "annotations.json"
    with atc.ThreadingHTTPServer(("127.0.0.1", 0), atc.Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            subprocess.run(["node", Path(__file__).with_name("browser.cjs"),
                            f"http://127.0.0.1:{server.server_port}"], check=True)
        finally:
            server.shutdown()
            thread.join()
