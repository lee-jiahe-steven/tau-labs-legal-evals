#!/usr/bin/env python3
"""tau labs — static site generator.

Reads site/data/<slug>.json (schema per HANDOFF.md) and renders:
  site/<slug>.html   one AA-Harvey-styled page per dataset
  site/index.html    landing page

Design rules:
  - Numbers come verbatim from JSON (which came verbatim from the paper). Never computed here.
  - Data is INLINED into each page (no fetch) so pages work under file://.
  - Shared styling via styles.css (<link>, fine under file://).
  - Task-type-aware: metric tabs + chart + exact table are driven by each result_table's columns.
  - Cost/Task, Output Tokens, Time/Task, Turns, Score-vs-Release, Example Tasks = placeholders.
"""
import json, os, html, glob, re

HERE = os.path.dirname(os.path.abspath(__file__))
DATADIR = os.path.join(HERE, "data")

PALETTE = ["var(--clay)", "var(--violet)", "var(--ggreen)", "var(--blue)",
           "var(--pink)", "var(--orange)", "var(--lime)", "var(--black)"]

REPO_CHIP = {
    "official":   ('chip ok', 'Repo: official ✓'),
    "unofficial": ('chip', 'Repo: unofficial ≈'),
    "none":       ('chip', 'Repo: none ⚠'),
}

def esc(s): return html.escape(str(s), quote=True)

def to_num(v):
    """Coerce a cell to float, or None. Handles '11.7', '48.3%', '1,234', 'N/A', '-', ''."""
    if isinstance(v, (int, float)):
        return float(v)
    if v is None:
        return None
    s = str(v).strip().replace("%", "").replace(",", "").replace("−", "-")
    if s in ("", "N/A", "n/a", "NA", "-", "—", "–", "?", "*"):
        return None
    # strip trailing footnote markers / daggers
    s = s.rstrip("*†‡§ ").strip()
    try:
        return float(s)
    except ValueError:
        return None

_NUM_RE = re.compile(r"-?(?:\d+\.?\d*|\.\d+)")

def first_num(v):
    """First numeric token in a cell — handles 'A / B' pairs, '85.5 ± 0.3', '48.3%'. For charting only."""
    n = to_num(v)
    if n is not None:
        return n
    if v is None:
        return None
    m = _NUM_RE.search(str(v).replace(",", ""))
    return float(m.group()) if m else None

# numeric columns that describe the model, not its performance
DESCRIPTOR_NAMES = {
    "type", "params", "param", "#params", "parameters", "length", "ctx", "context",
    "context length", "seqlen", "seq", "size", "year", "dim", "dims", "dimension",
    "dimensions", "modality", "backbone", "base", "arch", "architecture", "layers",
    "hidden", "vocab", "modelsize", "n", "count",
}

_BLANKS = {"", "—", "–", "-", "n/a", "na", "?", "none", "null"}

def is_metric_col(table, col):
    """A metric column carries numbers and is not a known descriptor. Sparse (many '—') is fine —
    a column counts as a metric if it has >=1 numeric cell and numbers outweigh non-blank text cells."""
    if str(col).strip().lower() in DESCRIPTOR_NAMES:
        return False
    nums = text = 0
    for r in table.get("rows", []):
        raw = r.get(col)
        if first_num(raw) is not None:
            nums += 1
        elif str(raw).strip().lower() not in _BLANKS:
            text += 1
    return nums > 0 and nums >= text

def _norm(s):
    return "".join(ch for ch in str(s).lower() if ch.isalnum() or ch == "@")

