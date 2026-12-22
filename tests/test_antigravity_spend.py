import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import antigravity_spend as ag


def varint(value):
    out = bytearray()
    while value > 0x7f:
        out.append((value & 0x7f) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def scalar(number, value):
    return varint(number << 3) + varint(value)


def blob(number, value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return varint((number << 3) | 2) + varint(len(value)) + value


def timestamp(seconds, nanos=0):
    return scalar(1, seconds) + scalar(2, nanos)


def usage(model=1437, provider=24, input_tokens=100, output_tokens=30,
          reasoning=10, response_output=20, cache_read=900, cache_write=5,
          response_id="response-1", message_id="message-1", provider_id="provider-1"):
    return b"".join((
        scalar(1, model), scalar(2, input_tokens), scalar(3, output_tokens),
        scalar(4, cache_write), scalar(5, cache_read), scalar(6, provider),
        blob(7, message_id), scalar(9, reasoning), scalar(10, response_output),
        blob(11, response_id), blob(12, provider_id),
    ))


def metadata(main, created=1700000000, retries=()):
    parts = [blob(1, timestamp(created, 123456789)), blob(9, main)]
    parts.extend(blob(28, blob(2, retry)) for retry in retries)
    return b"".join(parts)


def make_db(path, rows, wal=False):
    con = sqlite3.connect(path)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata BLOB)")
    con.executemany("INSERT INTO steps VALUES (?, ?)", rows)
    con.commit()
    if not wal:
        con.close()
    return con


class AntigravityTests(unittest.TestCase):
    def test_collects_real_model_usage_and_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_db(root / "conversation.db", [(1, metadata(usage()))])
            with patch.object(ag, "ANTIGRAVITY_CONVERSATIONS", root):
                result = ag.collect_antigravity()

        self.assertTrue(result["available"])
        self.assertEqual(len(result["records"]), 1)
        rec = result["records"][0]
        self.assertEqual(rec["model"], "model 1437 · Google Gemini")
        self.assertEqual(rec["tokens"]["input"], 100)
        self.assertEqual(rec["tokens"]["output"], 30)
        self.assertEqual(rec["tokens"]["reasoning"], 10)
        self.assertEqual(rec["tokens"]["cache_read"], 900)
        self.assertEqual(rec["tokens"]["cache_write"], 5)
        self.assertEqual(rec["ts"].isoformat(), "2023-11-14T22:13:20.123456+00:00")

    def test_collects_retry_and_deduplicates_across_databases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = usage()
            retry = usage(input_tokens=80, output_tokens=20, reasoning=5,
                          response_output=15, response_id="response-retry",
                          message_id="message-retry", provider_id="provider-retry")
            row = (1, metadata(main, retries=(retry,)))
            make_db(root / "one.db", [row])
            make_db(root / "two.db", [row])
            with patch.object(ag, "ANTIGRAVITY_CONVERSATIONS", root):
                result = ag.collect_antigravity()

        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(result["conflicts"], 0)
        self.assertEqual(sum(r["tokens"]["input"] for r in result["records"]), 180)

    def test_conflicting_duplicate_is_not_silently_summed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_db(root / "one.db", [(1, metadata(usage(input_tokens=100)))])
            make_db(root / "two.db", [(1, metadata(usage(input_tokens=999)))])
            with patch.object(ag, "ANTIGRAVITY_CONVERSATIONS", root):
                result = ag.collect_antigravity()

        self.assertEqual(len(result["records"]), 1)
        self.assertEqual(result["conflicts"], 1)
        self.assertIn("конфликтующих", result["reason"])

    def test_reads_committed_wal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            con = make_db(root / "live.db", [(1, metadata(usage()))], wal=True)
            try:
                self.assertTrue((root / "live.db-wal").exists())
                with patch.object(ag, "ANTIGRAVITY_CONVERSATIONS", root):
                    result = ag.collect_antigravity()
            finally:
                con.close()

        self.assertTrue(result["available"])
        self.assertEqual(len(result["records"]), 1)

    def test_missing_folder_and_invalid_metadata_are_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(ag, "ANTIGRAVITY_CONVERSATIONS", root / "absent"):
                missing = ag.collect_antigravity()
            make_db(root / "broken.db", [(1, b"not a protobuf")])
            with patch.object(ag, "ANTIGRAVITY_CONVERSATIONS", root):
                broken = ag.collect_antigravity()

        self.assertFalse(missing["available"])
        self.assertEqual(missing["records"], [])
        self.assertTrue(broken["available"])
        self.assertEqual(broken["records"], [])
        self.assertIn("model_usage", broken["reason"])


if __name__ == "__main__":
    unittest.main()
