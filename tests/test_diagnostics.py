import json
import re
import unittest
from unittest.mock import patch

import diagnostics as diag


class DiagnosticsTest(unittest.TestCase):
    cfg = dict(base_url="https://example.invalid/v1", key="dummy-key", model="demo", provider="openai")

    def test_context(self):
        def echo(config, prompt, limit):
            codes = re.findall(r"RC-[a-f0-9]{10}", prompt)
            return " ".join(codes[:2]).lower().replace("-", " – "), 2222
        with patch.object(diag, "request", echo):
            rows = diag.run(dict(self.cfg, test="context", size=2048))["rows"]
        self.assertIn("2222", rows[0])
        self.assertEqual(sum("найдена" in x for x in rows), 2)
        self.assertIn("пропущена", rows[-1])

    def test_missing_usage(self):
        with patch.object(diag, "request", return_value=("OK", None)) as call:
            rows = diag.run(dict(self.cfg, test="billing"))["rows"]
            self.assertEqual(call.call_count, 3)
            self.assertTrue(all("не вернул" in row for row in rows))

    def test_reject_url(self):
        for url in ("http://example.invalid", "https://user@example.invalid", "https://example.invalid/?key=x"):
            with self.assertRaises(diag.DiagnosticError):
                diag.request(dict(self.cfg, base_url=url), "ok", 10)

    def test_redirect(self):
        with patch.object(diag.http.client, "HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value.status = 307
            error = diag.run(dict(self.cfg, test="billing"))["error"]
            self.assertIn("307", error)
            self.assertNotIn(self.cfg["key"], error)
            self.assertEqual(conn.return_value.request.call_count, 1)

    def test_protocols(self):
        for provider, path, data in [
            ("anthropic", "/v1/messages", dict(content=[dict(type="text", text="OK")], usage=dict(input_tokens=7))),
            ("openai", "/v1/chat/completions", dict(choices=[dict(message=dict(content="OK"))], usage=dict(prompt_tokens=7)))
        ]:
            with patch.object(diag.http.client, "HTTPSConnection") as conn:
                reply = conn.return_value.getresponse.return_value
                reply.status = 200
                reply.read.return_value = json.dumps(data).encode()
                self.assertEqual(diag.request(dict(self.cfg, provider=provider), "hello", 10), ("OK", 7))
                self.assertEqual(conn.return_value.request.call_args.args[1], path)

    def test_dubias_unusable(self):
        with patch.object(diag, "request", return_value=("OK", None)) as call:
            rows = diag.run(dict(self.cfg, test="dubias"))["rows"]
            self.assertEqual(call.call_count, 3)
            self.assertIn("0/3", rows[0])
