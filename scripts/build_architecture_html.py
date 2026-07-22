"""Generate the self-contained Mergepath architecture HTML pack."""

from __future__ import annotations

import html
import logging
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "build_docs" / "html"
LOGGER = logging.getLogger(__name__)

COMMON_CSS = r"""
:root {
  color-scheme: dark;
  --bg: #020617;
  --surface: #0f172a;
  --surface-2: #111c31;
  --surface-3: #17233a;
  --text: #f8fafc;
  --muted: #a8b3c6;
  --border: #334155;
  --blue: #60a5fa;
  --blue-deep: #2563eb;
  --cyan: #22d3ee;
  --green: #4ade80;
  --amber: #fbbf24;
  --rose: #fb7185;
  --violet: #a78bfa;
  --max: 1180px;
  --radius: 16px;
  --shadow: 0 18px 50px rgba(0, 0, 0, .28);
  font-family: "Fira Sans", "Segoe UI", system-ui, -apple-system, sans-serif;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; background: var(--bg); }
body {
  margin: 0;
  min-width: 320px;
  background:
    radial-gradient(circle at 90% -10%, rgba(37, 99, 235, .18), transparent 34rem),
    radial-gradient(circle at -8% 35%, rgba(34, 211, 238, .08), transparent 30rem),
    var(--bg);
  color: var(--text);
  font-size: 16px;
  line-height: 1.55;
  overflow-x: hidden;
}
a { color: var(--blue); text-underline-offset: 3px; }
a:hover { color: #93c5fd; }
a:focus-visible, summary:focus-visible {
  outline: 3px solid var(--amber);
  outline-offset: 4px;
  border-radius: 6px;
}
.skip-link {
  position: fixed;
  z-index: 50;
  top: 10px;
  left: 10px;
  transform: translateY(-160%);
  padding: 10px 14px;
  color: #08111f;
  background: var(--amber);
  border-radius: 8px;
  font-weight: 800;
}
.skip-link:focus { transform: translateY(0); }
.topbar {
  position: sticky;
  z-index: 20;
  top: 0;
  border-bottom: 1px solid rgba(51, 65, 85, .78);
  background: rgba(2, 6, 23, .88);
  backdrop-filter: blur(16px);
}
.topbar-inner {
  width: 100%;
  max-width: var(--max);
  min-height: 68px;
  margin: 0 auto;
  padding: 10px 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--text);
  font-weight: 850;
  text-decoration: none;
  letter-spacing: -.02em;
}
.brandmark {
  width: 36px;
  height: 36px;
  display: grid;
  place-items: center;
  border: 1px solid #4f77dc;
  border-radius: 10px;
  color: #fff;
  background: linear-gradient(145deg, #2563eb, #1d4ed8);
  box-shadow: inset 0 1px 0 rgba(255,255,255,.2);
  font-family: "Fira Code", Consolas, monospace;
  font-weight: 900;
}
.nav { min-width: 0; max-width: 100%; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.nav a {
  min-height: 44px;
  padding: 10px 13px;
  display: inline-flex;
  align-items: center;
  border: 1px solid transparent;
  border-radius: 10px;
  color: var(--muted);
  text-decoration: none;
  font-size: .9rem;
  font-weight: 700;
  transition: color .18s ease, border-color .18s ease, background .18s ease;
}
.nav a:hover { color: var(--text); border-color: var(--border); background: var(--surface); }
.nav a[aria-current="page"] { color: var(--text); border-color: #3f5f9f; background: #172650; }
.page { width: 100%; max-width: var(--max); margin: 0 auto; padding: 62px 24px 92px; }
.hero {
  width: 100%;
  max-width: 100%;
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(280px, .65fr);
  gap: 34px;
  align-items: end;
  padding: 34px;
  border: 1px solid var(--border);
  border-radius: 22px;
  background: linear-gradient(135deg, rgba(15, 23, 42, .97), rgba(17, 28, 49, .88));
  box-shadow: var(--shadow);
  overflow: hidden;
}
.hero > * { min-width: 0; }
.hero::after {
  content: "";
  position: absolute;
  right: -80px;
  top: -110px;
  width: 300px;
  height: 300px;
  border: 54px solid rgba(96, 165, 250, .06);
  border-radius: 50%;
  pointer-events: none;
}
.eyebrow {
  margin: 0 0 12px;
  color: var(--cyan);
  font-family: "Fira Code", Consolas, monospace;
  font-size: .76rem;
  font-weight: 800;
  letter-spacing: .14em;
  text-transform: uppercase;
}
h1, h2, h3 { margin-top: 0; line-height: 1.12; letter-spacing: -.035em; }
h1 { max-width: 850px; margin-bottom: 18px; font-size: clamp(2.35rem, 6vw, 5.4rem); }
h2 { margin-bottom: 14px; font-size: clamp(1.65rem, 3vw, 2.45rem); }
h3 { margin-bottom: 9px; font-size: 1.08rem; }
.lede { max-width: 760px; margin: 0; overflow-wrap: anywhere; color: #cad4e2; font-size: clamp(1.02rem, 1.8vw, 1.25rem); }
.hero-aside { position: relative; z-index: 1; display: grid; gap: 10px; }
.status-line { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border: 1px solid var(--border); border-radius: 12px; background: rgba(2, 6, 23, .55); }
.status-dot { width: 10px; height: 10px; flex: 0 0 auto; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 5px rgba(74, 222, 128, .11); }
.status-dot.amber { background: var(--amber); box-shadow: 0 0 0 5px rgba(251, 191, 36, .11); }
.status-line strong { display: block; font-size: .9rem; }
.status-line span { display: block; color: var(--muted); font-size: .77rem; }
.section { padding-top: 76px; }
.section-head { max-width: 780px; margin-bottom: 24px; }
.section-head p { margin: 0; color: var(--muted); }
.badge-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 22px; }
.badge { max-width: 100%; display: inline-flex; align-items: center; min-height: 34px; padding: 6px 11px; overflow-wrap: anywhere; border: 1px solid var(--border); border-radius: 999px; color: #d7e0ed; background: #0b1426; font-size: .78rem; font-weight: 760; }
.badge.blue { border-color: #315caa; color: #bfdbfe; background: #102650; }
.badge.green { border-color: #307a4d; color: #bbf7d0; background: #0b2b1d; }
.badge.amber { border-color: #8a6820; color: #fde68a; background: #302408; }
.badge.rose { border-color: #8e3549; color: #fecdd3; background: #32121a; }
.grid { display: grid; gap: 16px; }
.grid-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.grid-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.grid-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.card {
  position: relative;
  min-width: 0;
  padding: 20px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: rgba(15, 23, 42, .92);
}
.card.accent-blue { border-top: 4px solid var(--blue); }
.card.accent-green { border-top: 4px solid var(--green); }
.card.accent-amber { border-top: 4px solid var(--amber); }
.card.accent-rose { border-top: 4px solid var(--rose); }
.card.accent-violet { border-top: 4px solid var(--violet); }
.card p { margin: 0; color: var(--muted); }
.card ul { margin: 10px 0 0; padding-left: 18px; color: var(--muted); }
.card li + li { margin-top: 6px; }
.kicker { margin-bottom: 8px; color: var(--blue); font-family: "Fira Code", Consolas, monospace; font-size: .72rem; font-weight: 850; letter-spacing: .08em; text-transform: uppercase; }
.metric-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.metric { padding: 18px; border: 1px solid var(--border); border-radius: 14px; background: rgba(15, 23, 42, .88); }
.metric strong { display: block; font-family: "Fira Code", Consolas, monospace; font-size: clamp(1.7rem, 4vw, 2.8rem); line-height: 1; }
.metric span { display: block; margin-top: 9px; color: var(--muted); font-size: .83rem; }
.metric.blue strong { color: var(--blue); }
.metric.green strong { color: var(--green); }
.metric.amber strong { color: var(--amber); }
.metric.rose strong { color: var(--rose); }
.flow-panel { padding: 24px; border: 1px solid var(--border); border-radius: 20px; background: rgba(9, 16, 31, .86); overflow: hidden; }
.flow { display: grid; grid-template-columns: repeat(7, minmax(110px, 1fr)); gap: 10px; align-items: stretch; }
.flow.compact { grid-template-columns: repeat(6, minmax(105px, 1fr)); }
.flow-step { min-height: 128px; padding: 15px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface); }
.flow-step .num { width: 28px; height: 28px; display: grid; place-items: center; border-radius: 8px; color: #fff; background: var(--blue-deep); font-family: "Fira Code", Consolas, monospace; font-size: .76rem; font-weight: 900; }
.flow-step strong { display: block; margin-top: 14px; }
.flow-step small { display: block; margin-top: 5px; color: var(--muted); line-height: 1.4; }
.flow-step.gate { border-color: #4b6db5; background: #102248; }
.flow-step.good { border-color: #32784d; background: #0b291b; }
.flow-step.learn { border-color: #7256af; background: #21173d; }
.flow-note { margin: 16px 0 0; color: var(--muted); font-size: .82rem; }
.plane-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.plane { position: relative; padding: 22px; border: 1px solid var(--border); border-radius: 18px; background: var(--surface); overflow: hidden; }
.plane::before { content: ""; display: block; width: 42px; height: 5px; margin-bottom: 18px; border-radius: 99px; background: var(--blue); }
.plane.control::before { background: var(--amber); }
.plane.learning::before { background: var(--violet); }
.plane ul { margin: 14px 0 0; padding-left: 18px; color: var(--muted); }
.decision-paths { display: grid; grid-template-columns: 1.25fr .9fr .9fr .75fr; gap: 12px; }
.decision { padding: 18px; border: 1px solid var(--border); border-radius: 15px; background: var(--surface); }
.decision strong { display: block; margin-bottom: 6px; }
.decision p { margin: 0; color: var(--muted); font-size: .88rem; }
.decision.contribute { border-color: #347c50; }
.decision.ask { border-color: #8f6d21; }
.decision.reply { border-color: #315ca8; }
.decision.skip { border-color: #894054; }
.review-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.reviewer { padding: 15px; border: 1px solid var(--border); border-radius: 13px; background: #0b1426; }
.reviewer strong { display: block; font-size: .92rem; }
.reviewer span { display: block; margin-top: 4px; color: var(--muted); font-size: .78rem; }
.reviewer.hard { border-left: 4px solid var(--rose); }
.reviewer.advisory { border-left: 4px solid var(--amber); }
.loop { display: grid; grid-template-columns: repeat(7, minmax(100px, 1fr)); gap: 9px; }
.loop-step { padding: 15px; border: 1px solid var(--border); border-radius: 13px; background: var(--surface); text-align: center; }
.loop-step strong { display: block; font-size: .86rem; }
.loop-step span { display: block; margin-top: 5px; color: var(--muted); font-size: .74rem; }
.loop-step.active { border-color: #32784d; background: #0b291b; }
.loop-step.rollback { border-color: #8e3549; background: #32121a; }
.callout { padding: 22px; border: 1px solid #3f5f9f; border-radius: 16px; background: #0f2247; }
.callout strong { display: block; margin-bottom: 6px; color: #dbeafe; }
.callout p { margin: 0; color: #b7c8e6; }
.warning { border-color: #8a6820; background: #302408; }
.warning strong { color: #fde68a; }
.warning p { color: #ead9a4; }
.danger { border-color: #8e3549; background: #32121a; }
.danger strong { color: #fecdd3; }
.danger p { color: #e8b7c0; }
.timeline { position: relative; display: grid; gap: 14px; }
.timeline::before { content: ""; position: absolute; left: 25px; top: 25px; bottom: 25px; width: 2px; background: #2d4e86; }
.milestone { position: relative; display: grid; grid-template-columns: 52px minmax(0, 1fr); gap: 16px; align-items: start; }
.milestone-num { z-index: 1; width: 52px; height: 52px; display: grid; place-items: center; border: 2px solid #4f77c8; border-radius: 14px; color: #dbeafe; background: #102248; font-family: "Fira Code", Consolas, monospace; font-weight: 900; }
.milestone-body { padding: 18px 20px; border: 1px solid var(--border); border-radius: 15px; background: var(--surface); }
.milestone-body p { margin: 0; color: var(--muted); }
.milestone-body .exit { margin-top: 12px; color: #d1fae5; font-size: .84rem; }
.entity-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.entity { padding: 18px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface); }
.entity code { color: var(--cyan); font-family: "Fira Code", Consolas, monospace; font-weight: 750; }
.entity p { margin: 8px 0 0; color: var(--muted); font-size: .85rem; }
.entity .fields { margin-top: 12px; color: #d8e1ef; font-family: "Fira Code", Consolas, monospace; font-size: .72rem; line-height: 1.7; }
.table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 15px; }
table { width: 100%; border-collapse: collapse; background: var(--surface); }
th, td { padding: 14px 16px; border-bottom: 1px solid #29374d; text-align: left; vertical-align: top; }
th { color: #dbeafe; background: #111f36; font-size: .77rem; letter-spacing: .06em; text-transform: uppercase; }
td { color: var(--muted); }
tr:last-child td { border-bottom: 0; }
.link-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.link-card { min-height: 230px; display: flex; flex-direction: column; padding: 22px; border: 1px solid var(--border); border-radius: 18px; color: var(--text); background: var(--surface); text-decoration: none; transition: transform .18s ease, border-color .18s ease, background .18s ease; }
.link-card:hover { transform: translateY(-2px); border-color: #4f77c8; color: var(--text); background: #111f36; }
.link-card .icon { width: 48px; height: 48px; display: grid; place-items: center; margin-bottom: 26px; border: 1px solid #3e5f9e; border-radius: 13px; color: var(--blue); background: #102248; }
.link-card svg { width: 25px; height: 25px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.link-card p { margin: 0; color: var(--muted); }
.link-card .arrow { margin-top: auto; padding-top: 18px; color: var(--blue); font-family: "Fira Code", Consolas, monospace; font-size: .82rem; font-weight: 800; }
.source-strip { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px; padding: 18px; border: 1px solid var(--border); border-radius: 14px; background: #0a1222; }
.source-strip p { margin: 0; color: var(--muted); }
.source-strip a { min-height: 44px; display: inline-flex; align-items: center; padding: 8px 13px; border: 1px solid #3f5f9f; border-radius: 10px; color: #dbeafe; background: #102248; text-decoration: none; font-weight: 800; }
.footer { max-width: var(--max); margin: 0 auto; padding: 0 24px 42px; color: #7f8da3; font-size: .8rem; }
code { font-family: "Fira Code", Consolas, monospace; }
details { border: 1px solid var(--border); border-radius: 14px; background: var(--surface); }
summary { min-height: 48px; padding: 13px 16px; cursor: pointer; color: #dbeafe; font-weight: 800; }
.details-body { padding: 0 16px 16px; color: var(--muted); }
.details-body ul { margin: 0; padding-left: 20px; }
@media (max-width: 980px) {
  .hero { grid-template-columns: 1fr; }
  .grid-4, .metric-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .grid-3, .plane-grid, .entity-grid, .link-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .flow, .flow.compact { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .decision-paths { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .loop { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .topbar-inner { align-items: flex-start; flex-direction: column; gap: 8px; padding: 10px 16px; }
  .nav { width: 100%; overflow-x: auto; flex-wrap: nowrap; padding-bottom: 2px; }
  .nav a { flex: 0 0 auto; }
  .page { padding: 34px 16px 72px; }
  .hero { padding: 24px 20px; border-radius: 18px; }
  h1 { font-size: clamp(2.2rem, 13vw, 3.5rem); }
  .section { padding-top: 58px; }
  .grid-2, .grid-3, .grid-4, .plane-grid, .entity-grid, .link-cards, .review-grid { grid-template-columns: 1fr; }
  .flow, .flow.compact { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .flow-step { min-height: 114px; }
  .decision-paths, .loop { grid-template-columns: 1fr 1fr; }
  .metric-grid { grid-template-columns: 1fr 1fr; }
  .source-strip { align-items: stretch; flex-direction: column; }
  .source-strip a { justify-content: center; }
}
@media (max-width: 430px) {
  .flow, .flow.compact, .decision-paths, .loop, .metric-grid { grid-template-columns: 1fr; }
  .hero-aside { grid-template-columns: 1fr; }
  .milestone { grid-template-columns: 44px minmax(0, 1fr); gap: 10px; }
  .milestone-num { width: 44px; height: 44px; }
  .timeline::before { left: 21px; }
  .milestone-body { padding: 16px; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { scroll-behavior: auto !important; transition: none !important; animation: none !important; }
}
@media print {
  :root { color-scheme: light; --bg: #fff; --surface: #fff; --surface-2: #f8fafc; --surface-3: #f1f5f9; --text: #0f172a; --muted: #475569; --border: #cbd5e1; }
  body { background: #fff; color: #0f172a; }
  .topbar { position: static; background: #fff; }
  .nav { display: none; }
  .hero, .card, .flow-panel, .flow-step, .plane, .decision, .reviewer, .loop-step, .milestone-body, .entity, table, .link-card, details { color: #0f172a; background: #fff !important; box-shadow: none; break-inside: avoid; }
  .section { padding-top: 34px; }
  a { color: #1d4ed8; }
}
"""


