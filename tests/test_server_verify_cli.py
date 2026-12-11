import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from api_mock_lab import MockServer, RouteSet, Verifier
from api_mock_lab.cli import main as cli_main
from api_mock_lab.journal import Journal


def call(url, method="GET", body=None, headers=None):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), dict(e.headers)


ROUTES = {"routes": [
    {"id": "get-user", "method": "GET", "path": "/users/{id}",
     "response": {"status": 200, "headers": {"x-echo": "{{header.x-tenant}}"},
                  "body": {"id": "{{id}}", "verbose": "{{query.verbose}}"}}},
    {"id": "create-user", "method": "POST", "path": "/users",
     "body": {"subset": {"name": "Ada"}},
     "response": {"status": 201, "body": {"created": "{{body.name}}", "age": "{{body.age}}"}}},
    {"id": "job", "method": "GET", "path": "/jobs/{job_id}",
     "scenario": {"mode": "repeat_last", "responses": [
         {"status": 202, "body": {"state": "pending"}},
         {"status": 202, "body": {"state": "running"}},
         {"status": 200, "body": {"state": "done"}}]}},
    {"id": "job-cycle", "method": "GET", "path": "/cycle",
     "scenario": {"mode": "cycle", "responses": [
         {"status": 200, "body": {"n": 1}}, {"status": 201, "body": {"n": 2}}]}},
    {"id": "always-error", "method": "GET", "path": "/boom",
     "fault": {"error_rate": 1.0, "seed": 5, "error_status": 503},
     "response": {"status": 200, "body": {"ok": True}}},
    {"id": "dropper", "method": "GET", "path": "/drop",
     "fault": {"drop_rate": 1.0, "seed": 5},
     "response": {"status": 200, "body": {"ok": True}}},
    {"id": "tiny-delay", "method": "GET", "path": "/slow",
     "latency": {"fixed_ms": 2},
     "response": {"status": 200, "body": {"slow": True}}},
]}


class ServerTestBase(unittest.TestCase):
    def setUp(self):
        self.server = MockServer(RouteSet.from_dict(ROUTES)).start()
        self.addCleanup(self.server.stop)
        self.base = self.server.url


class TestServer(ServerTestBase):
    def test_port_zero_and_templated_response(self):
        self.assertGreater(self.server.port, 0)
        status, body, headers = call(
            f"{self.base}/users/42?verbose=true", headers={"X-Tenant": "acme"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"id": "42", "verbose": "true"})
        self.assertEqual(headers.get("X-Echo") or headers.get("x-echo"), "acme")

    def test_post_body_templating_typed(self):
        status, body, _ = call(f"{self.base}/users", method="POST",
                               body={"name": "Ada", "age": 30})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(body), {"created": "Ada", "age": 30})

    def test_body_mismatch_is_404(self):
        status, body, _ = call(f"{self.base}/users", method="POST", body={"name": "Bob"})
        self.assertEqual(status, 404)
        self.assertIn("no route matched", body)

    def test_unmatched_route_404_and_journaled(self):
        status, _, _ = call(f"{self.base}/nope")
        self.assertEqual(status, 404)
        entry = self.server.journal.entries[-1]
        self.assertIsNone(entry.matched_route)
        self.assertEqual(entry.status, 404)

    def test_scenario_sequence_repeat_last(self):
        statuses, states = [], []
        for _ in range(4):
            status, body, _ = call(f"{self.base}/jobs/j1")
            statuses.append(status)
            states.append(json.loads(body)["state"])
        self.assertEqual(statuses, [202, 202, 200, 200])
        self.assertEqual(states, ["pending", "running", "done", "done"])

    def test_scenario_cycle(self):
        statuses = [call(f"{self.base}/cycle")[0] for _ in range(4)]
        self.assertEqual(statuses, [200, 201, 200, 201])

    def test_error_injection(self):
        status, body, _ = call(f"{self.base}/boom")
        self.assertEqual(status, 503)
        self.assertIn("injected fault", body)
        self.assertEqual(self.server.journal.entries[-1].status, 503)

    def test_dropped_connection(self):
        with self.assertRaises((urllib.error.URLError, ConnectionError, OSError)):
            call(f"{self.base}/drop")
        entry = self.server.journal.entries[-1]
        self.assertTrue(entry.dropped)
        self.assertEqual(entry.status, 0)
        self.assertEqual(entry.matched_route, "dropper")

    def test_tiny_latency_still_responds_and_records_delay(self):
        status, body, _ = call(f"{self.base}/slow")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"slow": True})
        self.assertEqual(self.server.journal.entries[-1].delay_ms, 2.0)

    def test_journal_records_everything(self):
        call(f"{self.base}/users/7?verbose=false", headers={"X-Tenant": "acme"})
        call(f"{self.base}/users", method="POST", body={"name": "Ada", "age": 30})
        entries = self.server.journal.entries
        self.assertEqual(len(entries), 2)
        first = entries[0]
        self.assertEqual((first.method, first.path), ("GET", "/users/7"))
        self.assertEqual(first.query, {"verbose": "false"})
        self.assertEqual(first.path_params, {"id": "7"})
        self.assertEqual(first.matched_route, "get-user")
        self.assertEqual(first.status, 200)
        self.assertTrue(first.timestamp)
        self.assertEqual(entries[1].json_body, {"name": "Ada", "age": 30})

    def test_reset_clears_journal_and_scenarios(self):
        call(f"{self.base}/jobs/j1")
        call(f"{self.base}/jobs/j1")
        self.server.reset()
        self.assertEqual(len(self.server.journal), 0)
        status, body, _ = call(f"{self.base}/jobs/j1")
        self.assertEqual(json.loads(body)["state"], "pending")


