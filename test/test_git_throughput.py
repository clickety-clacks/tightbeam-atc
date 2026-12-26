import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from atc_git import GitResolver


class ProofThroughputTest(unittest.TestCase):

    def test_registered_search_continues_until_proof_then_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = GitResolver(tmp, refs={"first": [], "second": [], "third": []})
            self.addCleanup(resolver.acquisitions.close)
            with (patch.object(resolver.acquisitions, "get", return_value={"refs": ["main"], "complete": True}),
                  patch.object(resolver, "_probe", side_effect=[None, True]) as probe):
                self.assertIs(True, resolver._registered_ancestry("a" * 40))
                self.assertEqual(["first", "second"], [call.args[0] for call in probe.call_args_list])