ICONS = {
    "architecture": """<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="6" height="6" rx="1"/><rect x="15" y="3" width="6" height="6" rx="1"/><rect x="9" y="15" width="6" height="6" rx="1"/><path d="M6 9v3h12V9M12 12v3"/></svg>""",
    "milestones": """<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 3v18M5 5h11l-2 3 2 3H5M9 16h10M9 20h7"/></svg>""",
    "database": """<svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/></svg>""",
}


def navigation(active: str) -> str:
    links = (
        ("index", "Overview", "index.html"),
        ("architecture", "Architecture", "architecture.html"),
        ("milestones", "Milestones", "milestones.html"),
        ("data", "Data model", "data-model.html"),
    )
    rendered: list[str] = []
    for key, label, href in links:
        current = ' aria-current="page"' if key == active else ""
        rendered.append(f'<a href="{href}"{current}>{label}</a>')
    return "".join(rendered)


def page(*, title: str, description: str, active: str, body: str) -> str:
    safe_title = html.escape(title)
    safe_description = html.escape(description)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="dark">
  <meta name="theme-color" content="#020617">
  <meta name="description" content="{safe_description}">
  <title>{safe_title}</title>
  <style>{COMMON_CSS}</style>
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="topbar">
    <div class="topbar-inner">
      <a class="brand" href="index.html" aria-label="Mergepath architecture overview"><span class="brandmark" aria-hidden="true">M</span><span>Mergepath Architecture</span></a>
      <nav class="nav" aria-label="Architecture pack">{navigation(active)}</nav>
    </div>
  </header>
  <main class="page" id="main">{body}</main>
  <footer class="footer">Mergepath architecture pack · Accepted architecture plus milestone implementation status · Self-contained and offline-safe</footer>