class TestVerify(ServerTestBase):
    def setUp(self):
        super().setUp()
        call(f"{self.base}/users/1")
        call(f"{self.base}/users/2")
        call(f"{self.base}/users", method="POST", body={"name": "Ada", "age": 30})
        self.verifier = Verifier(self.server.journal)

    def test_assert_called_times_pass(self):
        self.verifier.assert_called("get-user", times=2)
        self.verifier.assert_called("get-user", at_least=1)
        self.verifier.assert_called("get-user", at_most=3)
        self.verifier.assert_not_called("job")
        self.assertEqual(self.verifier.count("get-user"), 2)

    def test_assert_called_times_fail_message(self):
        with self.assertRaises(AssertionError) as cm:
            self.verifier.assert_called("get-user", times=3)
        self.assertIn("get-user", str(cm.exception))
        self.assertIn("called 2 time(s)", str(cm.exception))

    def test_assert_at_least_fail(self):
        with self.assertRaises(AssertionError):
            self.verifier.assert_called("job", at_least=1)

    def test_body_subset_filter(self):
        self.verifier.assert_called("create-user", times=1, body_subset={"name": "Ada"})
        with self.assertRaises(AssertionError):
            self.verifier.assert_called("create-user", times=1, body_subset={"name": "Bob"})

    def test_status_filter(self):
        self.verifier.assert_called("create-user", times=1, status=201)
        self.verifier.assert_called("create-user", times=0, status=500)

    def test_assert_total(self):
        self.verifier.assert_total(3)
        with self.assertRaises(AssertionError):
            self.verifier.assert_total(4)


class TestJournalPersistenceAndCli(ServerTestBase):
    def test_journal_file_roundtrip_and_cli_verify(self):
        call(f"{self.base}/users/9")
        call(f"{self.base}/users", method="POST", body={"name": "Ada", "age": 30})
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "journal.json"
            expect_path = Path(tmp) / "expect.json"
            self.server.journal.save(journal_path)

            loaded = Journal.load(journal_path)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded.entries[0].path_params, {"id": "9"})

            expect_path.write_text(json.dumps([
                {"route": "get-user", "times": 1},
                {"route": "create-user", "at_least": 1, "body_subset": {"name": "Ada"}},
            ]), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = cli_main(["verify", "--journal", str(journal_path),
                               "--expect", str(expect_path)])
            self.assertEqual(rc, 0)
            self.assertIn("OK", out.getvalue())

            expect_path.write_text(json.dumps([{"route": "get-user", "times": 5}]),
                                   encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = cli_main(["verify", "--journal", str(journal_path),
                               "--expect", str(expect_path)])
            self.assertEqual(rc, 1)
            self.assertIn("FAIL", out.getvalue())

            out = io.StringIO()
            with redirect_stdout(out):
                rc = cli_main(["journal", "--journal", str(journal_path),
                               "--route", "get-user"])
            self.assertEqual(rc, 0)
            self.assertIn("GET", out.getvalue())
            self.assertIn("/users/9", out.getvalue())
            self.assertNotIn("/users  ->", out.getvalue())

    def test_journal_persisted_live_to_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = Path(tmp) / "live.json"
            with MockServer(RouteSet.from_dict(ROUTES), journal_path=journal_path) as srv:
                call(f"{srv.url}/users/3")
                data = json.loads(journal_path.read_text(encoding="utf-8"))
                self.assertEqual(len(data), 1)
                self.assertEqual(data[0]["matched_route"], "get-user")

    def test_cli_missing_file_returns_2(self):
        rc = cli_main(["journal", "--journal", "/nonexistent/nope.json"])
        self.assertEqual(rc, 2)

    def test_examples_routes_load_and_serve(self):
        examples = Path(__file__).resolve().parent.parent / "examples" / "routes.json"
        route_set = RouteSet.from_json_file(examples)
        self.assertGreaterEqual(len(route_set.routes), 5)
        with MockServer(route_set) as srv:
            status, body, _ = call(f"{srv.url}/users/me")
            self.assertEqual(json.loads(body)["id"], "me")  # static beats {id}
            statuses = [call(f"{srv.url}/jobs/j9")[0] for _ in range(3)]
            self.assertEqual(statuses, [202, 202, 200])


if __name__ == "__main__":
    unittest.main()