def metric_names_match(a, b):
    """Tolerant match between a metric name and a column header (R@1K vs Recall@1K, nDCG@10)."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    # compare the '@suffix' (e.g. @1k) plus leading letter, handling R@ vs Recall@
    if "@" in na and "@" in nb:
        (ha, sa), (hb, sb) = na.split("@", 1), nb.split("@", 1)
        if sa == sb and ha[:1] == hb[:1]:
            return True
    return False

def load():
    out = []
    for p in sorted(glob.glob(os.path.join(DATADIR, "*.json"))):
        with open(p) as f:
            try:
                out.append(json.load(f))
            except Exception as e:
                print(f"  !! {os.path.basename(p)} failed to parse: {e}")
    return out

def metric_cols(table):
    """Numeric metric columns, in original order, excluding Model + text descriptors."""
    return [c for c in table.get("columns", []) if c != "Model" and is_metric_col(table, c)]

def descriptor_cols(table):
    """Non-Model, non-numeric columns (e.g. Type, Params, Length) — shown as text in the table."""
    return [c for c in table.get("columns", []) if c != "Model" and not is_metric_col(table, c)]

def numeric_vals(table, col):
    return [n for r in table.get("rows", []) if (n := first_num(r.get(col))) is not None]

def decimals_for(vals):
    if not vals: return 1
    if all(float(v).is_integer() for v in vals): return 0
    if max(abs(v) for v in vals) <= 1.0: return 3
    return 1

def fmt(v, dec):
    if not isinstance(v, (int, float)): return None
    return f"{v:.{dec}f}"

def primary_metric_name(d):
    for m in d.get("metrics", []):
        if m.get("primary"): return m["name"]
    # fallback: first metric column of first table
    for t in d.get("result_tables", []):
        cols = metric_cols(t)
        if cols: return cols[0]
    return None

def metric_hib(d, name, default=True):
    for m in d.get("metrics", []):
        if m.get("name") == name:
            return bool(m.get("higher_is_better", default))
    # tolerant match (column "R@1K" vs metric "Recall@1K")
    for m in d.get("metrics", []):
        if metric_names_match(name, m.get("name", "")):
            return bool(m.get("higher_is_better", default))
    return default

def resolve_primary_col(d, cols):
    """Pick the metric column this table should rank by."""
    if not cols:
        return None
    prim = primary_metric_name(d)
    if prim in cols:
        return prim
    if prim:  # tolerant match against columns
        for c in cols:
            if metric_names_match(prim, c):
                return c
    return cols[0]

# ---------- section builders ----------

def build_sections_js(d):
    """One chart-section per result_table. Returns (js_sections, sidebar_ids)."""
    sections = []
    for i, t in enumerate(d.get("result_tables", [])):
        cols = metric_cols(t)
        if not cols:
            continue
        sec_id = f"score{i if i else ''}"
        # decimals per metric
        decs = {c: decimals_for(numeric_vals(t, c)) for c in cols}
        rows = []
        for j, r in enumerate(t.get("rows", [])):
            model = str(r.get("Model", ""))
            vals = {c: first_num(r.get(c)) for c in cols}
            raw = {c: ("" if r.get(c) is None else str(r.get(c))) for c in cols}
            tag = next((ch for ch in model if ch.isalnum()), "·").upper()
            rows.append({"model": model, "color": PALETTE[j % len(PALETTE)],
                         "tag": tag, "vals": vals, "raw": raw})
        metrics = [{"key": c, "name": c, "dec": decs[c], "hib": metric_hib(d, c)} for c in cols]
        default_metric = resolve_primary_col(d, cols)
        sections.append({
            "id": sec_id,
            "title": t.get("label", "Score") if len(d.get("result_tables", [])) > 1 else "Score",
            "subtitle": t.get("source_location", ""),
            "metrics": metrics,
            "defaultMetric": default_metric,
            "rows": rows,
        })
    return sections

def sidebar_html(sections):
    items = []
    for s in sections:
        items.append(f'<a href="#{s["id"]}" data-t="{s["id"]}"><span class="sq"></span>{esc(s["title"])}</a>')
    items += [
        '<a href="#cost"><span class="sq"></span>Cost</a>',
        '<a href="#tokens"><span class="sq"></span>Token Usage</a>',
        '<a href="#speed"><span class="sq"></span>Speed</a>',
        '<a href="#turns"><span class="sq"></span>Turns</a>',
        '<a href="#release"><span class="sq"></span>Score vs. Release Date</a>',
        '<a href="#examples"><span class="sq"></span>Example Tasks</a>',
    ]
    return "\n      ".join(items)

def score_sections_html(d, sections):
    out = []
    tables = d.get("result_tables", [])
    for s, t in zip(sections, tables):
        cols = metric_cols(t)
        desc = descriptor_cols(t)
        # metric tabs (numeric metrics only)
        tabs = "".join(
            f'<button data-metric="{esc(c)}" aria-selected="{"true" if c==s["defaultMetric"] else "false"}">{esc(c)}</button>'
            for c in cols)
        # exact table header: Model + descriptors (text) + metric cols + placeholders
        head = "".join(f'<th>{esc(c)}</th>' for c in desc)
        head += "".join(f'<th class="n">{esc(c)}</th>' for c in cols)
        head += '<th class="n">Cost/Task</th><th class="n">Tokens</th><th class="n">Time/Task</th>'
        # exact table body — values printed VERBATIM as the paper reported them
        body_rows = []
        for j, r in enumerate(t.get("rows", [])):
            color = PALETTE[j % len(PALETTE)]
            tds = f'<td class="mdl"><i style="background:{color}"></i>{esc(r.get("Model",""))}</td>'
            for c in desc:
                dv = r.get(c)
                tds += f'<td>{esc(dv)}</td>' if dv not in (None, "") else '<td class="na">—</td>'
            for c in cols:
                dv = r.get(c)
                tds += f'<td class="n">{esc(dv)}</td>' if dv not in (None, "") else '<td class="na">—</td>'
            tds += '<td class="na">—</td><td class="na">—</td><td class="na">—</td>'
            body_rows.append(f"<tr>{tds}</tr>")
        body = "\n          ".join(body_rows)
        subtitle = esc(t.get("source_location", ""))
        multi_lbl = f'{esc(t.get("label",""))} · ' if len(tables) > 1 else ''
        out.append(f'''
      <section class="section" id="{s['id']}">
        <div class="sec-title"><span class="sq"></span><h2>{esc(s['title'])}</h2></div>
        <div class="card">
          <div class="seg" data-seg="{s['id']}">{tabs}</div>
          <div class="card-in">
            <div class="card-head">
              <div>
                <div class="ct" id="ct-{s['id']}">{esc(d['title'])}: {esc(s['defaultMetric'])}</div>
                <div class="cs">{multi_lbl}reproduced verbatim from {subtitle}</div>
              </div>
              <div class="card-tools">
                <span class="tool" title="Copy link">\U0001f517</span><span class="tool" title="View as table">▦</span>
              </div>
            </div>
            <div class="ctrls"><span class="dropdown">{len(t.get("rows", []))} models <span class="cv">▾</span></span></div>
            <div class="plot">
              <div class="watermark"><span class="m"></span>tau labs</div>
              <div class="vchart" id="vchart-{s['id']}"></div>
              <div class="xaxis" id="xaxis-{s['id']}"></div>
            </div>
            <div class="foot-note">◔ Models reproduced verbatim from the paper; scores never recomputed.</div>
          </div>
        </div>
        <div class="tblcard"><table class="exact">
          <thead><tr><th>Model</th>{head}</tr></thead>
          <tbody>
          {body}
          </tbody>
        </table></div>
      </section>''')
    return "\n".join(out)

PLACEHOLDER_SECTIONS = '''
      <section class="section" id="cost" style="margin-top:44px">
        <div class="sec-title"><span class="sq"></span><h2>Cost</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>Cost per Task — not yet measured</h3>
          <p>An Artificial-Analysis-style efficiency metric. tau labs reproduces only what each paper reports; inference-cost views are placeholders until measured.</p></div></div>
      </section>
      <section class="section" id="tokens" style="margin-top:44px">
        <div class="sec-title"><span class="sq"></span><h2>Token Usage</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>Output Tokens — not yet measured</h3>
          <p>Output tokens per task. Not reported by the paper; placeholder.</p></div></div>
      </section>
      <section class="section" id="speed" style="margin-top:44px">
        <div class="sec-title"><span class="sq"></span><h2>Speed</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>Time per Task — not yet measured</h3>
          <p>Wall-clock time per task. Not reported by the paper; placeholder.</p></div></div>
      </section>
      <section class="section" id="turns" style="margin-top:44px">
        <div class="sec-title"><span class="sq"></span><h2>Turns</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>Average Turns — not applicable</h3>
          <p>These benchmarks are single-shot evaluations, so agent turns generally don't apply; placeholder.</p></div></div>
      </section>
      <section class="section" id="release" style="margin-top:44px">
        <div class="sec-title"><span class="sq"></span><h2>Score vs. Release Date</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>Score vs. Release Date</h3>
          <p>Scatter of score against model release date. Placeholder — release dates not yet wired in.</p><div class="scatter-ph"></div></div></div>
      </section>
      <section class="section" id="examples" style="margin-top:44px">
        <div class="sec-title"><span class="sq"></span><h2>Example Tasks</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>Example Tasks &amp; Submissions</h3>
          <p>Worked task instances and per-model submissions. Placeholder — tau labs does not fabricate examples; real instances live in the dataset's repo.</p></div></div>
      </section>'''

def callout_html(d):
    tables = d.get("result_tables", [])
    if not tables: return ""
    t = tables[0]
    cols = metric_cols(t)
    prim = resolve_primary_col(d, cols)
    if not prim: return ""
    hib = metric_hib(d, prim)
    scored = [(first_num(r.get(prim)), r) for r in t.get("rows", [])]
    scored = [(v, r) for v, r in scored if v is not None]
    scored.sort(key=lambda x: x[0], reverse=hib)
    top = scored[:3]
    if not top: return ""
    parts = []
    for k, (v, r) in enumerate(top):
        disp = esc(r.get(prim))
        verb = "scores the highest on" if k == 0 else ("followed by" if k == 1 else "and")
        if k == 0:
            parts.append(f'<b>{esc(r["Model"])}</b> {verb} {esc(d["title"])} with a {esc(prim)} of <span class="sc">{disp}</span>')
        else:
            parts.append(f'{verb} <b>{esc(r["Model"])}</b> with <span class="sc">{disp}</span>')
    sentence = ", ".join(parts) + "."
    return f'''
  <div class="callout">
    <span class="lbl">{esc(d['title'])}</span>
    <p>{sentence}</p>
  </div>'''

def related_links(d):
    links = [f'<a class="pill" href="{esc(d["paper"]["url"])}"><span class="li"></span>{esc(d["title"])} paper (arXiv:{esc(d["paper"]["arxiv_id"])}) <span class="ar">↗</span></a>']
    repo = d.get("repo", {})
    if repo.get("url") and repo.get("status") != "none":
        label = repo["url"].replace("https://github.com/", "").rstrip("/")
        links.append(f'<a class="pill" href="{esc(repo["url"])}"><span class="li"></span>{esc(label)} <span class="ar">↗</span></a>')
    return "\n        ".join(links)

def chips_html(d):
    st = d.get("repo", {}).get("status", "none")
    cls, txt = REPO_CHIP.get(st, REPO_CHIP["none"])
    chips = [f'<span class="{cls}">{txt}</span>']
    chips.append(f'<span class="chip">Task <b>{esc(d["task"]["task_type"])}</b></span>')
    # show the metric the leaderboard actually ranks by (an existing column)
    tables = d.get("result_tables", [])
    prim = resolve_primary_col(d, metric_cols(tables[0])) if tables else None
    if prim:
        chips.append(f'<span class="chip">Primary <b>{esc(prim)}</b></span>')
    nmodels = max((len(t.get("rows", [])) for t in d.get("result_tables", [])), default=0)
    if nmodels:
        chips.append(f'<span class="chip">Models <b>{nmodels}</b></span>')
    ash = d["paper"].get("authors_short", "")
    yr = d["paper"].get("year", "")
    if ash or yr:
        chips.append(f'<span class="chip">{esc(ash)} <b>{esc(yr)}</b></span>')
    return "\n        ".join(chips)

def explore_html(d, all_ds):
    cards = []
    for o in all_ds:
        if o["slug"] == d["slug"]: continue
        cards.append(f'<a class="xcard" href="{esc(o["slug"])}.html"><div class="xt">{esc(o["title"])}</div>'
                     f'<div class="xd">{esc(o["task"].get("one_liner",""))}</div>'
                     f'<div class="xm">{esc(o["task"].get("task_type",""))}</div></a>')
    return "\n      ".join(cards)

def prose_details(title, text, open_=True):
    if not text: return ""
    paras = "".join(f"<p>{esc(p.strip())}</p>" for p in str(text).split("\n") if p.strip())
    return f'''
  <details class="disc" {"open" if open_ else ""}>
    <summary><h2>{esc(title)}</h2><span class="x">✕</span></summary>
    <div class="body">{paras}</div>
  </details>'''

PAGE_JS = r'''
<script>
const DATA = JSON.parse(document.getElementById('page-data').textContent);
const $=s=>document.querySelector(s);
function fmt(v,d){return v==null?'—':Number(v).toFixed(d);}
function drawSection(sec, metricKey){
  const m = sec.metrics.find(x=>x.key===metricKey) || sec.metrics[0];
  const rows = sec.rows.filter(r=>r.vals[m.key]!=null).slice()
      .sort((a,b)=> m.hib ? b.vals[m.key]-a.vals[m.key] : a.vals[m.key]-b.vals[m.key]);
  const max = Math.max(...rows.map(r=>Math.abs(r.vals[m.key])), 1e-9);
  const ct = document.getElementById('ct-'+sec.id);
  if(ct) ct.textContent = DATA.title+': '+m.name;
  const gl=[0,25,50,75,100].map(p=>`<div class="gl" style="bottom:${p}%"></div>`).join("");
  document.getElementById('vchart-'+sec.id).innerHTML = gl + rows.map(r=>`
    <div class="vbar"><span class="v num">${(r.raw&&r.raw[m.key])||fmt(r.vals[m.key],m.dec)}</span>
      <div class="col" style="height:${(Math.abs(r.vals[m.key])/max*100).toFixed(1)}%;background:${r.color}"></div></div>`).join("");
  document.getElementById('xaxis-'+sec.id).innerHTML = rows.map(r=>`
    <div class="xt"><span class="plogo" style="background:${r.color}">${r.tag}</span><span class="lb">${r.model}</span></div>`).join("");
}
DATA.sections.forEach(sec=>{
  drawSection(sec, sec.defaultMetric);
  const seg = document.querySelector('[data-seg="'+sec.id+'"]');
  if(seg) seg.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
    [...seg.children].forEach(x=>x.setAttribute('aria-selected', x===b));
    drawSection(sec, b.dataset.metric);});
});
// scroll-spy
const links=[...document.querySelectorAll('.side a')];
const spy=new IntersectionObserver(es=>{es.forEach(en=>{if(en.isIntersecting){
  links.forEach(l=>l.classList.toggle('active', l.getAttribute('href')==='#'+en.target.id));}});},
  {rootMargin:"-40% 0px -55% 0px"});
document.querySelectorAll('.section').forEach(s=>spy.observe(s));
// theme
$('#theme').onclick=()=>{const cur=document.documentElement.getAttribute('data-theme');
  const mq=matchMedia('(prefers-color-scheme:dark)').matches;
  document.documentElement.setAttribute('data-theme', cur?(cur==='dark'?'light':'dark'):(mq?'light':'dark'));};
</script>'''

HEAD = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,400;6..72,500;6..72,600&family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="styles.css">
</head>
<body>'''

NAV = '''
<nav class="nav"><div class="wrap">
  <a class="logo" href="index.html"><span class="mk"></span>tau&nbsp;labs</a>
  <div class="mainnav">
    <a href="index.html">Datasets</a><a href="index.html">Tasks</a><a href="index.html">Leaderboards</a><a href="index.html">About</a>
  </div>
  <div class="right">
    <button class="btn dark">GitHub</button>
    <button class="icobtn" title="Search">⌕</button>
    <button class="icobtn" title="Share">⤴</button>
  </div>
</div></nav>'''

FOOTER = '''
<footer class="foot"><div class="wrap">
  <div class="cols">
    <div class="bc"><a class="logo" href="index.html"><span class="mk"></span>tau&nbsp;labs</a>
      <p>Faithful, paper-sourced leaderboards for legal-NLP benchmarks. Numbers reproduced from each paper's main table — never recomputed.</p></div>
    <div><h4>Explore</h4><ul><li><a href="index.html">All datasets</a></li><li><a href="index.html">Task types</a></li><li><a href="index.html">Leaderboards</a></li></ul></div>
    <div><h4>Project</h4><ul><li><a href="index.html">Methodology</a></li><li><a href="index.html">Data sources</a></li><li><a href="index.html">Contributing</a></li></ul></div>
    <div><h4>Connect</h4><ul><li><a href="index.html">GitHub</a></li><li><a href="index.html">arXiv sources</a></li></ul></div>
  </div>
  <div class="base"><span>© 2026 tau labs. Scores reproduced from source papers.</span><span>Terms · Privacy</span></div>
</div></footer>
<div id="fab"><button id="theme" title="Toggle light/dark">◐</button></div>'''

def render_page(d, all_ds):
    sections = build_sections_js(d)
    no_results = d.get("flags", {}).get("no_results_table") or not sections
    page_data = {"title": d["title"], "sections": [
        {"id": s["id"], "defaultMetric": s["defaultMetric"],
         "metrics": [{"key": m["key"], "name": m["name"], "dec": m["dec"], "hib": m["hib"]} for m in s["metrics"]],
         "rows": s["rows"]} for s in sections]}
    data_json = json.dumps(page_data, ensure_ascii=False)

    if no_results:
        score_block = '''
      <section class="section" id="score">
        <div class="sec-title"><span class="sq"></span><h2>Score</h2></div>
        <div class="card"><div class="empty"><div class="e-ic">◷</div><h3>No leaderboard table in the paper</h3>
        <p>This is a dataset/resource paper without a headline results table. Task and metric definitions are shown above.</p></div></div>
      </section>'''
        sidebar = sidebar_html([])
    else:
        score_block = score_sections_html(d, sections)
        sidebar = sidebar_html(sections)

    parts = [
        HEAD.format(title=esc(f'{d["title"]} — tau labs')),
        NAV,
        '\n<main class="wrap">',
        f'''
  <section class="hero">
    <div>
      <a class="crumb" href="index.html">← All datasets</a>
      <h1>{esc(d["title"])} Benchmark<br>Leaderboard</h1>
      <p class="desc">{esc(d["task"].get("description",""))}</p>
      <a class="seeex" href="#examples">See example tasks ↓</a>
      <div class="metarow">
        {chips_html(d)}
      </div>
    </div>
    <aside class="rel">
      <div class="rh"><h3>Related Links</h3><span class="x">✕</span></div>
      <div class="links">
        {related_links(d)}
      </div>
    </aside>
  </section>''',
        prose_details("Background", d["task"].get("background", "")),
        prose_details("Methodology", d["task"].get("methodology", "")),
        callout_html(d),
        f'''
  <div class="main">
    <nav class="side" id="side">
      {sidebar}
    </nav>
    <div>{score_block}{PLACEHOLDER_SECTIONS}
    </div>
  </div>''',
        f'''
  <section style="margin-top:56px">
    <div class="sec-title"><span class="sq"></span><h2 class="serif" style="font-size:26px">Explore other datasets</h2></div>
    <div class="explore">
      {explore_html(d, all_ds)}
    </div>
  </section>''',
        '\n</main>',
        FOOTER,
        f'\n<script id="page-data" type="application/json">{data_json}</script>',
        PAGE_JS,
        '\n</body>\n</html>',
    ]
    return "".join(parts)

def render_index(all_ds):
    cards = []
    for d in all_ds:
        st = d.get("repo", {}).get("status", "none")
        cls, txt = REPO_CHIP.get(st, REPO_CHIP["none"])
        prim = primary_metric_name(d) or ""
        cards.append(f'''<a class="xcard" href="{esc(d["slug"])}.html">
        <div class="xt">{esc(d["title"])}</div>
        <div class="xd">{esc(d["task"].get("one_liner",""))}</div>
        <div class="xm">{esc(d["task"].get("task_type",""))} · {esc(prim)}</div>
        <div style="margin-top:10px"><span class="{cls}" style="font-size:11px">{txt}</span></div>
      </a>''')
    grid = "\n      ".join(cards)
    return "".join([
        HEAD.format(title="tau labs — legal-NLP benchmark leaderboards"),
        NAV,
        '\n<main class="wrap">',
        f'''
  <section class="hero" style="grid-template-columns:1fr">
    <div>
      <h1 style="max-width:16ch">Legal-NLP benchmark leaderboards</h1>
      <p class="desc">tau labs reproduces the headline results of legal-NLP benchmark papers in one consistent, Artificial-Analysis-style view. Every score is copied verbatim from the source paper's main results table — never recomputed. Repository status is flagged per dataset.</p>
    </div>
  </section>
  <section style="margin-top:20px">
    <div class="sec-title"><span class="sq"></span><h2 class="serif" style="font-size:26px">{len(all_ds)} datasets</h2></div>
    <div class="explore">
      {grid}
    </div>
  </section>''',
        '\n</main>',
        FOOTER,
        PAGE_JS.replace("const DATA = JSON.parse(document.getElementById('page-data').textContent);",
                        "const DATA={sections:[]};").replace("DATA.sections.forEach", "[].forEach"),
        '\n</body>\n</html>',
    ])

def main():
    ds = load()
    if not ds:
        print("No JSON in site/data/ yet."); return
    ds.sort(key=lambda d: d["title"].lower())
    for d in ds:
        out = os.path.join(HERE, f'{d["slug"]}.html')
        with open(out, "w") as f:
            f.write(render_page(d, ds))
        print(f"  wrote {d['slug']}.html")
    with open(os.path.join(HERE, "index.html"), "w") as f:
        f.write(render_index(ds))
    print(f"  wrote index.html  ({len(ds)} datasets)")

if __name__ == "__main__":
    main()
