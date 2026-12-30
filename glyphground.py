"""Map Gemini grounding segments to non-overlapping browser text runs."""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

MAX_FILE = 1 << 20
ASSETS = Path(__file__).resolve().parent
SOURCE_TYPES = ("web", "retrievedContext", "maps")


def _distinct(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key in JSON")
        result[key] = value
    return result


def _invalid(_):
    raise ValueError("non-finite JSON literal")


def read_candidate(stream, index=0):
    data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError("input exceeds 1 MiB")
    doc = json.loads(
        data.decode("utf-8-sig"), object_pairs_hook=_distinct, parse_constant=_invalid
    )
    if type(index) is not int or index < 0 or not isinstance(doc, dict):
        raise ValueError("expected an object and a nonnegative candidate index")
    if "candidates" in doc:
        rows = doc["candidates"]
        if not isinstance(rows, list) or index >= len(rows):
            raise ValueError("candidate missing from response")
        return rows[index]
    if index:
        raise ValueError("a single candidate requires index 0")
    return doc


def _obj(value):
    return value if isinstance(value, dict) else {}


def _array(parent, key, limit):
    value = parent.get(key, [])
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"expected a list of up to {limit} entries for {key}")
    return value


def _number(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def _label(index, chunk):
    # Retain labels only. Never forward HTML, links or retrieved documents.
    kinds = [key for key in SOURCE_TYPES if key in _obj(chunk)]
    if len(kinds) != 1:
        return None
    kind = kinds[0]
    source = _obj(chunk[kind])
    title = source.get("title")
    if not isinstance(title, str) or not title.strip():
        if not any(
            isinstance(source.get(k), str) and source[k].strip()
            for k in ("uri", "document", "placeId")
        ):
            return None
        title = f"Source {index + 1}"
    title = title.strip()[:160]
    title.encode("utf-8")
    return {"id": index, "kind": kind, "title": title}


def _positions(text, wanted):
    # Only keep requested endpoints. One pass irrespective of overlap depth.
    points = {0: (0, 0)}
    byte = units = 0
    for i, char in enumerate(text, 1):
        byte += len(char.encode("utf-8"))
        units += 1 + (ord(char) > 0xFFFF)
        if byte in wanted:
            points[byte] = (i, units)
    points[byte] = (len(text), units)
    return byte, points


def _runs(size, positions, rows):
    events = defaultdict(list)
    for row in rows:
        a, b = row["bytes"]
        events[a].append((True, row["id"]))
        events[b].append((False, row["id"]))
    active = set()
    prev = 0
    for end in sorted(set(events) | {size}):
        if end > prev:
            p, u = positions[prev]
            q, v = positions[end]
            yield {
                "bytes": [prev, end],
                "points": [p, q],
                "utf16": [u, v],
                "supports": sorted(active),
            }
        for begin, index in events[end]:
            (active.add if begin else active.remove)(index)
        prev = end


def _inspect(row, segment, refs, sources, texts, tables):
    errors = row["issues"]
    if not isinstance(refs, list) or not refs:
        errors.append("no-sources")
    elif any(not _number(i) or i not in sources for i in refs):
        errors.append("broken-source")
        row["missing"] = sorted({i for i in refs if _number(i) and i not in sources})[
            :12
        ]
    else:
        row["sources"] = sorted(set(refs))
    part = segment.get("partIndex", 0)
    if not _number(part) or part not in texts:
        errors.append("no-visible-part")
        return
    row["part"] = part
    start = segment.get("startIndex", 0)
    end = segment.get("endIndex")
    size, positions = tables[part]
    if not (_number(start) and _number(end)):
        errors.append("bad-range")
        return
    row["bytes"] = [start, end]
    if not start < end <= size:
        errors.append("bad-range")
        row["size"] = size
        return
    if start not in positions or end not in positions:
        errors.append("split-utf8")
        return
    p, u = positions[start]
    q, v = positions[end]
    row.update(points=[p, q], utf16=[u, v])
    quote = segment.get("text")
    if not isinstance(quote, str) or not quote:
        errors.append("no-quote")
    elif q - p != len(quote) or texts[part][p:q] != quote:
        errors.append("quote-mismatch")


def audit(candidate):
    """Accept one parsed REST candidate. IDs refer to original array positions."""
    if not isinstance(candidate, dict):
        raise TypeError("candidate must be an object")
    parts = _array(_obj(candidate.get("content")), "parts", 128)
    texts = {}
    for i, part in enumerate(parts):
        if not isinstance(part, dict) or type(part.get("thought", False)) is not bool:
            raise ValueError("invalid content part")
        if part.get("thought", False) or "text" not in part:
            continue
        if not isinstance(part["text"], str):
            raise TypeError("invalid part text")
        if part["text"]:
            texts[i] = part["text"]
    if not texts:
        raise ValueError("expected at least one visible text part")
    meta = candidate.get("groundingMetadata", {})
    if not isinstance(meta, dict):
        raise TypeError("expected a groundingMetadata object")
    chunks = _array(meta, "groundingChunks", 256)
    supports = _array(meta, "groundingSupports", 256)
    sources = {i: item for i, c in enumerate(chunks) if (item := _label(i, c))}
    boundaries = defaultdict(set)
    segments = [_obj(_obj(s).get("segment")) for s in supports]
    for segment in segments:
        part = segment.get("partIndex", 0)
        if _number(part) and part in texts:
            for key in ("startIndex", "endIndex"):
                if _number(segment.get(key)):
                    boundaries[part].add(segment[key])
    tables = {i: _positions(t, boundaries[i]) for i, t in texts.items()}
    rows = []
    accepted = defaultdict(list)
    used = set()
    for i, segment in enumerate(segments):
        row = {"id": i, "sources": [], "issues": []}
        refs = _obj(supports[i]).get("groundingChunkIndices")
        _inspect(row, segment, refs, sources, texts, tables)
        rows.append(row)
        if not row["issues"]:
            accepted[row["part"]].append(row)
            used.update(row["sources"])
        else:
            row["sources"] = []
    result = []
    for i, text in texts.items():
        runs = list(_runs(*tables[i], accepted[i]))
        result.append({"id": i, "text": text, "runs": runs})
    kept = sum(map(len, accepted.values()))
    return {
        "version": 1,
        "parts": result,
        "sources": [sources[i] for i in sorted(used)],
        "supports": rows,
        "kept": kept,
        "issues": [] if rows else ["no-supports"],
        "ok": bool(rows) and kept == len(rows),
    }


def render(report):
    """Build a self-contained reader. All candidate-derived data stays in JSON."""
    page = (ASSETS / "reader.html").read_text(encoding="utf-8")
    for name in ("reader.css", "reader.js"):
        page = page.replace(
            "{{" + name + "}}", (ASSETS / name).read_text(encoding="utf-8")
        )
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    return page.replace("{{report}}", payload)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", help="candidate or response JSON, or - for stdin")
    p.add_argument(
        "--candidate", type=int, default=0, help="array position in candidates"
    )
    p.add_argument("--html", type=Path, help="write an offline report")
    p.add_argument(
        "--check", action="store_true", help="exit 1 for missing or rejected supports"
    )
    args = p.parse_args(argv)
    try:
        if args.path == "-":
            candidate = read_candidate(sys.stdin.buffer, args.candidate)
        else:
            src = Path(args.path)
            with src.open("rb") as stream:
                candidate = read_candidate(stream, args.candidate)
        report = audit(candidate)
        if args.html:
            if args.html.suffix.lower() != ".html":
                raise ValueError("use an .html output path")
            # Avoid clobbering a fixture, the template or an earlier report.
            page = render(report)
            with args.html.open("x", encoding="utf-8", newline="\n") as dest:
                dest.write(page)
        sys.stdout.buffer.write(
            (json.dumps(report, ensure_ascii=False) + "\n").encode("utf-8")
        )
        return int(args.check and not report["ok"])
    except FileExistsError:
        print("glyphground: output exists, choose a fresh .html path", file=sys.stderr)
    except (ValueError, TypeError, OSError, RecursionError) as exc:
        print(f"glyphground: {exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
