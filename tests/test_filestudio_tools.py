"""Tests de l'intégration FileStudio : vrais appels HTTP vers un serveur local (aucun mock de requests)."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import filestudio_tools as fs  # noqa: E402

TOKEN = "test-token-XYZ"
SEEN = []
MODE = {"v": "ok"}


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def do_GET(self):
        self._send(200, {"status": "ok"}) if self.path == "/healthz" else self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "user": self.headers.get("X-End-User"), "body": body})
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"error": "Invalid or missing API key."})
        if MODE["v"] == "500":
            return self._send(500, {"error": "boom internal /secret/path"})
        if MODE["v"] == "flaky" and len([s for s in SEEN if s["path"] == self.path]) % 2 == 1:
            return self._send(503, {})
        if self.path == "/tools/create_document":
            if not body.get("content"):
                return self._send(400, {"ok": False, "error": "'content' (Markdown text) is required.", "code": "invalid_input"})
            return self._send(200, {"ok": True, "result": {"file_id": "abc", "filename": "x.pdf", "download_url": "https://h/files/abc?sig=1"}})
        if self.path == "/tools/get_file_link":
            return self._send(404, {"ok": False, "error": "File not found or expired.", "code": "not_found"})
        return self._send(200, {"ok": True, "result": {"files": []}})


class FileStudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        SEEN.clear(); MODE["v"] = "ok"
        fs._hits.clear()
        self.env = patch.dict(os.environ, {"FILESTUDIO_API_TOKEN": TOKEN, "FILESTUDIO_URL": self.url,
                                           "FILESTUDIO_RETRIES": "1", "FILESTUDIO_CONNECT_TIMEOUT": "2",
                                           "FILESTUDIO_READ_TIMEOUT": "5"})
        self.env.start()
        # le stub tourne en http local : on autorise http uniquement pour ces tests
        self.https = patch.object(fs, "is_configured", lambda: bool(fs._token()))
        self.https.start()

    def tearDown(self):
        self.env.stop(); self.https.stop()

    # --- définition des outils
    def test_eight_native_tools_registered(self):
        names = {t["function"]["name"] for t in fs.tools_definition()}
        self.assertEqual(names, {"fs_create_document", "fs_create_spreadsheet", "fs_create_presentation", "fs_create_chart",
                                 "fs_read_file", "fs_list_files", "fs_get_file_link", "fs_delete_file"})
        for t in fs.tools_definition():
            self.assertEqual(t["function"]["parameters"]["type"], "object")

    def test_tools_hidden_when_not_configured(self):
        self.https.stop()
        with patch.dict(os.environ, {"FILESTUDIO_API_TOKEN": ""}):
            self.assertEqual(fs.tools_definition(), [])
            self.assertFalse(fs.execute("fs_create_document", {"content": "x"}, 1)["success"])
        self.https.start()

    def test_https_required(self):
        self.https.stop()
        self.assertFalse(fs.is_configured())  # URL http://127... + jeton => refusé en production
        self.https.start()

    def test_legacy_mcp_url_variable_accepted(self):
        with patch.dict(os.environ, {"FILESTUDIO_URL": "", "FILESTUDIO_MCP_URL": "https://a.hf.space/mcp"}):
            self.assertEqual(fs._base_url(), "https://a.hf.space")

    # --- appels réels
    def test_success_sends_token_and_user_isolation_header(self):
        r = fs.execute("fs_create_document", {"title": "T", "content": "# a"}, 42)
        self.assertTrue(r["success"])
        self.assertEqual(r["data"]["download_url"], "https://h/files/abc?sig=1")
        self.assertEqual(SEEN[0]["auth"], f"Bearer {TOKEN}")
        self.assertEqual(SEEN[0]["user"], "mindus-42")
        self.assertEqual(SEEN[0]["body"]["title"], "T")
        self.assertNotIn(TOKEN, json.dumps(r))

    def test_model_gets_actionable_error_for_bad_input(self):
        r = fs.execute("fs_create_document", {"content": ""}, 1)
        self.assertFalse(r["success"])
        self.assertIn("content", r["error"])
        self.assertEqual(r["code"], "invalid_input")
        self.assertEqual(len(SEEN), 1)  # pas de reprise sur une 400

    def test_not_found_passed_through(self):
        r = fs.execute("fs_get_file_link", {"file_id": "zzz"}, 1)
        self.assertFalse(r["success"]); self.assertIn("expired", r["error"])

    def test_wrong_token_clear_message_no_leak(self):
        with patch.dict(os.environ, {"FILESTUDIO_API_TOKEN": "bad-token"}):
            r = fs.execute("fs_list_files", {}, 1)
        self.assertEqual(r["code"], "AUTH")
        self.assertIn("FILESTUDIO_API_TOKEN", r["error"])
        self.assertNotIn("bad-token", json.dumps(r))

    def test_retry_on_503_then_success(self):
        MODE["v"] = "flaky"
        with patch.object(fs.time, "sleep"):
            r = fs.execute("fs_list_files", {}, 1)
        self.assertTrue(r["success"]); self.assertEqual(len(SEEN), 2)

    def test_5xx_reports_only_our_own_error_name(self):
        MODE["v"] = "500"
        with patch.object(fs.time, "sleep"):
            r = fs.execute("fs_list_files", {}, 1)
        self.assertEqual(r["code"], "UPSTREAM")

    def test_5xx_hides_internal_details(self):
        MODE["v"] = "500"
        with patch.object(fs.time, "sleep"):
            r = fs.execute("fs_list_files", {}, 1)
        self.assertFalse(r["success"]); self.assertEqual(r["code"], "UPSTREAM")
        self.assertNotIn("secret", json.dumps(r))

    def test_service_down_is_handled(self):
        with patch.dict(os.environ, {"FILESTUDIO_URL": "http://127.0.0.1:9"}), patch.object(fs.time, "sleep"):
            r = fs.execute("fs_list_files", {}, 1)
        self.assertFalse(r["success"]); self.assertEqual(r["code"], "UNAVAILABLE")

    def test_rate_limit_per_user(self):
        with patch.dict(os.environ, {"FILESTUDIO_RATE_PER_MIN": "2"}):
            codes = [fs.execute("fs_list_files", {}, 7).get("code") for _ in range(3)]
            other = fs.execute("fs_list_files", {}, 8)
        self.assertEqual(codes[2], "RATE_LIMIT"); self.assertTrue(other["success"])

    def test_rejects_unknown_tool_and_bad_args(self):
        self.assertFalse(fs.execute("fs_hack", {}, 1)["success"])
        self.assertFalse(fs.execute("fs_list_files", ["x"], 1)["success"])
        self.assertEqual(fs.execute("fs_create_document", {"content": "x" * 2_100_000}, 1)["code"], "TOO_LARGE")

    def test_health(self):
        h = fs.health()
        self.assertTrue(h["reachable"]); self.assertTrue(h["auth_ok"]); self.assertNotIn(TOKEN, json.dumps(h))
        with patch.dict(os.environ, {"FILESTUDIO_API_TOKEN": "bad"}):
            self.assertFalse(fs.health()["auth_ok"])
        with patch.dict(os.environ, {"FILESTUDIO_URL": "http://127.0.0.1:9"}):
            self.assertFalse(fs.health()["reachable"])

    # --- intégration au moteur de Forge
    def test_registered_in_forge_tool_registry_and_dispatch(self):
        import chat_tools
        names = {t["function"]["name"] for t in chat_tools.get_tools_definition()}
        self.assertTrue(fs.TOOL_NAMES <= names)
        r = chat_tools.execute_tool("fs_create_document", {"title": "T", "content": "# a"}, 5)
        self.assertTrue(r["success"])
        self.assertEqual(SEEN[-1]["user"], "mindus-5")

    def test_existing_tools_untouched(self):
        import chat_tools
        names = {t["function"]["name"] for t in chat_tools.get_tools_definition()}
        for n in ("deploy_website", "get_platform_status", "list_connected_platforms"):
            self.assertIn(n, names)

    def test_notice_injected_only_for_file_topics(self):
        try:
            from chat_engine import ChatEngine as E
        except ImportError as exc:  # dépendances de production absentes (ex. httpx) dans cet environnement
            self.skipTest(str(exc))
        rx = E._FILE_TOPIC_RE
        for ok in ("Crée-moi un CV professionnel en PDF", "Transforme ces données en Excel", "Prépare une présentation PowerPoint", "fais un graphique"):
            self.assertTrue(rx.search(ok), ok)
        self.assertFalse(rx.search("Bonjour, comment ça va ?"))


class FileRoutingTests(unittest.TestCase):
    """La demande de fichier ne doit JAMAIS déclencher la carte « Créer ce site ? »."""

    FILE_ASKS = [
        "Salut je veux que tu me crée une fichier pdf qui contient le plan de la création d'un plateforme de aprantissage de langage de programmation python",
        "Crée-moi un CV professionnel en PDF",
        "Transforme ces données en fichier Excel",
        "Prépare une présentation PowerPoint sur notre application mobile",
        "Crée un graphique à partir de ces données",
        "Génère un rapport Word sur la plateforme web",
        "make me a spreadsheet of my budget",
        "liste mes fichiers",
    ]
    NOT_FILE = [
        "Crée-moi un site web pour mon restaurant",
        "Crée une landing page pour ma plateforme",
        "Comment créer un pdf avec Python ?",
        "Bonjour, ça va ?",
        "Génère un site vitrine et un PDF du menu",
    ]

    def test_detector(self):
        for t in self.FILE_ASKS:
            self.assertTrue(fs.looks_like_file_request(t), t)
        for t in self.NOT_FILE:
            self.assertFalse(fs.looks_like_file_request(t), t)

    def test_site_detectors_ignore_file_requests(self):
        import chat_site_builder as sb
        for t in self.FILE_ASKS[:6]:
            self.assertFalse(sb.wants_site_creation(t), t)
            self.assertFalse(sb.wants_project_creation(t), t)
        self.assertTrue(sb.wants_site_creation("Crée-moi un site web pour mon restaurant"))

    def test_router_returns_plain_chat_for_files(self):
        try:
            import intent_router
        except ImportError as exc:
            self.skipTest(str(exc))
        d = intent_router.decide(self.FILE_ASKS[0], None, [], None, user_id=1)
        self.assertIsNone(d.get("kind"))
        self.assertEqual(d.get("reason"), "file_request")

    def test_report_uses_only_real_results(self):
        calls = [{"name": "fs_create_document", "result": {"success": True, "data": {
            "filename": "Plan.pdf", "download_url": "https://h/files/a?sig=1", "size_bytes": 4096}}},
            {"name": "fs_create_chart", "result": {"success": False, "error": "bad data"}}]
        r = fs.render_report(calls, "fr")
        self.assertIn("[Plan.pdf](https://h/files/a?sig=1)", r["text"])
        self.assertEqual(r["urls"], ["https://h/files/a?sig=1"])
        self.assertIn("ready", fs.render_report(calls, "en")["text"])
        err = fs.render_report([calls[1]], "fr")
        self.assertIn("bad data", err["text"]); self.assertEqual(err["urls"], [])

    def test_invented_links_are_removed(self):
        out = fs.strip_unproven_urls("Voici http://evil.example/x.pdf et https://h/files/a?sig=1 ok", ["https://h/files/a?sig=1"])
        self.assertNotIn("evil", out); self.assertIn("https://h/files/a?sig=1", out)


if __name__ == "__main__":
    unittest.main()
