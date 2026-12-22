import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import antigravity_spend
import spend


class PriceTests(unittest.TestCase):
    def test_prices_read_from_cache(self):
        raw = {"openai": {"models": {"gpt-x": {"cost": {"input": 3.0, "output": 15.0,
                                                      "cache_read": 0.3, "cache_write": 3.75}}}}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "results").mkdir()
            (root / "catalog_cache").mkdir()
            (root / "catalog_cache" / "models_dev.json").write_text(json.dumps(raw), encoding="utf-8")
            prices = spend._prices(root / "results")
        self.assertIn("gpt-x", prices)
        self.assertEqual(prices["gpt-x"]["input"], 3.0)
        self.assertEqual(prices["gpt-x"]["output"], 15.0)

    def test_cost_uses_cache_prices(self):
        prices = {"gpt-x": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75}}
        tokens = {"input": 1_000_000, "output": 1_000_000, "cache_read": 1_000_000, "cache_write": 0}
        self.assertAlmostEqual(spend._cost(prices, "gpt-x", tokens), 3.0 + 15.0 + 0.3, places=4)

    def test_cache_write_falls_back_to_input(self):
        prices = {"m": {"input": 2.0, "output": 4.0, "cache_read": None, "cache_write": None}}
        cost = spend._cost(prices, "m", {"input": 1_000_000, "output": 0, "cache_read": 0, "cache_write": 1_000_000})
        self.assertAlmostEqual(cost, 4.0, places=4)

    def test_cost_none_when_model_has_no_price(self):
        self.assertIsNone(spend._cost({}, "unknown-model", {"input": 100}))

    def test_cheapest_provider_wins(self):
        raw = {
            "a": {"models": {"m": {"cost": {"input": 3.0, "output": 15.0, "cache_read": 0.3}}}},
            "b": {"models": {"m": {"cost": {"input": 1.0, "output": 5.0, "cache_read": 0.1}}}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "results").mkdir()
            (root / "catalog_cache").mkdir()
            (root / "catalog_cache" / "models_dev.json").write_text(json.dumps(raw), encoding="utf-8")
            prices = spend._prices(root / "results")
        self.assertEqual(prices["m"]["input"], 1.0)
        self.assertEqual(prices["m"]["cache_read"], 0.1)

    def test_complete_price_beats_cheaper_incomplete(self):
        """Вариант без цены кэша не должен выигрывать: cache-read дорого стоит."""
        raw = {
            "cheap_no_cache": {"models": {"m": {"cost": {"input": 1.0, "output": 5.0}}}},
            "full": {"models": {"m": {"cost": {"input": 2.0, "output": 10.0, "cache_read": 0.2}}}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "results").mkdir()
            (root / "catalog_cache").mkdir()
            (root / "catalog_cache" / "models_dev.json").write_text(json.dumps(raw), encoding="utf-8")
            prices = spend._prices(root / "results")
        self.assertEqual(prices["m"]["input"], 2.0)
        self.assertEqual(prices["m"]["cache_read"], 0.2)

    def test_zero_price_offers_are_ignored(self):
        """token-планы с нулевой ценой не должны обнулять оценку."""
        raw = {
            "plan": {"models": {"m": {"cost": {"input": 0, "output": 0, "cache_read": 0}}}},
            "paid": {"models": {"m": {"cost": {"input": 2.0, "output": 10.0, "cache_read": 0.2}}}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "results").mkdir()
            (root / "catalog_cache").mkdir()
            (root / "catalog_cache" / "models_dev.json").write_text(json.dumps(raw), encoding="utf-8")
            prices = spend._prices(root / "results")
        self.assertEqual(prices["m"]["input"], 2.0)


class OpencodeTests(unittest.TestCase):
    def make_db(self, path, rows):
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, "
                    "seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)")
        con.executemany("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)", rows)
        con.commit()
        con.close()

    def test_collects_tokens_and_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            payload = json.dumps({"model": {"id": "gpt-x", "providerID": "acme"},
                                  "tokens": {"input": 100, "output": 50, "reasoning": 10,
                                             "cache": {"read": 900, "write": 20}}, "cost": 0})
            self.make_db(db, [("m1", "s1", "assistant", 1, 1700000000000, 1700000000000, payload)])
            prices = {"gpt-x": {"input": 1.0, "output": 2.0, "cache_read": 0.1, "cache_write": 1.25}}
            with patch.object(spend, "OPENCODE_DB", db):
                result = spend.collect_opencode(prices)
        self.assertTrue(result["available"])
        self.assertEqual(len(result["records"]), 1)
        rec = result["records"][0]
        self.assertEqual(rec["model"], "gpt-x")
        self.assertEqual(rec["provider"], "acme")
        self.assertEqual(rec["tokens"]["input"], 100)
        self.assertEqual(rec["tokens"]["cache_read"], 900)
        self.assertAlmostEqual(rec["cost"], 100 / 1e6 + 100 / 1e6 + 900 / 1e6 * 0.1 + 20 / 1e6 * 1.25, places=6)

    def test_missing_db_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.db"
            with patch.object(spend, "OPENCODE_DB", missing):
                result = spend.collect_opencode({})
        self.assertFalse(result["available"])
        self.assertTrue(result["reason"])
        self.assertEqual(result["records"], [])

    def test_malformed_message_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "opencode.db"
            good = json.dumps({"model": "m", "tokens": {"input": 1, "output": 2}})
            self.make_db(db, [
                ("m1", "s1", "assistant", 1, 1700000000000, 1700000000000, good),
                ("m2", "s1", "assistant", 2, 1700000000000, 1700000000000, "{not json"),
                ("m3", "s1", "assistant", 3, 1700000000000, 1700000000000, json.dumps({"model": "m"})),
            ])
            with patch.object(spend, "OPENCODE_DB", db):
                result = spend.collect_opencode({})
        self.assertEqual(len(result["records"]), 1)


class CodexTests(unittest.TestCase):
    def test_collects_token_usage_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp) / "sessions"
            sessions.mkdir()
            rec = json.dumps({"timestamp": "2026-12-15T10:00:00Z", "type": "token_usage_record",
                              "payload": {"model": "gpt-6", "usage": {
                                  "input_tokens": 1000, "cached_input_tokens": 800,
                                  "output_tokens": 50, "reasoning_output_tokens": 5}}})
            (sessions / "rollout.jsonl").write_text(rec + "\n", encoding="utf-8")
            with patch.object(spend, "CODEX_SESSIONS", sessions):
                result = spend.collect_codex()
        self.assertTrue(result["available"])
        self.assertEqual(len(result["records"]), 1)
        rec = result["records"][0]
        self.assertEqual(rec["model"], "gpt-6")
        self.assertEqual(rec["tokens"]["input"], 1000)
        self.assertEqual(rec["tokens"]["cache_read"], 800)
        self.assertIsNone(rec["cost"])

    def test_missing_folder_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(spend, "CODEX_SESSIONS", Path(tmp) / "absent"):
                result = spend.collect_codex()
        self.assertFalse(result["available"])
        self.assertEqual(result["records"], [])


class BenchTests(unittest.TestCase):
    def test_reads_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp)
            payload = {"label": "kimi", "provider": "openai", "base_url": "https://x/v1",
                       "date": "2026-11-23 22:36",
                       "tokens": {"requests": 187, "in": 105415, "out": 316005, "errors": 0}}
            (results / "run.json").write_text(json.dumps(payload), encoding="utf-8")
            result = spend.collect_bench(results)
        self.assertTrue(result["available"])
        self.assertEqual(len(result["runs"]), 1)
        self.assertEqual(result["runs"][0]["requests"], 187)
        self.assertEqual(result["runs"][0]["input"], 105415)

    def test_runs_without_tokens_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp)
            (results / "a.json").write_text(json.dumps({"label": "x"}), encoding="utf-8")
            result = spend.collect_bench(results)
        self.assertEqual(result["runs"], [])