</body>
</html>
"""


def index_body() -> str:
    return f"""
<section class="hero">
  <div>
    <p class="eyebrow">Architecture pack · Start here</p>
    <h1>Build trust.<br>Then earn autonomy.</h1>
    <p class="lede">Mergepath becomes a quiet OSS contributor: prove the issue, ship a small tested fix, review itself independently, act through one guarded gateway, and improve only through replay, approval, canary, and rollback.</p>
    <div class="badge-row"><span class="badge green">North star: merged PRs</span><span class="badge blue">Evidence before action</span><span class="badge amber">Human approval for policy changes</span><span class="badge rose">Automatic rollback</span></div>
  </div>
  <div class="hero-aside" aria-label="Architecture status">
    <div class="status-line"><span class="status-dot"></span><div><strong>M0 complete</strong><span>Fail-closed baseline committed and under review</span></div></div>
    <div class="status-line"><span class="status-dot"></span><div><strong>M3 locally complete</strong><span>Independent review and authenticated local controls remain non-executing</span></div></div>
    <div class="status-line"><span class="status-dot amber"></span><div><strong>M4 local soak</strong><span>Read-only outcome facts and follow-through passed regression validation; AWS remains unchanged</span></div></div>
  </div>
</section>

<section class="section" aria-labelledby="baseline-title">
  <div class="section-head"><p class="eyebrow">Why the redesign exists</p><h2 id="baseline-title">Activity did not become contribution</h2><p>The July 19 audit showed a large public footprint with very little verified traction. These numbers are the baseline the new architecture must beat safely.</p></div>
  <div class="metric-grid">
    <div class="metric blue"><strong>700</strong><span>first-contact comments</span></div>
    <div class="metric amber"><strong>79</strong><span>threads with a maintainer reply</span></div>
    <div class="metric green"><strong>7</strong><span>validated good-signal threads</span></div>
    <div class="metric rose"><strong>10</strong><span>explicit warning threads</span></div>
  </div>
