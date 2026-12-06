import socket
import ssl
import unittest
import urllib.error
from unittest.mock import patch

import bench


class NetworkDiagnosticsTests(unittest.TestCase):
    def test_dns_failure_is_named(self):
        err = urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        text = bench.explain(bench.NetError(bench.net_reason(err, "https://nope.invalid/v1"), "https://nope.invalid/v1"))
        self.assertIn("DNS", text)
        self.assertIn("nope.invalid", text)
        self.assertNotIn("Сервер недоступен", text)

    def test_tls_failure_is_named(self):
        err = ssl.SSLCertVerificationError("certificate verify failed: self signed certificate")
        text = bench.net_reason(err, "https://selfsigned.local/v1")
        self.assertIn("сертификат", text)
        self.assertIn("selfsigned.local", text)

    def test_timeout_mentions_timeout(self):
        text = bench.net_reason(urllib.error.URLError(socket.timeout("timed out")), "https://slow.example/v1")
        self.assertIn("таймаут", text)

    def test_refused_connection(self):
        text = bench.net_reason(ConnectionRefusedError(10061, "refused"), "http://127.0.0.1:9/v1")
        self.assertIn("отклонил соединение", text)

    def test_cli_error_text_survives(self):
        msg = bench.explain(bench.ApiError(0, "claude CLI не найден: npm i -g @anthropic-ai/claude-code"))
        self.assertIn("claude CLI не найден", msg)

    def test_reachability_reports_closed_port(self):
        # порт 9 на loopback закрыт в любой нормальной системе
        self.assertIsNotNone(bench.reachability("http://127.0.0.1:9/v1", timeout=3))

    def test_detect_stops_on_dead_host_with_single_cause(self):
        with patch.object(bench, "reachability", return_value="127.0.0.1 отклонил соединение: порт закрыт"):
            cfg, tries = bench.detect("http://127.0.0.1:9/v1", "sk-test", None, timeout=3)
        self.assertIsNone(cfg)
        self.assertEqual(len(tries), 1)
        self.assertIn("не удалось соединиться", tries[0]["error"])

    def test_detect_keeps_trying_after_one_stall(self):
        # первый вариант падает по сети, второй «отвечает» — перебор не должен обрываться как раньше
        calls = {"n": 0}

        def fake_models(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise bench.NetError("хост сбросил соединение", self.base)
            return ["demo-model"]

        with patch.object(bench, "reachability", return_value=None), patch.object(bench.Client, "models", fake_models):
            cfg, tries = bench.detect("https://flaky.example", "sk-test", None, timeout=3)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["provider"], "openai")
        self.assertIn("сбросил соединение", tries[0]["error"])

    def test_scheme_is_added_when_missing(self):
        seen = []

        def fake_models(self):
            seen.append(self.base)
            return ["demo-model"]

        with patch.object(bench, "reachability", return_value=None), patch.object(bench.Client, "models", fake_models):
            cfg, _ = bench.detect("api.example.com/v1", "sk-test", None, timeout=3)
        self.assertEqual(cfg["base_url"], "https://api.example.com/v1")
        self.assertTrue(all(b.startswith("https://") for b in seen))


if __name__ == "__main__":
    unittest.main()
