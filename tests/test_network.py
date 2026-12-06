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

    def test_proxy_bypass_list_is_respected(self):
        proxies = {"https": "127.0.0.1:10809", "no": "localhost, ::1"}
        with patch.object(bench.urllib.request, "getproxies", return_value=proxies):
            self.assertEqual(bench.proxy_for("https://api.example.com/v1"), "127.0.0.1:10809")
            self.assertIsNone(bench.proxy_for("https://localhost:8787/v1"))
            self.assertIsNone(bench.proxy_for("https://[::1]:8787/v1"))

    def test_client_retries_directly_when_proxy_breaks_tls(self):
        # ровно случай из жизни: системный прокси рвёт TLS, напрямую сервис отвечает
        calls = []

        def fake_send(self, method, url, headers, data, direct=False):
            calls.append(direct)
            if direct:
                return {"data": [{"id": "demo-model"}]}
            raise urllib.error.URLError(ssl.SSLError("EOF occurred in violation of protocol"))

        with patch.object(bench, "proxy_for", return_value="127.0.0.1:10809"), patch.object(bench.Client, "_send", fake_send):
            cl = bench.Client("openai", "https://api.example.com/v1", "sk-test", None, retries=0)
            self.assertEqual(cl.models(), ["demo-model"])
        self.assertEqual(calls, [False, True])
        self.assertTrue(cl.direct)
        self.assertEqual(cl.proxy_note, "127.0.0.1:10809")

    def test_direct_retry_builds_fresh_request(self):
        # ProxyHandler переписывает req.host на адрес прокси, поэтому повторная попытка
        # обязана создавать новый Request — иначе «прямой» запрос снова уйдёт в прокси
        class Resp:
            def __init__(self, payload):
                self.payload = payload

            def read(self):
                return self.payload

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class FakeOpener:
            def __init__(self, host_seen):
                self.host_seen = host_seen

            def open(self, req, timeout=None):
                self.host_seen.append(req.host)
                return Resp(b'{"data": [{"id": "demo-model"}]}')

        host_seen = []

        def poisoned_urlopen(req, timeout=None):
            # так ведёт себя urllib с системным прокси: адрес хоста подменяется адресом прокси
            req.host = "127.0.0.1:10809"
            raise urllib.error.URLError(ssl.SSLError("EOF occurred in violation of protocol"))

        with patch.object(bench, "proxy_for", return_value="127.0.0.1:10809"), \
                patch.object(bench.urllib.request, "urlopen", poisoned_urlopen), \
                patch.object(bench.urllib.request, "build_opener", lambda *a: FakeOpener(host_seen)):
            cl = bench.Client("openai", "https://api.example.com/v1", "sk-test", None, retries=0)
            self.assertEqual(cl.models(), ["demo-model"])
        self.assertEqual(host_seen, ["api.example.com"])

    def test_net_error_names_both_paths_when_direct_also_fails(self):
        def fake_send(self, method, url, headers, data, direct=False):
            raise urllib.error.URLError(ssl.SSLError("EOF occurred in violation of protocol"))

        with patch.object(bench, "proxy_for", return_value="127.0.0.1:10809"), patch.object(bench.Client, "_send", fake_send):
            cl = bench.Client("openai", "https://api.example.com/v1", "sk-test", None, retries=0)
            with self.assertRaises(bench.NetError) as ctx:
                cl.models()
        self.assertIn("и через прокси 127.0.0.1:10809", str(ctx.exception.body))

    def test_detect_skips_host_precheck_when_proxy_configured(self):
        seen = []

        def fake_models(self):
            seen.append(self.base)
            return ["demo-model"]

        with patch.object(bench, "proxy_for", return_value="127.0.0.1:10809"), \
                patch.object(bench, "reachability", side_effect=AssertionError("проверка хоста не должна мешать при прокси")), \
                patch.object(bench.Client, "models", fake_models):
            cfg, _ = bench.detect("https://api.example.com/v1", "sk-test", None, timeout=3)
        self.assertIsNotNone(cfg)
        self.assertEqual(seen, ["https://api.example.com/v1"])


if __name__ == "__main__":
    unittest.main()
