"""Serve the production viewer and handler against scratch annotation state."""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.request import urlopen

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
            url = f"http://127.0.0.1:{server.server_port}"
            # Install the shipped operator skill in a disposable skill directory.
            installed = Path(scratch) / "skills/tightbeam-atc/SKILL.md"
            installed.parent.mkdir(parents=True)
            shutil.copyfile(SERVER.parent / "skill/SKILL.md", installed)
            paths = re.findall(r"^curl -s localhost:8787(/\S+)$", installed.read_text(), re.M)
            if not paths:
                raise AssertionError("No operator reads found in the packaged skill")
            responses = {}
            for path in paths:
                with urlopen(url + path, timeout=5) as response:
                    responses[path] = response.read()
            assert b"/api/state" in responses["/api/help"]
            assert "selection" in json.loads(responses["/api/state"])
            print("Packaged operator skill read service help and viewer state.", flush=True)
            subprocess.run(["node", Path(__file__).with_name("browser.cjs"),
                            url], check=True)
        finally:
            server.shutdown()
            thread.join()