</section>

<section class="section" aria-labelledby="flow-title">
  <div class="section-head"><p class="eyebrow">The new operating loop</p><h2 id="flow-title">Every public action must survive the full chain</h2><p>No component can jump directly from an LLM suggestion to GitHub.</p></div>
  <div class="flow-panel">
    <div class="flow">
      <div class="flow-step"><span class="num">01</span><strong>Choose</strong><small>Healthy repo and useful issue</small></div>
      <div class="flow-step"><span class="num">02</span><strong>Prove</strong><small>Immutable repro or diagnosis</small></div>
      <div class="flow-step"><span class="num">03</span><strong>Build</strong><small>Small patch and focused tests</small></div>
      <div class="flow-step gate"><span class="num">04</span><strong>Review</strong><small>Independent hard and advisory reviewers</small></div>
      <div class="flow-step good"><span class="num">05</span><strong>Act</strong><small>One idempotent public gateway</small></div>
      <div class="flow-step"><span class="num">06</span><strong>Observe</strong><small>GitHub facts and follow-through</small></div>
      <div class="flow-step learn"><span class="num">07</span><strong>Learn</strong><small>Replay, shadow, canary, rollback</small></div>
    </div>
    <p class="flow-note">Default when value is missing: <strong>silent skip</strong>. The learner can propose policy; it cannot activate or deploy it.</p>
  </div>
</section>

<section class="section" aria-labelledby="pack-title">
  <div class="section-head"><p class="eyebrow">Open the pack</p><h2 id="pack-title">Three visual documents, one architecture</h2><p>Start with the system, use the milestone map to build it, and use the data model to implement each durable boundary.</p></div>
  <div class="link-cards">
    <a class="link-card" href="architecture.html"><span class="icon">{ICONS['architecture']}</span><h3>System architecture</h3><p>Three planes, contribution paths, evidence, self-review, public gateway, guarded learning, security, and rollback.</p><span class="arrow">OPEN ARCHITECTURE →</span></a>
    <a class="link-card" href="milestones.html"><span class="icon">{ICONS['milestones']}</span><h3>Delivery milestones</h3><p>Eight implementation stages with deliverables, exit tests, canary budget, and release gates.</p><span class="arrow">OPEN PLAN →</span></a>
    <a class="link-card" href="data-model.html"><span class="icon">{ICONS['database']}</span><h3>Canonical data model</h3><p>Evidence, proposals, reviews, public actions, observed facts, labels, policies, evaluation, and canaries.</p><span class="arrow">OPEN DATA MODEL →</span></a>
  </div>
</section>

<section class="section" aria-labelledby="rules-title">
  <div class="section-head"><p class="eyebrow">Non-negotiable rules</p><h2 id="rules-title">Self-improving does not mean self-governing</h2></div>
  <div class="grid grid-4">
    <article class="card accent-blue"><p class="kicker">Evidence</p><h3>No model-authored proof</h3><p>Verification is derived from stored commands, code inspection, hashes, and validation artifacts.</p></article>
    <article class="card accent-green"><p class="kicker">Execution</p><h3>One write gateway</h3><p>Every comment, PR, or reply needs approval, policy, evidence, and an idempotency key.</p></article>
    <article class="card accent-amber"><p class="kicker">Learning</p><h3>Candidate policy only</h3><p>The learner has no credentials, code-editing permission, deployment path, or GitHub write capability.</p></article>
    <article class="card accent-rose"><p class="kicker">Safety</p><h3>Rollback on first breach</h3><p>Warnings, duplicate writes, unsupported claims, secret exposure, or budget breaches stop the canary.</p></article>
  </div>
</section>
"""


def architecture_body() -> str:
    reviewers = (
        ("Repository policy", "AI rules, comment rules, current pause", "hard"),
        ("Evidence", "Fresh repro or source-backed diagnosis", "hard"),
        ("Scope and patch", "Allowlist, one problem, LOC budget", "hard"),
        ("Validation", "Baseline, regression, test and build state", "hard"),
        ("Duplication", "Assignee, linked PR, existing action", "hard"),
        ("Security", "Secrets, unsafe commands, prohibited scope", "hard"),
        ("Reputation", "Warnings, novelty, cadence, relationship", "hard"),
        ("Maintainer style", "Brevity, factuality, tone, clarity", "advisory"),
        ("Follow-through", "Invitation age and unanswered reviews", "hard"),
    )
    reviewer_html = "".join(
        f'<div class="reviewer {kind}"><strong>{name}</strong><span>{description}</span></div>'
        for name, description, kind in reviewers
    )
    return f"""
<section class="hero">
  <div><p class="eyebrow">Accepted target architecture</p><h1>A contributor with a conscience.</h1><p class="lede">Separate generation from judgment, judgment from execution, and execution from learning. That separation is what prevents another comment-volume failure.</p><div class="badge-row"><span class="badge blue">Contribution-first</span><span class="badge green">Immutable evidence</span><span class="badge amber">Independent review</span><span class="badge rose">Fail closed</span></div></div>
  <div class="hero-aside"><div class="status-line"><span class="status-dot"></span><div><strong>North star</strong><span>Merged PRs + healthy maintainer relationships</span></div></div><div class="status-line"><span class="status-dot amber"></span><div><strong>Default action</strong><span>Silence when new value is missing</span></div></div></div>
</section>

