# Glyphground

Inspect where Gemini citations land in an agent's answer. A Python checker turns a saved response into browser-ready text runs and a self-contained HTML reader. It works offline with no SDK, keys, server or build step.

The ferry in the example leaves at **07:10**. One support backs its time and another backs its departure pier. Select the time twice to inspect both. The answer also contains **06:30** twice. Only the second occurrence carries a citation.

![Offline reader highlighting an overlapping time and comparing byte offsets with JavaScript slices](preview.png)

## Try it

Use Python 3.10 or newer. Only the standard library is required.

```sh
git clone https://github.com/HENGXINMAO/glyphground.git
cd glyphground
python -m unittest discover -v
python glyphground.py harbor.json --html map.html
```

Open the generated **map.html** in a browser. Choose a source to find its supported ranges. Select **S05** and compare the three coordinates for the same sentence in part 2.

| In part 2 | Start | Exclusive end |
| --- | ---: | ---: |
| UTF-8 bytes | 99 | 133 |
| Unicode code points | 83 | 117 |
| JavaScript UTF-16 units | 84 | 118 |

Select **Rejected**. The [synthetic fixture](harbor.json) deliberately has five usable supports and three problems. S06 splits a multi-byte character, S07 references a missing chunk, and S08 quotes different text. The report keeps the answer intact and omits all three from highlighting.

## Use it in a pipeline

```sh
python glyphground.py harbor.json --check
python glyphground.py response.json --candidate 0 --html review.html
```

Pass a Gemini REST `GenerateContentResponse` or one candidate in camelCase JSON. Use `-` to read stdin. The optional candidate number is a zero-based array position. The CLI writes the audit JSON to stdout. The optional HTML path must be a new file ending in `.html`.

| Exit | Meaning |
| --- | --- |
| 0 | Report generated. With `--check`, at least one support exists and all passed |
| 1 | `--check` found absent or rejected supports. The report remains available. Expected for the demo |
| 2 | Invalid input, CLI arguments or file error |

Use the module directly with parsed REST data.

```python
import json
from pathlib import Path
from glyphground import audit

response = json.loads(Path("harbor.json").read_text(encoding="utf-8"))
report = audit(response["candidates"][0])
for support in report["supports"]:
    if support["issues"]:
        print(support["id"], support["issues"])
```

### Render the JSON

Every visible part includes its original index, unmodified text and ordered, disjoint runs. Each run references all accepted supports active there. An empty array means plain text. This function returns a DOM fragment for one part without searching for quotes or modifying the offsets.

```js
function renderPart(part) {
  const fragment = document.createDocumentFragment()
  for (const run of part.runs) {
    const text = part.text.slice(...run.utf16)
    if (!run.supports.length) {
      fragment.append(text)
      continue
    }
    const mark = document.createElement("mark")
    mark.textContent = text
    mark.dataset.supports = run.supports.join(",")
    fragment.append(mark)
  }
  return fragment
}
```

Support IDs index `report.supports`. Each accepted support's `sources` contains original chunk IDs. Match those against `report.sources[].id` since unused chunks are omitted. IDs are zero-based in JSON. The reader displays support 0 as S01 and source 0 as 1.

## What passes

* [Gemini's segment contract](https://ai.google.dev/api/generate-content) uses byte offsets within the original part. Glyphground uses UTF-8 and half-open intervals. Omitted `partIndex` and `startIndex` default to zero. Thought and non-text parts retain their positions and stay out of the reader.
* Both ends must be character boundaries and the byte slice must equal the supplied nonempty `segment.text` exactly. Missing quotes are rejected even when the indices look plausible. The checker never searches elsewhere for a replacement.
* Every referenced chunk must exist and have a recognizable `web`, `retrievedContext` or `maps` source with a title or identifier. If one reference fails, the entire support is excluded. Repeated references within one support count once.
* A single pass over each part maps requested endpoints to code points and UTF-16 units. A sweep over accepted range boundaries tracks overlapping supports. The tests compare this partition against per-character ownership on 1,500 seeded Unicode examples.

## Limits and privacy

Use completed responses. Streaming assembly, Markdown transformations, grapheme clusters and factual verification are outside the checker. Run it before normalizing whitespace or editing text. Limits are 1 MiB per CLI input, 128 parts, 256 chunks and 256 supports. Use trusted, sanitized fixtures. Reports contain visible answers and linked source titles. Source URL fields, raw retrieved documents and search entry HTML are omitted. No URLs are resolved.

The project addresses reported [short-quote overmatching](https://github.com/CherryHQ/cherry-studio/issues/8880), [index mismatches](https://discuss.ai.google.dev/t/gemini-2-5-grounding-segments-indices-incorrect-with-google-search/75884) and [missing grounding chunks](https://discuss.ai.google.dev/t/gemini-2-5-flash-lite-hallucinates-grounding-chunks/107050).

[MIT license](LICENSE)
