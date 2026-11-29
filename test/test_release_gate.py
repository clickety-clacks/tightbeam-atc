"""Release gate decisions can be verified without editing a GitHub draft."""

import importlib.util
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "release_gate", Path(__file__).resolve().parents[1] / "scripts" / "release-gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class ReleaseGateTest(unittest.TestCase):
    def setUp(self):
        self.draft = {"tag": "v0.2.34", "source": "a" * 40, "archive_sha256": "b" * 64}
        self.tags = ["v0.1.16+4304", "v0.1.15+4082"]
        self.packages = [{"tag": tag, "sha256": "c" * 64} for tag in self.tags]
        self.body = "Release notes\n\n## Breaking changes\n\n- None.\n"

    def test_public_metadata_prefers_authenticated_requests_and_can_fall_back(self):
        path = f"repos/{gate.TIGHTBEAM}/releases?per_page=100"
        with (patch.dict(gate.os.environ, {"GH_TOKEN": "test"}),
              patch.object(gate, "authenticated_api", return_value=["authenticated"]) as authenticated,
              patch.object(gate, "public_read", return_value=(b'["public"]', "")) as public):
            self.assertEqual(["authenticated"], gate.api(path, pages=True))
            authenticated.assert_called_once_with(path, pages=True)
            public.assert_not_called()
            authenticated.side_effect = subprocess.CalledProcessError(1, "gh")
            self.assertEqual(["public"], gate.api(path, pages=True))

    def test_selects_published_releases_excluding_newer_drafts_and_prereleases(self):
        releases = [dict(id=i, tag_name=tag, published_at=f"2026-11-{i:02d}",
                         draft=draft, prerelease=pre)
                    for i, tag, draft, pre in [
                        (10, self.tags[1], False, False), (25, "draft", True, False),
                        (22, "preview", False, True), (18, "v0.1.16+4283", False, False),
                        (20, self.tags[0], False, False)]]
        self.assertEqual(self.tags, [r["tag_name"] for r in gate.window(releases)])
        with self.assertRaisesRegex(ValueError, "current and preceding"):
            gate.window(releases[1:])

    def test_evidence_must_exactly_cover_the_candidate_and_both_packages(self):
        gate.verify_evidence({"candidate": self.draft, "successful_interop": self.packages},
                             self.draft, self.packages)
        for evidence in ({},
                         {"candidate": dict(self.draft, source="d" * 40),
                          "successful_interop": self.packages},
                         {"candidate": dict(self.draft, archive_sha256="e" * 64),
                          "successful_interop": self.packages},
                         {"candidate": self.draft, "successful_interop": self.packages[:1]},
                         {"candidate": self.draft, "successful_interop": self.packages * 2},
                         {"candidate": self.draft, "successful_interop": [
                             self.packages[0], dict(self.packages[1], sha256="f" * 64)]},
                         {"candidate": self.draft, "successful_interop": [
                             self.packages[0], dict(self.packages[1], tag="v0.1.16+4283")]}):
            with self.subTest(evidence=evidence):
                with self.assertRaisesRegex(ValueError, "compatibility evidence"):
                    gate.verify_evidence(evidence, self.draft, self.packages)

    def test_generates_and_rechecks_the_literal_line(self):
        generated = gate.notes_with_compatibility(self.body, self.tags, [])
        self.assertEqual("Compatible with Tightbeam: v0.1.16+4304, v0.1.15+4082",
                         generated.splitlines()[0])
        self.assertEqual(generated, gate.notes_with_compatibility(generated, self.tags, []))
        for body in ("Compatible with Tightbeam: v0.1.16+4304\n" + self.body,
                     generated + "\n" + generated.splitlines()[0]):
            with self.assertRaisesRegex(ValueError, "claim conflicts"):
                gate.notes_with_compatibility(body, self.tags, [])

    def test_breaking_changes_section_and_substantive_entry_are_required(self):
        signals = ["Removed endpoint GET /api/status"]
        for body in ("Release notes", "## Breaking changes\n-\n",
                     self.body, "## Breaking changes\n\n- There are no breaking changes.\n",
                     "## Breaking changes\n\n- Changes are described in the release notes.\n",
                     "## Breaking changes\n\n- TBD\n",
                     "## Breaking changes\n\n- Unverified\n"):
            with self.subTest(body=body):
                with self.assertRaisesRegex(ValueError, "Breaking changes|breaking changes"):
                    gate.notes_with_compatibility(body, self.tags, signals)
        body = "## Breaking changes\n\n- No longer supports `GET /api/status`; use `GET /api/state`.\n"
        self.assertIn(body, gate.notes_with_compatibility(body, self.tags, signals))

    def test_review_must_be_bound_to_current_release_and_independent(self):
        token = gate.review_token(self.draft, self.body, [], self.packages, "v0.2.33")
        changed = gate.review_token(self.draft, self.body + "\nedit", [], self.packages, "v0.2.33")
        different_candidate = gate.review_token(dict(self.draft, source="f" * 40),
                                               self.body, [], self.packages, "v0.2.33")
        self.assertNotEqual(token, changed)
        self.assertNotEqual(token, different_candidate)
        comment = {"user": {"type": "User", "login": "reviewer"}, "body": token,
                   "html_url": "https://example.invalid/review"}
        self.assertEqual(comment["html_url"], gate.verify_review([comment], token, set(), "reviewer"))
        for comments, expected, excluded in [
                ([], token, set()), ([comment], changed, set()), ([comment], different_candidate, set()),
                ([comment], token, {"reviewer"}),
                ([dict(comment, user={"login": "outsider", "type": "User"})], token, set())]:
            with self.assertRaisesRegex(ValueError, "Missing independent release reviewer"):
                gate.verify_review(comments, expected, excluded, "reviewer")

    def test_interop_requires_one_matching_successful_wrapper_record(self):
        package = {"tag": self.tags[0], "version": "0.1.16", "build": "4304",
                   "gateway_source": "a" * 40}
        row = {"gatewaySource": package["gateway_source"],
               "gateway": {"version": "0.1.16", "build": 4304, "sha": "a" * 7},
               "collectionsComplete": True, "orgWideSubscription": True,
               "sessionHistoriesExercised": True, "protocolVersion": 2}
        log = "test_operator_interop ... ATC_INTEROP_EVIDENCE=" + json.dumps(row) + "\nok"
        gate.verify_interop_log(log, package, 0)
        for text, code, expected in [
                ("test_operator_interop ... skipped", 0, "did not pass"),
                (log, 1, "did not pass"),
                (log + "\n" + log, 0, "did not pass"),
                (log, 0, "Wrong or incomplete")]:
            with self.subTest(expected=expected, code=code):
                identity = dict(package, gateway_source="d" * 40) if "Wrong" in expected else package
                with self.assertRaisesRegex(ValueError, expected):
                    gate.verify_interop_log(text, identity, code)

    def test_publication_mutation_requires_every_gate(self):
        with TemporaryDirectory() as tmp:
            evidence = Path(tmp) / "compatibility.json"
            evidence.write_text(json.dumps({"candidate": self.draft, "successful_interop": self.packages}))
            release = {"body": self.body, "author": {"login": "drafter"}}
            token = gate.review_token(
                self.draft, gate.notes_with_compatibility(self.body, self.tags, []),
                [], self.packages, "v0.2.33")
            review = {"user": {"type": "User", "login": "reviewer"}, "body": token,
                      "html_url": "https://example.invalid/review"}
            old_release = {"tag_name": "v0.2.33", "published_at": "2026-11-20",
                           "id": 10, "draft": False, "prerelease": False}
            responses = {
                f"repos/{gate.TIGHTBEAM}/releases?per_page=100": self.packages,
                f"repos/{gate.ATC}/releases?per_page=100": [old_release],
                f"repos/{gate.ATC}/pulls/45": {"merged": True, "base": {"ref": "main"},
                                             "merge_commit_sha": self.draft["source"],
                                             "user": {"login": "producer"}},
                f"repos/{gate.ATC}/issues/45/comments?per_page=100": [],
            }
            env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                   "GITHUB_REPOSITORY": gate.ATC, "GITHUB_ACTOR": "publisher",
                   "GITHUB_TRIGGERING_ACTOR": "publisher"}
            argv = ["release-gate.py", "publish", "123", str(evidence),
                    "--review-pr", "45", "--reviewer", "reviewer"]
            with (patch.object(gate, "candidate", return_value=(release, self.draft)),
                  patch.object(gate, "api", side_effect=lambda path, **kw: responses[path]),
                  patch.object(gate, "window", return_value=self.packages),
                  patch.object(gate, "package_identity", side_effect=lambda item: item),
                  patch.object(gate, "commit", return_value="0" * 40),
                  patch.object(gate, "breaking_signals", return_value=[]),
                  patch.object(gate.subprocess, "check_output", return_value=b'{"draft":false,"tag_name":"v0.2.34"}') as publish,
                  patch("sys.argv", argv), patch.dict(gate.os.environ, env),
                  patch("builtins.print")):
                with self.assertRaisesRegex(ValueError, "Missing independent release reviewer"):
                    gate.main()
                publish.assert_not_called()
                responses[f"repos/{gate.ATC}/issues/45/comments?per_page=100"] = [review]
                gate.main()
                publish.assert_called_once()
                payload = json.loads(publish.call_args.kwargs["input"])
                self.assertFalse(payload["draft"])
                self.assertTrue(payload["body"].startswith(gate.COMPAT))