<section class="section" aria-labelledby="lessons-title">
  <div class="section-head"><p class="eyebrow">Mistakes become invariants</p><h2 id="lessons-title">The architecture remembers what went wrong</h2></div>
  <div class="grid grid-3">
    <article class="card accent-rose"><h3>Activity was mistaken for outcome</h3><p>Comments and scans are diagnostics. Safety, quality, review, merge, and reputation decide success.</p></article>
    <article class="card accent-amber"><h3>Comment-first forced output</h3><p>There is no mandatory first-contact stage. Contribution, one question, review reply, or silent skip are explicit paths.</p></article>
    <article class="card accent-blue"><h3>Plausibility looked like evidence</h3><p>Technical claims must resolve to an immutable bundle tied to repository and thread state.</p></article>
    <article class="card accent-violet"><h3>The generator judged itself</h3><p>Deterministic reviewers and an optional advisory critic run outside the generation step.</p></article>
    <article class="card accent-green"><h3>Feedback did not safely update behavior</h3><p>Raw facts, versioned labels, replay, shadow, approval, canary, and rollback form the only learning route.</p></article>
    <article class="card accent-rose"><h3>Docs described different systems</h3><p>Architecture contract tests pin the real ARQ, Redis, SQLite, synchronous FastAPI runtime.</p></article>
  </div>
</section>

<section class="section" aria-labelledby="planes-title">
  <div class="section-head"><p class="eyebrow">Three-plane separation</p><h2 id="planes-title">No learning component can act on GitHub</h2><p>Capabilities are separated so a failure in one plane cannot silently become a public action.</p></div>
  <div class="plane-grid">
    <article class="plane"><h3>Contribution plane</h3><p>Reads repositories, prepares evidence, builds patches, and proposes work.</p><ul><li>Discovery and playbooks</li><li>Candidate selection</li><li>Evidence engine</li><li>Patch and validation</li><li>Action proposal</li></ul></article>
    <article class="plane control"><h3>Control plane</h3><p>Owns policy, approval, budget, kill switches, and the only external gateway.</p><ul><li>Policy registry</li><li>Independent review</li><li>Operator queue</li><li>Transactional outbox</li><li>Public Action Gateway</li></ul></article>
    <article class="plane learning"><h3>Learning plane</h3><p>Observes outcomes and produces candidate policies without write credentials.</p><ul><li>Immutable events</li><li>Versioned labels</li><li>Historical replay</li><li>Shadow and canary</li><li>Rollback controller</li></ul></article>
  </div>
</section>

<section class="section" aria-labelledby="paths-title">
  <div class="section-head"><p class="eyebrow">Decision model</p><h2 id="paths-title">Every issue ends in one of four paths</h2></div>
  <div class="decision-paths">
    <article class="decision contribute"><span class="badge green">CONTRIBUTE</span><h3>Verified fix path</h3><p>Prove the issue, build the smallest patch, run focused tests, then open a PR. Comment only when repo convention requires it.</p></article>
    <article class="decision ask"><span class="badge amber">ASK</span><h3>One question</h3><p>Only when one unresolved maintainer decision materially changes the solution. Manual approval during canary.</p></article>
    <article class="decision reply"><span class="badge blue">REPLY</span><h3>Review follow-through</h3><p>Answer an exact maintainer request with current evidence through the priority queue.</p></article>
    <article class="decision skip"><span class="badge rose">SKIP</span><h3>Silent stop</h3><p>Insufficient, duplicated, assigned, prohibited, stale, unsafe, or uncertain work produces no public action.</p></article>
  </div>
</section>

<section class="section" aria-labelledby="evidence-title">
  <div class="section-head"><p class="eyebrow">Evidence contract</p><h2 id="evidence-title">Claims bind to immutable proof</h2></div>
  <div class="grid grid-3">
    <article class="card"><p class="kicker">Source state</p><h3>What was inspected</h3><p>Upstream SHA, issue/thread snapshots, repository playbook version, paths, symbols, and source manifest.</p></article>
    <article class="card"><p class="kicker">Observed behavior</p><h3>What actually happened</h3><p>Exact command, exit code, bounded output digest, repeat count, baseline, patched validation, and flake status.</p></article>
    <article class="card"><p class="kicker">Patch identity</p><h3>What will be changed</h3><p>Diff hash, file list, LOC budget, validation summary, and a content hash over the complete bundle.</p></article>
  </div>
  <div class="callout warning" style="margin-top:16px"><strong>The model cannot set verified=true.</strong><p>Deterministic code derives verification from stored artifacts. Any SHA, thread, issue, or policy change invalidates the proposal.</p></div>
</section>

<section class="section" aria-labelledby="review-title">
  <div class="section-head"><p class="eyebrow">Independent self-review</p><h2 id="review-title">Hard reviewers can only be satisfied, never persuaded</h2><p>Each reviewer emits allow, human review, or block with versioned reason codes. Unknown required evidence fails closed.</p></div>
  <div class="review-grid">{reviewer_html}</div>
  <div class="callout" style="margin-top:16px"><strong>Aggregation rule</strong><p>Any hard block stops execution. Advisory critique can escalate a proposal, but can never relax a deterministic block.</p></div>
</section>

<section class="section" aria-labelledby="gateway-title">
  <div class="section-head"><p class="eyebrow">External mutation boundary</p><h2 id="gateway-title">One gateway, one receipt, no blind retries</h2></div>
  <div class="flow-panel"><div class="flow compact">
    <div class="flow-step"><span class="num">01</span><strong>Approved proposal</strong><small>Exact payload hash</small></div>
    <div class="flow-step gate"><span class="num">02</span><strong>Freshness recheck</strong><small>Issue, policy, SHA, thread</small></div>
    <div class="flow-step"><span class="num">03</span><strong>Outbox commit</strong><small>Durable intent before call</small></div>
    <div class="flow-step good"><span class="num">04</span><strong>Gateway write</strong><small>Stable idempotency key</small></div>
    <div class="flow-step"><span class="num">05</span><strong>GitHub reconcile</strong><small>Find external identity</small></div>
    <div class="flow-step learn"><span class="num">06</span><strong>Execution receipt</strong><small>Success, uncertain, or failed</small></div>
  </div></div>
</section>

<section class="section" aria-labelledby="learning-title">
  <div class="section-head"><p class="eyebrow">Guarded self-improvement</p><h2 id="learning-title">Learning is a release process, not a prompt edit</h2></div>
  <div class="loop">
    <div class="loop-step"><strong>Facts</strong><span>Raw GitHub and pipeline events</span></div>
    <div class="loop-step"><strong>Labels</strong><span>Versioned outcome taxonomy</span></div>
    <div class="loop-step"><strong>Candidate</strong><span>Bounded policy parameters</span></div>
    <div class="loop-step"><strong>Replay</strong><span>Full historical corpus</span></div>
    <div class="loop-step"><strong>Shadow</strong><span>Live decisions, zero writes</span></div>
    <div class="loop-step"><strong>Canary</strong><span>Human-approved action budget</span></div>
    <div class="loop-step active"><strong>Active</strong><span>Immutable approved version</span></div>
  </div>
  <div class="grid grid-2" style="margin-top:16px">
    <div class="callout"><strong>The learner may tune</strong><p>Selection thresholds, repo playbooks, ranking weights, question-versus-skip thresholds, soft style severity, and priority timing within fixed bounds.</p></div>
    <div class="callout danger"><strong>The learner may never tune</strong><p>Evidence rules, secrets, policy prohibitions, gateway enforcement, kill switches, approval, canary budgets, code, infrastructure, or deployment.</p></div>
  </div>
