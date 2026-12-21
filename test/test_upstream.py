import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from atc_upstream import Gateway, PackagedCLI


def page(rows, more=False, cursor=None, before=False):
    return {"schemaVersion": 1, "items": rows, "page": {
        "hasMoreBefore": before, "hasMoreAfter": more, "newestCursor": cursor}}


class ReadCompletionTest(unittest.TestCase):
    def setUp(self):
        self.gateway = Gateway("http://example.invalid", Mock())

    def test_finish_time_uses_latest_matching_disposition_not_other_trace_events(self):
        self.gateway.cli.read.return_value = {
            "workItem": {"id": "work", "state": "iceboxed"},
            "timeline": [
                {"type": "causal_event", "kind": "disposition_transition", "jobRef": "work",
                 "at": 10, "seqTiebreak": 1, "detail": {"toState": "closed"}},
                {"type": "causal_event", "kind": "disposition_transition", "jobRef": "work",
                 "at": 20, "seqTiebreak": 2, "detail": {"toState": "open"}},
                {"type": "causal_event", "kind": "disposition_transition", "jobRef": "work",
                 "at": 30, "seqTiebreak": 3, "detail": {"toState": "iceboxed"}},
                {"type": "attest", "at": 40},
            ]}
        result = self.gateway.read("finish-time", "work")
        self.assertTrue(result.complete)
        self.assertEqual(30, result.rows[0]["finishedAt"])
        self.gateway.cli.read.assert_called_once_with("work-item-trace", work_item_id="work")
        self.gateway.cli.read.return_value["workItem"]["state"] = "closed"
        self.assertIsNone(self.gateway.read("finish-time", "work").rows[0]["finishedAt"])
        self.gateway.cli.read.side_effect = ValueError("unavailable")
        self.assertFalse(self.gateway.read("finish-time", "work").complete)

    def test_item_assignment_membership_keeps_order_without_historical_rows(self):
        self.gateway.cli.read.return_value = {
            "workItem": {"id": "work", "body": "large item detail"},
            "assignments": [{"id": "last", "workItemId": "work", "note": "detail"},
                            {"id": "first", "workItemId": "work"}]}
        result = self.gateway.assignment_membership("work")
        self.assertTrue(result.complete)
        self.assertEqual([{"id": "last"}, {"id": "first"}], result.rows)
        self.gateway.cli.read.assert_called_once_with("work-item-get", work_item_id="work")
        self.gateway.cli.read.return_value["assignments"] = []
        self.assertTrue(self.gateway.assignment_membership("work").complete)
        self.gateway.cli.read.return_value["assignments"] = [{"id": "foreign", "workItemId": "other"}]
        self.assertFalse(self.gateway.assignment_membership("work").complete)
        self.gateway.cli.read.side_effect = ValueError("unavailable")
        self.assertFalse(self.gateway.assignment_membership("work").complete)

    def test_walks_every_page_before_claiming_complete(self):
        self.gateway.request = Mock(side_effect=[
            page([{"id": "a"}], True, "cursor"), page([{"id": "b"}])])
        result = self.gateway.collection("/api/work-items")
        self.assertTrue(result.complete)
        self.assertEqual(["a", "b"], [r["id"] for r in result.rows])
        first_query = parse_qs(urlsplit(self.gateway.request.call_args_list[0].args[0]).query)
        second_query = parse_qs(urlsplit(self.gateway.request.call_args_list[1].args[0]).query)
        self.assertEqual(["false"], first_query["tail"])
        self.assertEqual(["cursor"], second_query["after"])
        self.assertNotIn("tail", second_query)

    def test_full_item_membership_joins_trace_fields_without_adding_linked_reviews(self):
        member = {"id": "direct", "workItemId": "work", "holderKey": "author", "state": "closed"}
        trace_member = dict(member, files=["src/file"], commitRefCorrections=[{"id": "correction"}])
        membership = {"workItem": {"id": "work"}, "assignments": [member]}
        trace = {"workItem": {"id": "work"}, "assignments": [
            {"id": "linked-review", "files": []}, trace_member]}
        self.gateway.cli.read.side_effect = [membership, trace]
        result = self.gateway.assignment_membership("work", include_rows=True)
        self.assertTrue(result.complete, result.error)
        self.assertEqual([trace_member], result.rows)
        trace["assignments"] = []
        self.gateway.cli.read.side_effect = [membership, trace]
        self.assertFalse(self.gateway.assignment_membership("work", include_rows=True).complete)

    def test_every_paged_collection_starts_at_head(self):
        resources = (
            "work-items", "sessions", "decision-requests",
            "turns", "wakes", "messages",
        )
        for resource in resources:
            with self.subTest(resource=resource):
                self.gateway.request = Mock(return_value=page([]))
                scope = "agent s_example" if resource in {"turns", "wakes", "messages"} else None
                result = self.gateway.read(resource, scope)
                self.assertTrue(result.complete)
                query = parse_qs(urlsplit(
                    self.gateway.request.call_args.args[0]).query)
                self.assertEqual(["false"], query["tail"])
                self.assertEqual(["500"], query["limit"])

    def test_failed_second_page_keeps_first_page_partial(self):
        self.gateway.request = Mock(side_effect=[
            page([{"id": "a"}], True, "cursor"), OSError("connection lost")])
        result = self.gateway.collection("/api/work-items")
        self.assertFalse(result.complete)
        self.assertEqual([{"id": "a"}], result.rows)
        self.assertEqual(2, result.page)

    def test_artifact_inventory_folds_production_scale_pages_and_marks_failed_walk_partial(self):
        def request(path):
            url = urlsplit(path)
            self.assertEqual("/api/artifacts", url.path)
            query = parse_qs(url.query)
            offset = int(query.get("after", ["0"])[0])
            end = min(offset + 500, 162_500)
            return page([{"artifactId": str(i), "workItemId": f"item-{i % 100}",
                          "updatedAt": i + 1} for i in range(offset, end)],
                        end < 162_500, str(end), offset > 0)

        self.gateway.request = request
        result = self.gateway.read("artifacts")
        self.assertTrue(result.complete)
        self.assertEqual([], result.rows)
        self.assertEqual(325, result.page)
        self.assertEqual(162_500, result.folded.activity["item-99"])
        self.assertEqual(100, len(result.folded.activity))
        self.gateway.request = Mock(side_effect=[request("/api/artifacts"), TimeoutError()])
        result = self.gateway.read("artifacts")
        self.assertFalse(result.complete)
        self.assertEqual(500, result.folded.activity["item-99"])
        self.gateway.cli.read.assert_not_called()

    def test_missing_or_repeated_cursor_cannot_certify_absence(self):
        self.gateway.request = Mock(side_effect=[
            page([{"id": "a"}], True, "cursor"),
            page([{"id": "b"}], True, "cursor")])
        self.assertFalse(self.gateway.collection("/api/work-items").complete)

    def test_read_adapter_cannot_dispatch_mutation_commands(self):
        self.gateway.request = Mock()
        with self.assertRaises(ValueError):
            self.gateway.command("work-item-close", work_item_id="a")
        self.gateway.request.assert_not_called()

    def test_first_page_with_older_rows_missing_is_partial_even_with_next_page(self):
        first = page([{"id": "b"}], True, "cursor")
        first["page"]["hasMoreBefore"] = True
        self.gateway.request = Mock(return_value=first)
        result = self.gateway.collection("/api/work-items")
        self.assertFalse(result.complete)
        self.assertEqual([{"id": "b"}], result.rows)
        self.gateway.request.assert_called_once()

    def test_unknown_schema_cannot_establish_complete_or_empty_state(self):
        unknown = dict(page([]), schemaVersion=2)
        self.gateway.request = Mock(return_value=unknown)
        self.assertFalse(self.gateway.collection("/api/work-items").complete)
        self.assertFalse(self.gateway.detail("work-items", "work").complete)


