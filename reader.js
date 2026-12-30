"use strict";
const $ = (id) => document.getElementById(id);
const data = JSON.parse($("report").textContent);
const partFor = new Map(data.parts.map((p) => [p.id, p]));
const rows = data.supports;
const el = (type, text, cls) => {
  const node = document.createElement(type);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const why = {
  "no-sources": "No source indices were provided.",
  "broken-source":
    "At least one source is missing or has an unsupported shape.",
  "no-visible-part":
    "The target part is absent, hidden or contains no visible text.",
  "bad-range": "The byte range is missing, empty, inverted or out of bounds.",
  "split-utf8": "A boundary falls inside a UTF-8 character.",
  "no-quote": "No segment text was provided for comparison.",
  "quote-mismatch": "The supplied quote differs from the exact byte slice.",
  "no-supports": "No grounding supports found in this candidate.",
};
const tag = (n) => "S" + String(n + 1).padStart(2, "0");
const accepted = (row) => row.issues.length === 0;
const quote = (row) =>
  row.utf16 ? partFor.get(row.part).text.slice(...row.utf16) : "";
const excerpt = (s, limit) => {
  const chars = Array.from(s.slice(0, limit * 2 + 2));
  return chars.slice(0, limit).join("") + (chars.length > limit ? "…" : "");
};
const labels = new Map(data.sources.map((s) => [s.id, s.title]));
const bits = [];
let mode = "all",
  active = null;
function paintText() {
  for (const p of data.parts) {
    const area = el("div", undefined, "paragraph");
    area.append(el("div", "Part " + p.id, "eyebrow"));
    const body = el("div", undefined, "text");
    body.dir = "auto";
    for (const run of p.runs) {
      const text = p.text.slice(...run.utf16);
      if (!run.supports.length) {
        body.append(document.createTextNode(text));
        continue;
      }
      const mark = el(
        "button",
        text,
        "mark" + (run.supports.length > 1 ? " overlap" : ""),
      );
      mark.title = "Inspect " + run.supports.map(tag).join(" · ");
      mark.onclick = () => {
        const ids = run.supports;
        const next = ids[(ids.indexOf(active) + 1) % ids.length];
        if (!matches(rows[next])) reset();
        show(next, true);
      };
      bits.push([mark, run.supports]);
      body.append(mark);
    }
    area.append(body);
    $("answer").append(area);
  }
  $("tip").hidden = !bits.length;
}
function inspect(r) {
  $("issues").replaceChildren();
  $("coords").replaceChildren();
  $("compare").replaceChildren();
  $("sources").replaceChildren();
  $("name").textContent = r ? tag(r.id) + " · Position" : "Position";
  $("part").textContent = r?.part !== undefined ? "Part " + r.part : "";
  if (!r) {
    $("issues").append(
      el(
        "p",
        data.issues.length
          ? why[data.issues[0]]
          : "No supports match these filters.",
      ),
    );
    return;
  }
  for (const code of r.issues) $("issues").append(el("p", why[code], "issue"));
  if (r.missing?.length)
    $("issues").append(
      el(
        "p",
        "Unresolved chunk indices (up to 12) · " + r.missing.join(", "),
        "issue",
      ),
    );
  if (r.size !== undefined)
    $("issues").append(el("p", "Part length · " + r.size + " bytes", "issue"));
  for (const [key, title] of [
    ["bytes", "UTF-8 bytes"],
    ["points", "Code points"],
    ["utf16", "UTF-16 units"],
  ]) {
    const cell = el("div");
    cell.append(
      el("small", title),
      el("b", r[key] ? "[" + r[key].join(", ") + ")" : "—"),
    );
    $("coords").append(cell);
  }
  if (r.utf16) {
    const text = partFor.get(r.part).text;
    const naive = text.slice(...r.bytes);
    const correct = quote(r);
    for (const [label, value] of [
      ["Byte indices in JS", naive],
      ["Mapped JS slice", correct],
    ]) {
      const line = el("div");
      const sample = el(
        "code",
        value.length ? JSON.stringify(excerpt(value, 160)) : "(empty)",
      );
      line.append(el("small", label), sample);
      $("compare").append(line);
    }
    $("compare").className = naive === correct ? "same" : "different";
  }
  if (accepted(r))
    for (const id of r.sources) {
      const button = el("button", "↳ " + labels.get(id));
      button.title = "Show kept supports from source " + (id + 1);
      button.onclick = () => {
        mode = "kept";
        $("source").value = String(id);
        show(r.id, true);
      };
      $("sources").append(button);
    }
}
function matches(r) {
  const id = $("source").value;
  return (
    (mode === "all" || (mode === "kept") === accepted(r)) &&
    (id === "" || (accepted(r) && r.sources.includes(Number(id))))
  );
}
function reset() {
  mode = "all";
  $("source").value = "";
}
const cards = rows.map((r) => {
  const b = el("button", undefined, "row");
  const line = el("div");
  line.append(
    el("b", tag(r.id)),
    el("span", accepted(r) ? "Kept" : "Rejected", accepted(r) ? "good" : "bad"),
  );
  const title = accepted(r) ? excerpt(quote(r), 64) : r.issues.join(" · ");
  const meta = [r.part === undefined ? "Unresolved part" : "Part " + r.part];
  if (r.bytes) meta.push("bytes " + r.bytes.join("–"));
  if (accepted(r))
    meta.push(
      r.sources.length === 1 ? "1 source" : r.sources.length + " sources",
    );
  b.append(line, el("div", title, "title"), el("small", meta.join("  ·  ")));
  b.onclick = () => show(r.id, false);
  $("rows").append(b);
  return b;
});
const empty = el("p", "No matching supports.");
$("rows").append(empty);
function show(request, scroll) {
  const found = rows.filter(matches);
  active = found.find((r) => r.id === request)?.id ?? found[0]?.id ?? null;
  for (const b of $("filters").children)
    b.setAttribute("aria-pressed", b.dataset.filter === mode);
  $("clear").hidden = mode === "all" && $("source").value === "";
  empty.hidden = found.length > 0;
  rows.forEach((r, i) => {
    cards[i].hidden = !matches(r);
    cards[i].setAttribute("aria-pressed", i === active);
  });
  for (const [b, ids] of bits) {
    b.setAttribute("aria-pressed", ids.includes(active));
    b.classList.toggle("muted", !ids.some((id) => matches(rows[id])));
  }
  inspect(rows[active]);
  $("locate").disabled = active === null || !accepted(rows[active]);
  $("position").disabled = active === null;
  if (scroll && active !== null) {
    const panel = $("rows"),
      card = cards[active];
    panel.scrollTop =
      card.offsetTop - panel.clientHeight / 2 + card.clientHeight / 2;
  }
}
$("locate").onclick = () => {
  const target = bits.find(([, ids]) => ids.includes(active))?.[0];
  if (target) {
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "center" });
  }
};
$("position").onclick = () =>
  $("inspection").scrollIntoView({ block: "center" });
$("source").append(new Option("All linked sources", ""));
for (const src of data.sources)
  $("source").append(
    new Option(src.id + 1 + " · " + src.title, String(src.id)),
  );
$("source").onchange = () => {
  if ($("source").value !== "") mode = "kept";
  show(active, true);
};
for (const b of $("filters").children)
  b.onclick = () => {
    mode = b.dataset.filter;
    if (mode !== "kept") $("source").value = "";
    show(active, true);
  };
$("clear").onclick = () => {
  reset();
  show(active, true);
};
$("download").onclick = () => {
  const link = el("a");
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  link.href = url;
  link.download = "glyphground.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
};
$("stats").append(
  el("span", data.kept + " kept", "good"),
  el("span", rows.length - data.kept + " rejected", "bad"),
  el("span", data.sources.length + " linked sources"),
);
paintText();
show(null, false);