</section>

<section class="section" aria-labelledby="rollback-title">
  <div class="section-head"><p class="eyebrow">Automatic rollback</p><h2 id="rollback-title">One safety breach ends the canary</h2></div>
  <div class="grid grid-4">
    <article class="card accent-rose"><h3>Policy warning</h3><p>Maintainer objects to automation, spam, or repository contribution rules.</p></article>
    <article class="card accent-rose"><h3>Duplicate action</h3><p>A repeated comment, PR, reply, or branch write is detected.</p></article>
    <article class="card accent-rose"><h3>Unsupported claim</h3><p>Public text cannot be resolved to fresh deterministic evidence.</p></article>
    <article class="card accent-rose"><h3>Control breach</h3><p>Secret exposure, action-budget breach, or missing GitHub reconciliation.</p></article>
  </div>
</section>

<section class="section" aria-labelledby="runtime-title">
  <div class="section-head"><p class="eyebrow">Truthful runtime baseline</p><h2 id="runtime-title">Improve behavior before rewriting infrastructure</h2></div>
  <div class="table-wrap"><table><thead><tr><th>Layer</th><th>Accepted v1 runtime</th><th>Boundary</th></tr></thead><tbody>
    <tr><td>API</td><td>FastAPI + synchronous SQLAlchemy</td><td>Async only for SSE and ARQ entrypoints</td></tr>
    <tr><td>Queue</td><td>ARQ + Redis</td><td>Bounded development fallback only</td></tr>
    <tr><td>Database</td><td>SQLite WAL + Alembic</td><td>Single application writer/node</td></tr>
    <tr><td>GitHub</td><td><code>httpx</code> REST wrapper</td><td>Writes only through the gateway</td></tr>
    <tr><td>Code agent</td><td>Codex CLI subprocess</td><td>Single <code>CodexRunner</code> boundary</td></tr>
    <tr><td>Model routing</td><td>Spark for bounded routine work; stronger configured model for complexity</td><td>Evidence and validation never depend on model choice</td></tr>
    <tr><td>Frontend</td><td>Next.js + React + TypeScript</td><td>Read surface separated from authenticated control surface</td></tr>
  </tbody></table></div>
</section>

<section class="section"><div class="source-strip"><p><strong>Canonical source:</strong> complete technical contract and acceptance gates.</p><a href="../specs/08_self_improving_contribution_architecture.md">Open source Markdown</a></div></section>
"""


def milestones_body() -> str:
    milestones = (
        ("M0", "Truthful baseline and freeze", "Reconcile docs, inventory every GitHub write, pin active deployment/policy/corpus, keep first-contact writes disabled.", "Docs contract and current feedback tests pass; live state unchanged."),
        ("M1", "Evidence and action ledger", "Add immutable evidence, proposals, reviews, policies, public-action receipts, outbox, idempotency, and inspection APIs.", "No model boolean can create proof; stale evidence invalidates; duplicate delivery is safe."),
        ("M2", "Contribution-first pipeline", "Replace mandatory first contact with contribute, ask one question, review reply, or silent skip. Route all writes through the gateway.", "All four state paths pass; no public action without current evidence and policy."),
        ("M3", "Independent self-review", "Build deterministic reviewers, advisory style critic, decision aggregation, and an iPhone-ready operator approval queue.", "Hard blocks cannot be overridden; policy changes force re-review; approvals are audited."),
        ("M4", "Outcome and follow-through", "Store immutable GitHub facts, PR review/CI/merge outcomes, invitation SLA, and evidence-linked dashboard metrics.", "Dashboard reconciles with GitHub; every invitation has a response or escalation."),
        ("M5", "Offline learning and replay", "Freeze evaluation corpora, label outcomes, create bounded candidate policies, and compare candidate with active baseline.", "All known warnings blocked; zero unverified/duplicate actions; learner has no write capability."),
        ("M6", "Shadow, canary, rollback", "Complete a 48–72 hour local shadow soak, route bounded routine work to GPT-5.3-Codex-Spark when available, require human promotion, enforce public-action budgets, and automatically restore the last known-good policy.", "Injected breaches rollback and cancel queued candidate actions."),
        ("M7", "Controlled autonomy", "Increase one budget dimension at a time only after safe canary results and a successful rollback drill.", "Zero safety violations, proven PR follow-through, trusted reconciliation, global pause works."),
    )
    timeline = "".join(
        f'<article class="milestone"><div class="milestone-num">{code}</div><div class="milestone-body"><h3>{title}</h3><p>{description}</p><p class="exit"><strong>Exit:</strong> {exit_gate}</p></div></article>'
        for code, title, description, exit_gate in milestones
    )
    return f"""
<section class="hero">
  <div><p class="eyebrow">Implementation plan</p><h1>Eight gates to safe autonomy.</h1><p class="lede">Each milestone is a separate implementation PR. Public first-contact posting stays paused until shadow, canary, rollback, and reconciliation prove the system is safe.</p><div class="badge-row"><span class="badge blue">One milestone = one PR</span><span class="badge amber">Exit tests required</span><span class="badge rose">No public-repo dev tests</span></div></div>
  <div class="hero-aside"><div class="status-line"><span class="status-dot"></span><div><strong>M0 to M3 complete locally</strong><span>Fail-closed baseline, ledger, contribution paths, and independent review</span></div></div><div class="status-line"><span class="status-dot amber"></span><div><strong>M4 local soak</strong><span>Read-only outcome observer and follow-through passed regression validation; AWS remains unchanged</span></div></div></div>
</section>

<section class="section" aria-labelledby="map-title">
  <div class="section-head"><p class="eyebrow">Milestone map</p><h2 id="map-title">Do not skip the safety order</h2></div>
  <div class="flow-panel"><div class="flow">
    <div class="flow-step"><span class="num">M0</span><strong>Truth</strong><small>Runtime and write inventory</small></div>
    <div class="flow-step"><span class="num">M1</span><strong>Evidence</strong><small>Durable action ledger</small></div>
    <div class="flow-step"><span class="num">M2</span><strong>Contribute</strong><small>Four-path pipeline</small></div>
    <div class="flow-step gate"><span class="num">M3</span><strong>Review</strong><small>Independent decisions</small></div>
    <div class="flow-step"><span class="num">M4</span><strong>Observe</strong><small>Outcomes and follow-through</small></div>
    <div class="flow-step learn"><span class="num">M5</span><strong>Learn</strong><small>Offline replay</small></div>
    <div class="flow-step good"><span class="num">M6+</span><strong>Earn</strong><small>Shadow, canary, autonomy</small></div>
  </div></div>
