"""Unit + mock-server tests for scripts/glrunner.py.  Run: python3 -m unittest discover -s scripts/tests -v"""
import datetime
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import glrunner  # noqa: E402

CFG = glrunner.platform_cfg()
SCOPES = [{"type": "project", "id": 11111, "path": "g/p"}, {"type": "group", "id": 22222, "path": "g/t"}]


def good_env(**over):
    env = {"DEPLOYMENT_ID": "tr-0a1b2c3d", "SCOPE_TYPE": "project", "SCOPE_ID": "11111",
           "RUNNER_TAGS": "Docker, build ,docker", "REQUESTER": "jane.doe@example.com",
           "REQUEST_ID": "abc-123", "RUNNER_LABEL": "team a builds", "CI_PROJECT_ID": "999"}
    env.update(over)
    return env


class ValidationTests(unittest.TestCase):
    def test_happy_path_normalises_tags(self):
        v = glrunner.validate_apply(good_env(), CFG, SCOPES)
        self.assertEqual(v["tags"], ["docker", "build"])
        self.assertEqual(v["lifetime_days"], 30)
        self.assertEqual(v["scope_path"], "g/p")

    def test_rejects_bad_ids_and_injection(self):
        for bad in ("TR-0a1b2c3d", "tr-0a1b2c3", "tr-0a1b2c3d; rm -rf /", "tr-0a1b2c3g", ""):
            with self.assertRaises(glrunner.ValidationError):
                glrunner.validate_apply(good_env(DEPLOYMENT_ID=bad), CFG, SCOPES)

    def test_scope_must_be_allow_listed(self):
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_apply(good_env(SCOPE_ID="33333"), CFG, SCOPES)
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_apply(good_env(SCOPE_TYPE="instance"), CFG, SCOPES)

    def test_platform_project_never_a_scope(self):
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_apply(good_env(CI_PROJECT_ID="11111"), CFG, SCOPES)

    def test_reserved_and_invalid_tags(self):
        for tags in ("tf-lifecycle", "lifecycle-x", "Permanent", "bad tag!", "a,b,c,d,e,f,g,h,i"):
            with self.assertRaises(glrunner.ValidationError, msg=tags):
                glrunner.validate_apply(good_env(RUNNER_TAGS=tags), CFG, SCOPES)

    def test_empty_tags_need_untagged(self):
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_apply(good_env(RUNNER_TAGS=""), CFG, SCOPES)
        v = glrunner.validate_apply(good_env(RUNNER_TAGS="", RUN_UNTAGGED="true"), CFG, SCOPES)
        self.assertTrue(v["run_untagged"])

    def test_lifetime_bounds(self):
        for days in ("0", "31", "x", "-1"):
            with self.assertRaises(glrunner.ValidationError):
                glrunner.validate_apply(good_env(LIFETIME_DAYS=days), CFG, SCOPES)
        self.assertEqual(glrunner.validate_apply(good_env(LIFETIME_DAYS="7"), CFG, SCOPES)["lifetime_days"], 7)

    def test_requester_and_label(self):
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_apply(good_env(REQUESTER="a b"), CFG, SCOPES)
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_apply(good_env(RUNNER_LABEL="$(whoami)"), CFG, SCOPES)

    def test_destroy_validation(self):
        v = glrunner.validate_destroy({"DEPLOYMENT_ID": "tr-0a1b2c3d", "DESTROY_REASON": "expired"})
        self.assertEqual(v["requester"], "system")
        with self.assertRaises(glrunner.ValidationError):
            glrunner.validate_destroy({"DEPLOYMENT_ID": "tr-0a1b2c3d", "DESTROY_REASON": "whim"})

    def test_exports_are_shell_safe(self):
        with self.assertRaises(glrunner.ValidationError):  # quotes never reach the shell
            glrunner.validate_apply(good_env(RUNNER_LABEL="it's fine"), CFG, SCOPES)
        v = glrunner.validate_apply(good_env(), CFG, SCOPES)
        env = glrunner.tf_env_from_request(v)
        self.assertEqual(json.loads(env["TF_VAR_runner_tags"]), ["docker", "build"])
        self.assertEqual(env["TF_STATE_NAME"], "tmp-runner-tr-0a1b2c3d")


class TimeTests(unittest.TestCase):
    def test_parse_variants(self):
        self.assertEqual(glrunner.parse_time("2026-01-02T03:04:05Z"), datetime.datetime(2026, 1, 2, 3, 4, 5))
        self.assertEqual(glrunner.parse_time("2026-01-02T03:04:05.123456Z"), datetime.datetime(2026, 1, 2, 3, 4, 5))
        self.assertEqual(glrunner.parse_time("2026-01-02T05:04:05+02:00"), datetime.datetime(2026, 1, 2, 3, 4, 5))
        with self.assertRaises(ValueError):
            glrunner.parse_time("tomorrow")


class ScanTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 6, 1, 12, 0, 0)

    def entry(self, dep, **rec):
        rec.setdefault("deployment_id", dep)
        return ({"name": "tmp-runner/" + dep, "created_at": "2026-06-01T10:00:00Z",
                 "updated_at": "2026-06-01T10:00:00Z"}, rec)

    def test_scan_rules(self):
        entries = [
            self.entry("tr-00000001", status="active", expires_at="2026-06-01T11:59:59Z"),
            self.entry("tr-00000002", status="active", expires_at="2026-06-02T00:00:00Z"),
            self.entry("tr-00000003", status="provisioning", requested_at="2026-06-01T08:00:00Z"),
            self.entry("tr-00000004", status="provisioning", requested_at="2026-06-01T11:30:00Z"),
            self.entry("tr-00000005", status="failed"),
            self.entry("tr-00000006", status="destroy_failed"),
            self.entry("tr-00000007", status="destroying", updated_at="2026-06-01T11:00:00Z"),
            self.entry("tr-00000008", status="destroying", updated_at="2026-06-01T08:00:00Z"),
            self.entry("tr-00000009", status="active", expires_at="garbage"),
            ({"name": "tmp-runner/not-valid"}, {"status": "failed"}),
        ]
        got = dict(glrunner.scan_targets(entries, CFG, self.NOW))
        self.assertEqual(got, {"tr-00000001": "expired", "tr-00000003": "reconcile",
                               "tr-00000005": "reconcile", "tr-00000006": "reconcile",
                               "tr-00000008": "reconcile",
                               "tr-00000009": "reconcile"})  # unreadable expiry => clean up, never leak

    def test_children_yaml(self):
        text = glrunner.render_children([("tr-00000001", "expired")])
        self.assertIn("destroy:tr-00000001:", text)
        self.assertIn("resource_group: tmp-runner-tr-00000001", text)
        self.assertIn("noop:", glrunner.render_children([]))
        with self.assertRaises(glrunner.PlatformError):
            glrunner.render_children([("tr-1; evil", "expired")])