class ReportTests(unittest.TestCase):
    def test_report_shape_and_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = root / "results"
            results.mkdir()
            (results / "r.json").write_text(json.dumps({
                "label": "m", "base_url": "https://x/v1", "date": "2026-11-01",
                "tokens": {"requests": 10, "in": 100, "out": 50, "errors": 1}}), encoding="utf-8")
            (root / "catalog_cache").mkdir()
            (root / "catalog_cache" / "models_dev.json").write_text(json.dumps(
                {"p": {"models": {"gpt-x": {"cost": {"input": 1.0, "output": 2.0}}}}}), encoding="utf-8")

            with patch.object(spend, "OPENCODE_DB", root / "absent.db"), \
                 patch.object(spend, "CODEX_SESSIONS", root / "absent"), \
                 patch.object(antigravity_spend, "ANTIGRAVITY_CONVERSATIONS", root / "no-antigravity"):
                report = spend.report(results)

        for key in ("totals", "sources", "opencode", "codex", "antigravity", "bench"):
            self.assertIn(key, report)
        self.assertEqual(report["totals"]["bench"]["requests"], 10)
        self.assertEqual(report["totals"]["bench"]["input"], 100)
        self.assertEqual(report["totals"]["bench"]["errors"], 1)
        self.assertFalse(report["sources"]["opencode"]["available"])
        self.assertFalse(report["sources"]["codex"]["available"])
        self.assertFalse(report["sources"]["antigravity"]["available"])
        self.assertTrue(report["sources"]["bench"]["available"])

    def test_sums_match_across_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = root / "results"
            results.mkdir()
            db = root / "opencode.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, "
                        "seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)")
            rows = []
            for i, (model, provider, ts) in enumerate([
                    ("gpt-x", "acme", 1700000000000), ("gpt-x", "acme", 1700100000000),
                    ("other", "beta", 1700200000000)]):
                payload = json.dumps({"model": {"id": model, "providerID": provider},
                                      "tokens": {"input": 1000, "output": 100, "reasoning": 10,
                                                 "cache": {"read": 5000, "write": 100}}})
                rows.append((f"m{i}", "s1", "assistant", i, ts, ts, payload))
            con.executemany("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)", rows)
            con.commit()
            con.close()
            (root / "catalog_cache").mkdir()
            (root / "catalog_cache" / "models_dev.json").write_text(json.dumps(
                {"p": {"models": {"gpt-x": {"cost": {"input": 1.0, "output": 2.0,
                                                     "cache_read": 0.1, "cache_write": 1.0}},
                                  "other": {"cost": {"input": 0.5, "output": 1.0}}}}}), encoding="utf-8")

            with patch.object(spend, "OPENCODE_DB", db), \
                 patch.object(spend, "CODEX_SESSIONS", root / "absent"), \
                 patch.object(antigravity_spend, "ANTIGRAVITY_CONVERSATIONS", root / "no-antigravity"):
                report = spend.report(results)

        oc = report["totals"]["opencode"]
        by_provider = sum(v["cost"] for v in report["opencode"]["by_provider"].values())
        by_model = sum(v["cost"] for v in report["opencode"]["by_model"].values())
        self.assertAlmostEqual(by_provider, oc["cost"], places=4)
        self.assertAlmostEqual(by_model, oc["cost"], places=4)
        self.assertEqual(oc["requests"], 3)
        self.assertEqual(oc["input"], 3000)
        self.assertEqual(oc["cache_read"], 15000)
        self.assertEqual(report["opencode"]["by_model"]["gpt-x"]["requests"], 2)
        self.assertEqual(report["opencode"]["by_provider"]["acme"]["requests"], 2)
        self.assertEqual(len(report["opencode"]["by_month"]), 1)


if __name__ == "__main__":
    unittest.main()