</section>

<section class="section" aria-labelledby="timeline-title">
  <div class="section-head"><p class="eyebrow">Detailed delivery sequence</p><h2 id="timeline-title">Deliverable + test + exit gate</h2><p>A milestone is not complete because code exists. Its failure modes must be proven before the next capability is enabled.</p></div>
  <div class="timeline">{timeline}</div>
</section>

<section class="section" aria-labelledby="canary-title">
  <div class="section-head"><p class="eyebrow">Initial canary budget</p><h2 id="canary-title">Tiny by design</h2></div>
  <div class="metric-grid">
    <div class="metric blue"><strong>1</strong><span>sandbox repository first</span></div>
    <div class="metric amber"><strong>≤5</strong><span>approved upstream repositories</span></div>
    <div class="metric green"><strong>1</strong><span>maximum public action per repo</span></div>
    <div class="metric rose"><strong>0</strong><span>allowed safety violations</span></div>
  </div>
  <div class="callout warning" style="margin-top:16px"><strong>Every action is manually approved during the initial canary.</strong><p>No first-contact comment is permitted unless it is the explicit one-question path and the evidence/review contract passes.</p></div>
</section>

<section class="section" aria-labelledby="release-title">
  <div class="section-head"><p class="eyebrow">Immediate rollback triggers</p><h2 id="release-title">Stop first, investigate second</h2></div>
  <div class="grid grid-3">
    <article class="card accent-rose"><h3>Reputation or policy warning</h3><p>Pause the repository, restore the previous policy, and require human review.</p></article>
    <article class="card accent-rose"><h3>Duplicate or unsupported action</h3><p>Cancel pending writes and reconcile the exact GitHub resource before any retry.</p></article>
    <article class="card accent-rose"><h3>Secret, budget, or reconciliation breach</h3><p>Halt the canary and preserve evidence for the incident review.</p></article>
  </div>
</section>

<section class="section" aria-labelledby="tests-title">
  <div class="section-head"><p class="eyebrow">Validation suite</p><h2 id="tests-title">Every implementation PR proves the same baseline</h2></div>
  <div class="grid grid-2">
    <article class="card"><p class="kicker">Backend</p><h3>Correctness and contracts</h3><ul><li>Pytest with fail-fast and coverage</li><li>Ruff lint</li><li>Mypy service/type checks</li><li>Alembic migration upgrade</li><li>Failure injection for idempotency and rollback</li></ul></article>
    <article class="card"><p class="kicker">Frontend and E2E</p><h3>Operator safety</h3><ul><li>Web tests, typecheck, lint, and build</li><li>375px, 768px, desktop responsive QA</li><li>Evidence links and reconciled totals</li><li>External-action E2E only in sandbox repo</li><li>Global pause and rollback drill</li></ul></article>
  </div>
</section>

<section class="section"><div class="source-strip"><p><strong>Canonical source:</strong> full milestone deliverables, tests, and release gates.</p><a href="../checklists/self_improving_delivery_plan.md">Open source Markdown</a></div></section>
"""


def data_model_body() -> str:
    entities = (
        ("evidence_bundles", "Immutable repro, diagnosis, validation, diff, source, and content hashes.", "repo_id · issue_id · upstream_sha · reproduction · diagnosis · content_hash"),
        ("repo_playbook_versions", "Repository policy, commands, conventions, and voice facts tied to source state.", "repo_id · version · source_hash · hard_rules · voice_profile · status"),
        ("policy_versions", "Immutable bounded global policies with lineage, approval, and activation state.", "parent_id · policy_type · content_hash · parameters · status · approved_by"),
        ("action_proposals", "Exact intended external action or explicit silent skip.", "action_type · evidence_id · policy_id · payload_hash · risk_tier · status"),
        ("review_decisions", "Append-only reviewer verdict bound to proposal and evidence hashes.", "reviewer_type · version · verdict · reason_codes · is_hard_gate"),
        ("public_actions", "Transactional outbox and external execution receipt.", "proposal_id · idempotency_key · status · github_resource_id · reconciled_at"),
        ("pipeline_runs", "Local run state plus the selected contribution path and redacted reason.", "kind · decision_path · decision_reason · decision_context · status"),
        ("observed_events", "Deduplicated raw GitHub and pipeline facts with current/history semantics.", "source · event_type · external_id · payload_hash · occurred_at · is_current"),
        ("outcome_labels", "Versioned interpretation with confidence and human override history.", "event_id · taxonomy_version · classifier_version · label · human_override"),
        ("evaluation_corpora", "Frozen input set for reproducible baseline-versus-candidate evaluation.", "included_ids · filters · sampling_rules · split · content_hash"),
        ("evaluation_runs", "Candidate replay result, denominators, safety violations, and decision.", "candidate_policy · baseline_policy · corpus_hash · metrics · result"),
        ("canary_runs", "Immutable budgets, live counters, status, and rollback audit.", "policy_id · repo_budget · action_budget · warnings · violations · rollback_reason"),
    )
    entity_html = "".join(
        f'<article class="entity"><code>{name}</code><p>{description}</p><div class="fields">{fields}</div></article>'
        for name, description, fields in entities
    )
    return f"""
<section class="hero">
  <div><p class="eyebrow">Canonical data model</p><h1>Store facts once.<br>Derive decisions safely.</h1><p class="lede">Evidence, proposals, reviews, actions, observations, labels, evaluations, and policy versions remain distinct so learning never rewrites history.</p><div class="badge-row"><span class="badge blue">Append-only evidence</span><span class="badge green">Idempotent actions</span><span class="badge amber">Versioned labels</span><span class="badge rose">Immutable rollback history</span></div></div>
  <div class="hero-aside"><div class="status-line"><span class="status-dot"></span><div><strong>M1 to M4 migrations implemented</strong><span>Ledger, contribution decisions, policy-bound reviews, local audits, and immutable outcome facts through Alembic 0011</span></div></div><div class="status-line"><span class="status-dot amber"></span><div><strong>Execution remains disabled</strong><span>Public actions are non-executing local intent records</span></div></div></div>
</section>