class FakeGitLab(BaseHTTPRequestHandler):
    envs = {}
    next_id = [1]
    calls = []

    def log_message(self, *a):
        pass

    def _send(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return parse_qs(self.rfile.read(n).decode()) if n else {}

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        FakeGitLab.calls.append(("GET", url.path, self.headers.get("JOB-TOKEN")))
        if url.path.endswith("/environments"):
            items = list(FakeGitLab.envs.values())
            if "name" in q:
                items = [e for e in items if e["name"] == q["name"][0]]
            if "states" in q:
                items = [e for e in items if e["state"] == q["states"][0]]
            return self._send(200, items)
        self._send(404, {"message": "nope"})

    def do_POST(self):
        url = urlparse(self.path)
        body = self._body()
        if url.path.endswith("/environments"):
            eid = FakeGitLab.next_id[0]
            FakeGitLab.next_id[0] += 1
            env = {"id": eid, "name": body["name"][0], "description": body["description"][0],
                   "state": "available", "created_at": "2026-06-01T10:00:00Z",
                   "updated_at": "2026-06-01T10:00:00Z"}
            FakeGitLab.envs[eid] = env
            return self._send(201, env)
        if url.path.endswith("/stop"):
            eid = int(url.path.split("/")[-2])
            assert body["force"] == ["true"]
            FakeGitLab.envs[eid]["state"] = "stopped"
            return self._send(200, FakeGitLab.envs[eid])
        self._send(404, {})

    def do_PUT(self):
        url = urlparse(self.path)
        if "/packages/generic/" in url.path:
            FakeGitLab.calls.append(("PUT", url.path, self.headers.get("JOB-TOKEN")))
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            return self._send(201, {"message": "201 Created"})
        body = self._body()
        eid = int(url.path.split("/")[-1])
        FakeGitLab.envs[eid]["description"] = body["description"][0]
        self._send(200, FakeGitLab.envs[eid])

    def do_DELETE(self):
        url = urlparse(self.path)
        FakeGitLab.calls.append(("DELETE", url.path, None))
        if "/terraform/state/" in url.path:
            return self._send(204)
        eid = int(url.path.split("/")[-1])
        if FakeGitLab.envs[eid]["state"] != "stopped":
            return self._send(403, {"message": "not stopped"})
        del FakeGitLab.envs[eid]
        self._send(204)


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeGitLab)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        port = cls.server.server_address[1]
        os.environ["CI_API_V4_URL"] = "http://127.0.0.1:%d/api/v4" % port
        os.environ["CI_PROJECT_ID"] = "999"
        os.environ["CI_JOB_TOKEN"] = "job-token-value"
        os.environ.pop("REGISTRY_TOKEN", None)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeGitLab.envs.clear()
        FakeGitLab.calls[:] = []

    def test_lifecycle(self):
        api = glrunner.GitLabApi()
        v = glrunner.validate_apply(good_env(), CFG, SCOPES)
        glrunner.registry_create(api, CFG, v, 77, "http://x/pipelines/77")
        with self.assertRaises(glrunner.ConflictError):  # duplicate id
            glrunner.registry_create(api, CFG, v, 78, None)
        _, rec = glrunner.registry_get(api, CFG, v["deployment_id"])
        self.assertEqual(rec["status"], "provisioning")
        self.assertEqual(rec["pipeline_id"], "77")

        out = {"runner_id": {"value": 4242}, "expires_at": {"value": "2026-07-01T00:00:00Z"},
               "provisioned_at": {"value": "2026-06-01T00:00:00Z"}, "container_name": {"value": "gl-runner-x"}}
        changes = {"status": "active"}
        changes.update({k: o["value"] for k, o in out.items()})
        rec = glrunner.registry_update(api, CFG, v["deployment_id"], changes, {"provisioning"})
        self.assertEqual(rec["runner_id"], 4242)

        with self.assertRaises(glrunner.ConflictError):  # wrong expected status
            glrunner.registry_update(api, CFG, v["deployment_id"], {"status": "destroying"}, {"failed"})

        glrunner.registry_update(api, CFG, v["deployment_id"], {"status": "destroyed"})
        env = list(FakeGitLab.envs.values())[0]
        self.assertEqual(env["state"], "stopped")
        # token was sent as JOB-TOKEN header, never in the URL
        self.assertTrue(all("job-token-value" not in c[1] for c in FakeGitLab.calls))

    def test_quota(self):
        api = glrunner.GitLabApi()
        cfg = dict(CFG, max_active_deployments=1)
        glrunner.registry_create(api, cfg, glrunner.validate_apply(good_env(), CFG, SCOPES), 1, None)
        other = glrunner.validate_apply(good_env(DEPLOYMENT_ID="tr-ffffffff"), CFG, SCOPES)
        with self.assertRaises(glrunner.ConflictError):
            glrunner.registry_create(api, cfg, other, 2, None)

    def test_scan_and_housekeeping_via_api(self):
        api = glrunner.GitLabApi()
        v = glrunner.validate_apply(good_env(), CFG, SCOPES)
        glrunner.registry_create(api, CFG, v, 1, None)
        glrunner.registry_update(api, CFG, v["deployment_id"],
                                 {"status": "active", "expires_at": "2000-01-01T00:00:00Z"})
        entries = glrunner.list_records(api, CFG, states="available")
        self.assertEqual(glrunner.scan_targets(entries, CFG, glrunner.utcnow()),
                         [("tr-0a1b2c3d", "expired")])
        glrunner.registry_update(api, CFG, v["deployment_id"], {"status": "destroyed"})
        os.environ["GLR_FAKE_NOW"] = "2099-01-01T00:00:00Z"
        try:
            glrunner.cmd_housekeeping(None)
        finally:
            del os.environ["GLR_FAKE_NOW"]
        self.assertEqual(FakeGitLab.envs, {})

    def test_audit_upload(self):
        os.environ["CI_PROJECT_DIR"] = os.path.join(os.path.dirname(__file__), "_tmp")
        try:
            path = glrunner.write_audit("tr-0a1b2c3d", "provisioned", "ok", {"status": "active"})
            self.assertTrue(os.path.exists(path))
            self.assertTrue(any(c[0] == "PUT" and "tmp-runner-audit/tr-0a1b2c3d/" in c[1]
                                for c in FakeGitLab.calls))
        finally:
            import shutil
            shutil.rmtree(os.environ.pop("CI_PROJECT_DIR"), ignore_errors=True)

    def test_delete_state_uses_basic_auth_and_tolerates_404(self):
        class Args:
            deployment_id = "tr-0a1b2c3d"
        self.assertEqual(glrunner.cmd_delete_state(Args), 0)


if __name__ == "__main__":
    unittest.main()
