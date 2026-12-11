"""The optional access token: off by default, and when set, no request gets in without it.

The Android app starts the service with a token because any app on a phone can reach 127.0.0.1. The token travels in
the X-MarkZero-Token header, as a Bearer token or in the markzeropdf_token cookie. The Host and Origin checks stay as
they are. One request may come without it: the answer to a ChatGPT sign-in that this service started, finished in a
browser outside the app."""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import qc
import store

TOKEN = "t0ken-for-the-tests_0123456789abcdef"


class Running(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = patch.object(store, "DATA", self.root / "data"); data.start(); self.addCleanup(data.stop)
        store.initialize()

    def serve(self, token=None):
        server = qc.LocalServer(("127.0.0.1", 0), qc.Handler, access_token=token)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        self.port = server.server_port
        return f"http://127.0.0.1:{server.server_port}"

    def ask(self, url, body=None, **headers):
        """Status and body of one request, with the headers given (None leaves a header out)."""
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(url, data=data, headers={k.replace("_", "-"): v for k, v in headers.items() if v is not None})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()


class WithoutToken(Running):
    def test_nothing_changes_when_no_token_is_set(self):
        base = self.serve()
        self.assertEqual(self.ask(base + "/health")[0], 200)
        self.assertEqual(self.ask(base + "/api/catalog", {}, X_Actor="Tester")[0], 200)
        status, page = self.ask(base + "/")
        self.assertEqual(status, 200); self.assertIn(b"<html", page.lower())

    def test_a_server_made_by_hand_has_no_token(self):
        self.assertIsNone(qc.LocalServer.access_token)


class WithToken(Running):
    def test_requests_without_the_token_are_refused(self):
        base = self.serve(TOKEN)
        for path in ("/health", "/", "/index.html", "/openapi.json", "/guide", "/vendor/pdf.min.mjs", "/export/R/xlsx"):
            status, body = self.ask(base + path)
            self.assertEqual(status, 401, path)
            self.assertIn("access token", json.loads(body)["error"])
        self.assertEqual(self.ask(base + "/api/catalog", {}, X_Actor="Tester")[0], 401)
        self.assertEqual(self.ask(base + "/api/update_status", {}, Origin=base)[0], 401, "internal operations too")

    def test_a_wrong_or_partial_token_is_refused(self):
        base = self.serve(TOKEN)
        for wrong in (TOKEN[:-1], TOKEN + "x", TOKEN.upper(), "", "Bearer"):
            self.assertEqual(self.ask(base + "/health", X_MarkZero_Token=wrong)[0], 401, wrong)
        self.assertEqual(self.ask(base + "/health", Authorization="Bearer " + TOKEN[:-2])[0], 401)
        self.assertEqual(self.ask(base + "/health", Cookie="markzeropdf_token=nope")[0], 401)
        self.assertEqual(self.ask(base + "/health", Cookie="other=" + TOKEN)[0], 401, "only the token's own cookie counts")

    def test_the_token_is_taken_from_a_header_a_bearer_token_or_a_cookie(self):
        base = self.serve(TOKEN)
        self.assertEqual(self.ask(base + "/health", X_MarkZero_Token=TOKEN)[0], 200)
        self.assertEqual(self.ask(base + "/health", Authorization="Bearer " + TOKEN)[0], 200)
        self.assertEqual(self.ask(base + "/health", Cookie="a=b; markzeropdf_token=" + TOKEN + "; c=d")[0], 200)
        status, page = self.ask(base + "/", Cookie="markzeropdf_token=" + TOKEN)
        self.assertEqual(status, 200); self.assertIn(b"<html", page.lower())
        status, body = self.ask(base + "/api/catalog", {}, X_Actor="Tester", X_MarkZero_Token=TOKEN)
        self.assertEqual(status, 200); self.assertIn("projects", json.loads(body))
        self.assertEqual(self.ask(base + "/health", Cookie='markzeropdf_token="broken')[0], 401, "a malformed cookie is no token")

    def test_the_host_and_origin_checks_still_apply_with_the_token(self):
        base = self.serve(TOKEN)
        good = dict(X_MarkZero_Token=TOKEN)
        self.assertEqual(self.ask(base + "/health", Host="evil.example:" + str(self.port), **good)[0], 403)
        self.assertEqual(self.ask(base + "/api/catalog", {}, X_Actor="Tester", Origin="http://evil.example", **good)[0], 403)
        # Operations of the dashboard alone still need the dashboard's own origin.
        self.assertEqual(self.ask(base + "/api/update_status", {}, **good)[0], 403)
        self.assertEqual(self.ask(base + "/api/update_status", {}, Origin="http://localhost:1", **good)[0], 403)
        with patch.dict(os.environ, {"MARKZERO_UPDATE_CHECK": "0"}):
            status, body = self.ask(base + "/api/update_status", {}, Origin=base, **good)
        self.assertEqual(status, 200, body); self.assertEqual(json.loads(body)["current"], qc.VERSION)

    def test_a_token_that_would_not_travel_safely_is_refused(self):
        for bad in ("short", "has space in it 0123456789", "semi;colon-0123456789", "x" * 513, 'quote"0123456789abcdef'):
            with self.assertRaises(ValueError):
                qc.LocalServer(("127.0.0.1", 0), qc.Handler, access_token=bad)
        self.assertEqual(qc.valid_token("A-b_c.d~e0123456789"), "A-b_c.d~e0123456789")

    def test_the_token_comes_from_a_file_or_the_environment(self):
        with patch.dict(os.environ, {qc.ACCESS_TOKEN_ENV: ""}):
            self.assertIsNone(qc.access_token())
        with patch.dict(os.environ, {qc.ACCESS_TOKEN_ENV: "  " + TOKEN + "\n"}):
            self.assertEqual(qc.access_token(), TOKEN)
            self.assertEqual(qc.token_headers(), {"X-MarkZero-Token": TOKEN})
        secret = self.root / "token.txt"; secret.write_text(TOKEN + "\n", encoding="utf-8")
        with patch.dict(os.environ, {qc.ACCESS_TOKEN_ENV: "something-else-0123456789"}):
            self.assertEqual(qc.access_token(secret), TOKEN, "a file named on the command line wins")
        secret.write_text("bad token", encoding="utf-8")
        with self.assertRaises(ValueError):
            qc.access_token(secret)

    def test_commands_and_agents_send_the_token_of_their_environment(self):
        base = self.serve(TOKEN)
        with patch.dict(os.environ, {qc.ACCESS_TOKEN_ENV: TOKEN}):
            self.assertIn("projects", qc.call(base, "catalog", {}, "Tester", "cli"))
        with patch.dict(os.environ, {qc.ACCESS_TOKEN_ENV: ""}):
            with self.assertRaises(store.Problem) as refused:
                qc.call(base, "catalog", {}, "Tester", "cli")
        self.assertEqual(refused.exception.status, 401)

    def test_serve_runs_in_process_on_a_free_port_and_hands_over_the_server(self):
        started, done = [], threading.Event()

        def run():
            try:
                with patch.object(qc.updates, "tidy"), patch("sys.stdout"):
                    qc.serve(0, token=TOKEN, ready=lambda server: started.append(server))
            finally:
                done.set()

        threading.Thread(target=run, daemon=True).start()
        for _ in range(100):
            if started:
                break
            time.sleep(.05)
        [server] = started
        self.assertNotEqual(server.server_port, 0)
        base = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(self.ask(base + "/health")[0], 401)
        self.assertEqual(self.ask(base + "/health", X_MarkZero_Token=TOKEN)[0], 200)
        server.shutdown()
        self.assertTrue(done.wait(5), "serve returns once the server is shut down")
        self.assertFalse((store.DATA / "in-use.json").exists(), "the workspace is released")


class OnAndroid(Running):
    def test_the_agents_tab_says_that_outside_agents_work_on_a_computer(self):
        with patch.dict(os.environ, {"MARKZERO_PLATFORM": "android"}):
            info = qc.agent_access(1234)
        self.assertEqual((info["available"], info["url"]), (False, "http://127.0.0.1:1234"))
        self.assertIn("on a computer", info["note"]); self.assertNotIn("mcp", info)
        with patch.dict(os.environ, {"MARKZERO_PLATFORM": ""}):
            self.assertIn("mcp", qc.agent_access(1234))


class SignInOutside(Running):
    """The ChatGPT sign-in, finished in the phone's browser, which has no token."""

    class Pending:
        def __init__(self, state, fails=None):
            self.state, self.fails, self.finished = state, fails, []

        def awaits(self, state):
            return state == self.state

        def finish(self, query):
            self.finished.append(query)
            if self.fails:
                raise store.Problem(self.fails, 403)

    def test_only_the_answer_to_a_sign_in_this_service_started_gets_in(self):
        base = self.serve(TOKEN)
        account = self.Pending("s" * 64)
        with patch.dict(qc.BROWSER_ACCOUNTS.accounts, {"browser": account}), patch.dict(os.environ, {qc.SIGNIN_RETURN_ENV: ""}):
            self.assertEqual(self.ask(base + "/auth/callback?code=c&state=" + "x" * 64)[0], 401)
            self.assertEqual(self.ask(base + "/auth/callback?code=c")[0], 401)
            self.assertEqual(self.ask(base + "/auth/other?state=" + "s" * 64)[0], 401)
            self.assertEqual(account.finished, [])
            status, page = self.ask(base + "/auth/callback?code=c&client_id=k&state=" + "s" * 64)
        self.assertEqual(status, 200)
        self.assertEqual(account.finished, [{"code": "c", "client_id": "k", "state": "s" * 64}])
        self.assertIn(b"Your ChatGPT account is connected.", page)
        self.assertIn(b"You can close this page.", page)
        self.assertNotIn(b"/style.css", page, "the page needs nothing the browser cannot fetch without the token")

    def test_the_page_links_back_to_the_app_and_says_what_went_wrong(self):
        base = self.serve(TOKEN)
        back = "intent://signed-in#Intent;scheme=markzeropdf;package=com.markzeropdf.app;end"
        account = self.Pending("t" * 64, fails="OpenAI sign-in identity could not be verified.")
        with patch.dict(qc.BROWSER_ACCOUNTS.accounts, {"browser": account}), patch.dict(os.environ, {qc.SIGNIN_RETURN_ENV: back}):
            status, page = self.ask(base + "/auth/callback?code=c&state=" + "t" * 64)
        self.assertEqual(status, 200)
        self.assertIn(b"OpenAI sign-in identity could not be verified.", page)
        self.assertIn(b'href="intent://signed-in#Intent;scheme=markzeropdf;package=com.markzeropdf.app;end"', page)

    def test_inside_the_app_the_sign_in_answer_takes_the_usual_way(self):
        base = self.serve(TOKEN)
        status, page = self.ask(base + "/auth/callback?code=c&state=nothing", Cookie="markzeropdf_token=" + TOKEN)
        self.assertEqual(status, 200)
        self.assertIn(b"Open assistant connections in this browser first.", page, "the usual cookie-bound sign-in")


if __name__ == "__main__":
    unittest.main()