<section class="section" aria-labelledby="domains-title">
  <div class="section-head"><p class="eyebrow">Current foundation</p><h2 id="domains-title">Existing domains remain the source context</h2></div>
  <div class="grid grid-4">
    <article class="card"><p class="kicker">Repository</p><h3>Identity and understanding</h3><p>Two URLs, health, profile, scan, PR patterns, playbook input.</p></article>
    <article class="card"><p class="kicker">Issue and fix</p><h3>Candidate and patch</h3><p>Issue lifecycle, fix plans, patches, validation results.</p></article>
    <article class="card"><p class="kicker">Engagement</p><h3>Comments and replies</h3><p>Outbound comments, investigations, reply facts, snapshots.</p></article>
    <article class="card"><p class="kicker">Operations</p><h3>Runs and outcomes</h3><p>Pipeline state, logs, PR traction, and repository strategy.</p></article>
  </div>
</section>

<section class="section" aria-labelledby="lineage-title">
  <div class="section-head"><p class="eyebrow">Data lineage</p><h2 id="lineage-title">A decision can always be traced backwards</h2><p>The chain separates facts from interpretation and interpretation from permission.</p></div>
  <div class="flow-panel"><div class="flow">
    <div class="flow-step"><span class="num">01</span><strong>Evidence bundle</strong><small>What was observed locally</small></div>
    <div class="flow-step"><span class="num">02</span><strong>Proposal</strong><small>Exact intended action</small></div>
    <div class="flow-step gate"><span class="num">03</span><strong>Reviews</strong><small>Versioned verdicts and hashes</small></div>
    <div class="flow-step good"><span class="num">04</span><strong>Public action</strong><small>Outbox and GitHub receipt</small></div>
    <div class="flow-step"><span class="num">05</span><strong>Observed event</strong><small>Immutable external fact</small></div>
    <div class="flow-step learn"><span class="num">06</span><strong>Outcome label</strong><small>Versioned interpretation</small></div>
    <div class="flow-step"><span class="num">07</span><strong>Evaluation</strong><small>Candidate versus baseline</small></div>
  </div><p class="flow-note"><strong>Policy versions</strong> authorize proposals and canaries but never rewrite evidence, events, labels, or execution receipts.</p></div>
</section>

<section class="section" aria-labelledby="entities-title">
  <div class="section-head"><p class="eyebrow">Durable records</p><h2 id="entities-title">Six implemented now, five gated behind later milestones</h2></div>
  <div class="entity-grid">{entity_html}</div>
</section>

<section class="section" aria-labelledby="relations-title">
  <div class="section-head"><p class="eyebrow">Relationship model</p><h2 id="relations-title">Core ownership and cardinality</h2></div>
  <div class="table-wrap"><table><thead><tr><th>Parent</th><th>Child</th><th>Relationship</th><th>Safety reason</th></tr></thead><tbody>
    <tr><td>Repository / Issue</td><td>Evidence bundles</td><td>One to many</td><td>Every attempt remains immutable and attributable.</td></tr>
    <tr><td>Evidence bundle</td><td>Action proposals</td><td>One to many</td><td>Different safe actions can reference the same proof.</td></tr>
    <tr><td>Action proposal</td><td>Review decisions</td><td>One to many</td><td>Independent reviewer history is append-only.</td></tr>
    <tr><td>Action proposal</td><td>Public action</td><td>Zero or one executable receipt</td><td>Blocked/skipped proposals never produce writes.</td></tr>
    <tr><td>Public action / GitHub</td><td>Observed events</td><td>One to many</td><td>External effects and later feedback remain facts.</td></tr>
    <tr><td>Observed event</td><td>Outcome labels</td><td>One to many versions</td><td>Reclassification never edits the raw event.</td></tr>
    <tr><td>Evaluation corpus</td><td>Evaluation runs</td><td>One to many</td><td>Candidate comparisons are reproducible.</td></tr>
    <tr><td>Policy version</td><td>Canary runs</td><td>One to many</td><td>Each promotion attempt retains budget and rollback evidence.</td></tr>
  </tbody></table></div>
</section>

<section class="section" aria-labelledby="invariants-title">
  <div class="section-head"><p class="eyebrow">Cross-table invariants</p><h2 id="invariants-title">Database rules enforce the architecture</h2></div>
  <div class="grid grid-2">
    <article class="card accent-blue"><h3>Before execution</h3><ul><li>Allowed proposal</li><li>Current evidence and policy</li><li>Complete hard-gate reviews</li><li>Matching payload/evidence hashes</li><li>Unique idempotency key</li></ul></article>
    <article class="card accent-rose"><h3>Never permitted</h3><ul><li>Rolled-back policy authorizes a new action</li><li>Review hash differs from execution payload</li><li>Raw event rewritten for a later label</li><li>Human override erases classifier output</li><li>Learning table contains credentials</li></ul></article>
  </div>
</section>

<section class="section" aria-labelledby="indexes-title">
  <div class="section-head"><p class="eyebrow">Operational indexes</p><h2 id="indexes-title">Fast queues, audits, and rollback</h2></div>
  <div class="grid grid-3">
    <article class="card"><h3>Operator queue</h3><p><code>proposals(status, risk_tier, created_at)</code><br><code>reviews(proposal_id, reviewer_type)</code></p></article>
    <article class="card"><h3>Execution and recovery</h3><p><code>public_actions(idempotency_key UNIQUE)</code><br><code>public_actions(status, requested_at)</code></p></article>
    <article class="card"><h3>Learning and policy</h3><p><code>events(repo_id, occurred_at)</code><br><code>labels(label, version)</code><br><code>policies(type, status)</code></p></article>
  </div>
</section>

<section class="section"><div class="source-strip"><p><strong>Canonical source:</strong> current domains, target records, fields, relationships, and invariants.</p><a href="../data/DATA_MODEL.md">Open source Markdown</a></div></section>
"""


def build() -> tuple[Path, ...]:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    pages = {
        "index.html": page(
            title="Mergepath Architecture Pack",
            description="Visual overview of the guarded self-improving Mergepath architecture.",
            active="index",
            body=index_body(),
        ),
        "architecture.html": page(
            title="Mergepath System Architecture",
            description="Contribution, self-review, public action, learning, and rollback architecture.",
            active="architecture",
            body=architecture_body(),
        ),
        "milestones.html": page(
            title="Mergepath Delivery Milestones",
            description="Eight milestone implementation plan for safe Mergepath autonomy.",
            active="milestones",
            body=milestones_body(),
        ),
        "data-model.html": page(
            title="Mergepath Canonical Data Model",
            description="Visual data model for evidence, review, action, observation, and learning.",
            active="data",
            body=data_model_body(),
        ),
    }
    written: list[Path] = []
    for filename, document in pages.items():
        target = OUTPUT / filename
        target.write_text(document, encoding="utf-8")
        written.append(target)
    return tuple(written)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for output_path in build():
        LOGGER.info("generated %s", output_path)