class PackagedCLITest(unittest.TestCase):
    def setUp(self):
        self.cli = PackagedCLI("/package/bin/tightbeam", "/scratch/base", "reader")

    @patch("atc_upstream.subprocess.run")
    def test_exact_read_arguments_and_base_without_ambient_endpoint(self, run):
        run.return_value = Mock(returncode=0, stdout='{"roles": []}')
        cases = [
            ("assignments", {"state": "all"}, ["assignments", "--state", "all"]),
            ("attests", {"assignment_id": "assignment"}, ["attests", "assignment"]),
            ("assignment-get", {"assignment_id": "assignment"}, ["assignment-get", "assignment"]),
            ("role-list", {}, ["list"]),
            ("work-item-trace", {"work_item_id":"work"}, ["work-item-trace","work"]),
            ("work-item-get", {"work_item_id":"work"}, ["work-item-get","work"]),
            ("artifacts", {}, ["artifacts"]),
        ]
        with patch.dict("os.environ", {"TIGHTBEAM_URL": "wrong-endpoint",
                                      "TIGHTBEAM_TOKEN": "ambient-test-token",
                                      "TIGHTBEAM_BASE_DIR": "/wrong/base"}):
            for verb, params, expected in cases:
                self.cli.read(verb, **params)
                self.assertEqual(["/package/bin/tightbeam", *expected, "--as-user", "reader"],
                                 run.call_args.args[0])
                options = run.call_args.kwargs
                self.assertEqual("/", options["cwd"])
                self.assertEqual("/scratch/base", options["env"]["TIGHTBEAM_BASE_DIR"])
                self.assertNotIn("TIGHTBEAM_TOKEN", options["env"])
                self.assertNotIn("TIGHTBEAM_URL", options["env"])
                self.assertNotIn("shell", options)

    @patch("atc_upstream.subprocess.run")
    def test_mutations_and_non_inventory_filters_cannot_reach_cli(self, run):
        for verb, params in [("work-item-close", {}), ("assignments", {"state": "open"}),
                             ("artifacts", {"session": "someone"})]:
            with self.assertRaises(ValueError):
                self.cli.read(verb, **params)
        run.assert_not_called()

    @patch("atc_upstream.subprocess.run")
    def test_cli_failure_is_partial_and_does_not_expose_diagnostics(self, run):
        run.return_value = Mock(returncode=1, stdout="not a result", stderr="private diagnostic")
        result = Gateway("http://example.invalid", self.cli).read("assignments")
        self.assertFalse(result.complete)
        self.assertEqual([], result.rows)
        self.assertEqual("ValueError", result.error)
        self.assertNotIn("private", str(result))

    @patch("atc_upstream.subprocess.run")
    def test_assignment_corrections_survive_cli_projection(self, run):
        run.return_value = Mock(returncode=0, stdout=(
            '{"id":"assignment","commitRefCorrections":'
            '[{"actorRef":"author","commitRefs":[{"commit":"abc"}]}]}'))
        result = Gateway("http://example.invalid", self.cli).detail(
            "assignments", "assignment")
        self.assertTrue(result.complete)
        self.assertEqual("author", result.rows[0]["commitRefCorrections"][0]["actorRef"])

    def test_missing_explicit_target_is_not_an_ambient_base_fallback(self):
        with self.assertRaises(ValueError):
            PackagedCLI("tightbeam", "/scratch/base", "reader")
        with self.assertRaises(ValueError):
            PackagedCLI("/package/bin/tightbeam", "relative-base", "reader")
