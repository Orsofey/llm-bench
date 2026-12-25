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
            text = " ".join(codes[:2]).lower().replace("-", " – ")
            config["_trace"].append({"request": {"method": "POST", "url": "https://example.invalid/v1/chat/completions",
                                                  "body": {"messages": [{"role": "user", "content": prompt}]}},
                                     "response": {"text": text, "input_tokens": 2222}, "http_status": 200})
            return text, 2222
        with patch.object(diag, "request", echo):
            result = diag.run(dict(self.cfg, test="context", size=2048))
            rows = result["rows"]
        self.assertIn("2222", rows[0])
        self.assertEqual(sum("найдена" in x for x in rows), 2)
        self.assertIn("пропущена", rows[-1])
        checks = result["trace"][0]["evaluation"]["checks"]
        self.assertEqual([x["found"] for x in checks], [True, True, False])
        self.assertIn("The document above", result["trace"][0]["request"]["body"]["messages"][0]["content"])
        self.assertNotIn(self.cfg["key"], json.dumps(result))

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

    def test_request_trace_is_exact_and_redacted(self):
        trace = []
        data = dict(choices=[dict(message=dict(content="OK"))], usage=dict(prompt_tokens=7), model="served-demo")
        with patch.object(diag.http.client, "HTTPSConnection") as conn:
            reply = conn.return_value.getresponse.return_value
            reply.status = 200
            reply.read.return_value = json.dumps(data).encode()
            diag.request(dict(self.cfg, _trace=trace), "Точный prompt", 10)
        sent = conn.return_value.request.call_args
        self.assertEqual(json.loads(sent.args[2]), trace[0]["request"]["body"])
        self.assertEqual(trace[0]["request"]["body"]["messages"][0]["content"], "Точный prompt")
        self.assertEqual(trace[0]["request"]["headers"]["Authorization"], "••••••••")
        self.assertEqual(trace[0]["response"]["model"], "served-demo")
        self.assertNotIn(self.cfg["key"], json.dumps(trace))

    def test_dubias_match_explanation(self):
        candidates = [
            dict(model="other", display_name="other", score=2.0, probability=.75),
            dict(model="demo", display_name="demo", score=1.0, probability=.25),
        ]
        mismatch = diag._dubias_verdict("demo", dict(results=candidates, decision="scored", used_outputs=3))
        self.assertEqual(mismatch["kind"], "mismatch")
        self.assertEqual(mismatch["claimed"]["rank"], 2)
        self.assertEqual(mismatch["claimed"]["score_gap"], 1.0)
        match_candidates = [dict(candidates[1]), dict(candidates[0], score=.5)]
        match = diag._dubias_verdict("provider/demo-20261225", dict(results=match_candidates, decision="scored", used_outputs=3))
        self.assertEqual(match["kind"], "match")
        self.assertEqual(match["predicted"]["lead_over_next"], .5)
        unknown = diag._dubias_verdict("not-in-reference-bank", dict(results=candidates))
        self.assertEqual(unknown["kind"], "not_in_bank")
        self.assertIn("не доказывает подмену", unknown["reason"])
        partial = diag._dubias_verdict("demo", dict(results=candidates, decision="partial", used_outputs=1))
        self.assertEqual(partial["kind"], "inconclusive")
        self.assertIn("1 из 3", partial["reason"])

    def test_dubias_trace_and_verdict(self):
        challenges = [dict(id=f"probe-{i}", expected_count=300, prompt=f"Prompt {i}") for i in range(3)]
        candidates = [dict(model="demo", display_name="demo", score=2.0, probability=.8),
                      dict(model="other", display_name="other", score=1.0, probability=.2)]

        class Scorer:
            def analyze(self, outputs, strict):
                return dict(decision="scored", used_outputs=3, results=candidates,
                            diagnostics=[dict(index=i, parsed_numbers=300, minimum_numbers=165,
                                              accepted=True, raw_out_of_range_count=0) for i in range(3)],
                            sequence=dict(autocorrelation=-.3, small_step_share=.02, model_like=True))

        def reply(config, prompt, limit):
            text = " ".join(str(i % 355 + 1) for i in range(300))
            config["_trace"].append({"request": {"method": "POST", "url": "https://example.invalid/v1/chat/completions",
                                                  "headers": {"Authorization": "••••••••"},
                                                  "body": {"model": "demo", "max_tokens": limit,
                                                           "messages": [{"role": "user", "content": prompt}]}},
                                     "response": {"text": text, "input_tokens": 30}, "http_status": 200})
            return text, 30

        with (patch("dubias_local._read_dir", return_value=(None, Scorer())),
              patch("dubias_local.generate_challenges", return_value=challenges),
              patch.object(diag, "request", reply)):
            result = diag.run(dict(self.cfg, test="dubias"))
        self.assertEqual(result["verdict"]["kind"], "match")
        self.assertEqual(len(result["trace"]), 3)
        self.assertEqual(result["trace"][0]["request"]["body"]["messages"][0]["content"], "Prompt 0")
        self.assertEqual(result["trace"][0]["evaluation"]["used_numbers"], 300)
        self.assertTrue(result["trace"][0]["evaluation"]["diagnostic"]["accepted"])
        self.assertNotIn(self.cfg["key"], json.dumps(result, ensure_ascii=False))

    def test_dubias_unusable(self):
        with patch.object(diag, "request", return_value=("OK", None)) as call:
            result = diag.run(dict(self.cfg, test="dubias"))
            rows = result["rows"]
            self.assertEqual(call.call_count, 3)
            self.assertIn("0/3", rows[0])
        self.assertEqual(result["verdict"]["kind"], "inconclusive")
        self.assertIn("только 0 из 3", result["verdict"]["reason"])
        self.assertEqual(result["trace"], [])
