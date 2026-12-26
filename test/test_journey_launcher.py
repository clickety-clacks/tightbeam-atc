"""Check both public controller discovery modes without allocating a guest."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

LAUNCHER = Path(__file__).resolve().parents[1] / "org-e2e/run"
CONTROLLER = """\
from pathlib import Path
import sys

stage = Path(sys.argv[2])
print(Path(__file__).name, sys.argv[1], flush=True)
if sys.argv[1] == "init":
    (stage / "org-e2e/inputs").mkdir(parents=True)
else:
    assert sys.argv[1:] == ["run", str(stage), "linux", "--wait", "0"]
    assert (stage / "org-e2e/journey.sh").read_text() == "echo fixture"
    inputs = stage / "org-e2e/inputs"
    assert (inputs / "source.tar").is_file()
    assert (inputs / "source.sha256").is_file()
    assert (inputs / "staged").is_file()
"""


class JourneyLauncherTest(unittest.TestCase):
    def test_discovery_and_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            harness = project / "org-e2e"
            harness.mkdir(parents=True)
            shutil.copy2(LAUNCHER, harness / "run")
            (harness / "journey.sh").write_text("echo fixture")
            (harness / "interop.py").write_text(
                "from pathlib import Path\nimport sys\n"
                "assert sys.argv[1] == 'stage'\n(Path(sys.argv[2]) / 'staged').touch()\n")
            subprocess.run(["git", "init", "-q", project], check=True)
            subprocess.run(["git", "add", "."], cwd=project, check=True)
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=ci@example.invalid",
                            "commit", "-qm", "fixture"], cwd=project, check=True)
            for name in ("org-e2e", "override"):
                with os.fdopen(os.open(root / name, os.O_CREAT | os.O_WRONLY, 0o755), "w") as out:
                    out.write(CONTROLLER)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}")
            env.pop("ORG_E2E_RUNNER", None)
            for name in ("org-e2e", "override"):
                with self.subTest(controller=name):
                    if name == "override":
                        env["ORG_E2E_RUNNER"] = str(root / name)
                    output = subprocess.check_output(
                        ["sh", harness / "run", "--wait", "0"], cwd=root, env=env, text=True)
                    self.assertEqual([f"{name} init", f"{name} run"], output.splitlines())
