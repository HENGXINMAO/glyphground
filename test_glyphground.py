import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from glyphground import MAX_FILE, audit, read_candidate, render

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "harbor.json"


def one(text="Hello", **fields):
    seg = {"endIndex": len(text.encode()), "text": text}
    seg.update(fields)
    return {
        "content": {"parts": [{"text": text}]},
        "groundingMetadata": {
            "groundingChunks": [{"web": {"title": "Guide"}}],
            "groundingSupports": [{"segment": seg, "groundingChunkIndices": [0]}],
        },
    }


def sample():
    return read_candidate(io.BytesIO(FIXTURE.read_bytes()))


def issue(candidate):
    return audit(candidate)["supports"][0]["issues"]


class AuditTests(unittest.TestCase):
    def test_harbor(self):
        out = audit(sample())
        self.assertEqual([p["id"] for p in out["parts"]], [0, 2])
        self.assertEqual(out["kept"], 5)
        self.assertFalse(out["ok"])
        self.assertEqual(
            [s["issues"] for s in out["supports"][5:]],
            [["split-utf8"], ["broken-source"], ["quote-mismatch"]],
        )
        self.assertEqual(out["supports"][6]["missing"], [12])
        self.assertEqual(
            [run["supports"] for run in out["parts"][0]["runs"]],
            [[], [0], [0, 1], [1], [], [2], []],
        )

    def test_defaults(self):
        result = audit(one("🛟水"))
        self.assertTrue(result["ok"])
        r = result["supports"][0]
        self.assertEqual(
            (r["bytes"], r["points"], r["utf16"]), ([0, 7], [0, 2], [0, 3])
        )

    def test_repeated_quote_never_rebound(self):
        result = audit(one("aa aa", startIndex=3, endIndex=5))
        self.assertEqual(result["kept"], 0)
        obj = one("aa aa", startIndex=3)
        seg = obj["groundingMetadata"]["groundingSupports"][0]["segment"]
        seg["text"] = "aa"
        self.assertEqual(audit(obj)["parts"][0]["runs"][1]["points"], [3, 5])
        seg.update(startIndex=2, endIndex=4)
        self.assertEqual(issue(obj), ["quote-mismatch"])

    def test_malformed_ranges(self):
        for data in [
            {"endIndex": 0},
            {"endIndex": 6},
            {"endIndex": None},
            {"endIndex": 5.0},
            {"startIndex": True},
            {"startIndex": -1},
            {"startIndex": 4, "endIndex": 3},
        ]:
            self.assertEqual(issue(one(**data)), ["bad-range"])
        self.assertEqual(issue(one("é", startIndex=1)), ["split-utf8"])
        self.assertEqual(issue(one("é", endIndex=1)), ["split-utf8"])
        self.assertEqual(issue(one(partIndex=False)), ["no-visible-part"])

    def test_exact_unicode(self):
        obj = one("e\u0301")
        seg = obj["groundingMetadata"]["groundingSupports"][0]["segment"]
        seg["text"] = "é"
        self.assertEqual(issue(obj), ["quote-mismatch"])
        del seg["text"]
        self.assertEqual(issue(obj), ["no-quote"])

    def test_unusable_sources(self):
        obj = one()
        meta = obj["groundingMetadata"]
        s = meta["groundingSupports"][0]
        for refs in [[0, 99], [False], [-1], [[0]], [None]]:
            s["groundingChunkIndices"] = refs
            self.assertEqual(issue(obj), ["broken-source"])
            self.assertFalse(audit(obj)["sources"])
        s["groundingChunkIndices"] = []
        self.assertEqual(issue(obj), ["no-sources"])
        s["groundingChunkIndices"] = [0, 0]
        self.assertEqual(audit(obj)["supports"][0]["sources"], [0])
        for chunk in [
            {"web": {}},
            {"web": {"uri": "x"}, "maps": {}},
            None,
            {"other": {}},
        ]:
            meta["groundingChunks"] = [chunk]
            self.assertEqual(issue(obj), ["broken-source"])
        meta["groundingChunks"] = [{"maps": {"placeId": "a"}}]
        self.assertEqual(audit(obj)["sources"][0]["title"], "Source 1")

    def test_non_display_parts(self):
        obj = one()
        parts = obj["content"]["parts"]
        parts[:0] = [
            {"thought": True, "text": "omit-this"},
            {"functionCall": {"name": "omit-this"}},
        ]
        self.assertEqual(issue(obj), ["no-visible-part"])
        obj["groundingMetadata"]["groundingSupports"][0]["segment"]["partIndex"] = 2
        result = audit(obj)
        self.assertTrue(result["ok"])
        self.assertEqual(result["parts"][0]["id"], 2)
        self.assertNotIn("omit-this", render(result))

    def test_no_metadata(self):
        result = audit({"content": {"parts": [{"text": "Bare."}]}})
        self.assertFalse(result["ok"])
        self.assertEqual(result["issues"], ["no-supports"])
        self.assertEqual(result["parts"][0]["runs"][0]["supports"], [])

    def test_invalid_candidate(self):
        for obj in [
            {},
            1,
            {"content": {"parts": [{"text": 0}]}},
            {"content": {"parts": [{"text": "a"}] * 129}},
            {"content": {"parts": [{"text": "x", "thought": "false"}]}},
        ]:
            with self.assertRaises((ValueError, TypeError)):
                audit(obj)
        obj = one()
        obj["groundingMetadata"]["groundingSupports"] = [None] * 257
        with self.assertRaises(ValueError):
            audit(obj)

    def test_envelope_and_sizes(self):
        single = one()
        for value in [
            b'{"x":1,"x":2}',
            b"{",
            b"[]",
            b'{"n":NaN}',
            b" " * (MAX_FILE + 1),
            b'{"candidates":[]}',
        ]:
            with self.assertRaises(ValueError):
                read_candidate(io.BytesIO(value))
        envelope = json.dumps({"candidates": [{}, single]}).encode()
        self.assertEqual(read_candidate(io.BytesIO(envelope), 1), single)
        self.assertEqual(
            read_candidate(io.BytesIO(json.dumps(single).encode())), single
        )
        for index in [-1, 2]:
            with self.assertRaises(ValueError):
                read_candidate(io.BytesIO(envelope), index)

    def test_report_escaping(self):
        obj = one("</script><img src=x> 🐋")
        meta = obj["groundingMetadata"]
        meta["groundingChunks"][0]["web"]["uri"] = "omit-this"
        meta["searchEntryPoint"] = {"renderedContent": "omit-this"}
        html = render(audit(obj))
        self.assertNotIn("<img src=x>", html)
        self.assertNotIn("omit-this", html)
        self.assertNotIn("{{report}}", html)
        self.assertIn(r"\u003c/script>", html)

    def test_independent_unicode_partition(self):
        # Brute-force ownership at each code point. Check both encoded slices
        # independently of the production endpoint conversion.
        rng = random.Random(2917)
        for _ in range(1500):
            text = "".join(
                rng.choice("89a 中é🧑🦊🥕\u200d\u0301\r\n")
                for _ in range(rng.randint(1, 35))
            )
            obj = one(text)
            refs = []
            expected = [[] for _ in text]
            for i in range(rng.randint(1, 12)):
                a, b = sorted(rng.sample(range(len(text) + 1), 2))
                for pos in range(a, b):
                    expected[pos].append(i)
                seg = {
                    "startIndex": len(text[:a].encode()),
                    "endIndex": len(text[:b].encode()),
                    "text": text[a:b],
                }
                refs.append({"segment": seg, "groundingChunkIndices": [0]})
            obj["groundingMetadata"]["groundingSupports"] = refs
            result = audit(obj)
            self.assertTrue(result["ok"])
            actual = []
            start = 0
            for run in result["parts"][0]["runs"]:
                a, b = run["points"]
                self.assertEqual(start, a)
                self.assertGreater(b, a)
                start = b
                i, j = run["bytes"]
                u, v = run["utf16"]
                self.assertEqual(text[a:b], text.encode()[i:j].decode())
                self.assertEqual(
                    text[a:b],
                    text.encode("utf-16-le")[u * 2 : v * 2].decode("utf-16-le"),
                )
                actual.extend([run["supports"]] * (b - a))
            self.assertEqual(actual, expected)

    def test_cli(self):
        def invoke(*extra, raw=b""):
            return subprocess.run(
                [sys.executable, "-B", str(ROOT / "glyphground.py"), *extra],
                input=raw,
                capture_output=True,
                check=False,
            )

        self.assertEqual(
            invoke("-", "--check", raw=json.dumps(one()).encode()).returncode, 0
        )
        self.assertEqual(invoke("-", "--check", raw=b"{}").returncode, 2)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "map.html"
            cli = invoke(str(FIXTURE), "--html", str(dest), "--check")
            self.assertEqual(cli.returncode, 1)
            self.assertEqual(json.loads(cli.stdout), audit(sample()))
            self.assertEqual(dest.read_text(encoding="utf-8"), render(audit(sample())))
            self.assertEqual(invoke(str(FIXTURE), "--html", str(dest)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
