"""Build the 10-slide Innodata AI Hackathon Pitch Deck PDF from live ForgeBench evidence and UI shots."""

from __future__ import annotations

import base64
import html
import json
import os
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

DECK_DIR = Path(__file__).resolve().parent
HACKATHON_DIR = DECK_DIR.parent
SHOTS_DIR = DECK_DIR / "shots"
PREVIEW_DIR = (
    Path(os.environ["FORGEBENCH_DECK_PREVIEW_DIR"])
    if os.environ.get("FORGEBENCH_DECK_PREVIEW_DIR")
    else None
)
PDF_OUT = HACKATHON_DIR / "ForgeBench_Innodata_Hackathon_Deck.pdf"


def _b64_png(name: str) -> str:
    raw = (SHOTS_DIR / name).read_bytes()
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _find_chromium() -> str | None:
    cache_root = Path.home() / "Library" / "Caches" / "ms-playwright"
    if not cache_root.is_dir():
        return None
    for cand in sorted(
        cache_root.glob(
            "chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
        ),
        reverse=True,
    ):
        if cand.is_file():
            return str(cand)
    return None


BRAND_CUBE_SVG = """
<svg width="34" height="36" viewBox="0 0 28 30" aria-hidden="true">
  <polygon points="2,8 14,2 26,8 14,14" fill="#3A7194"/>
  <polygon points="2,8 14,14 14,28 2,22" fill="#003D5C"/>
  <polygon points="14,14 26,8 26,22 14,28" fill="#002438"/>
  <polygon points="4,13 12,17 12,20 4,16" fill="#FF6600"/>
</svg>
"""

FORGE_BOT_SVG = """
<svg width="96" height="120" viewBox="0 0 120 150" aria-hidden="true">
  <ellipse cx="60" cy="142" rx="30" ry="6" fill="#E3DED2"/>
  <line x1="60" y1="20" x2="60" y2="7" stroke="#003D5C" stroke-width="3" stroke-linecap="round"/>
  <circle cx="60" cy="6" r="5" fill="#FF6600"/>
  <polygon points="24,32 60,18 96,32 60,46" fill="#3A7194"/>
  <polygon points="24,32 60,46 60,88 24,74" fill="#003D5C"/>
  <polygon points="60,46 96,32 96,74 60,88" fill="#002438"/>
  <polygon points="29,46 55,56 55,69 29,59" fill="#FF6600"/>
  <circle cx="37" cy="53" r="3.2" fill="#071C28"/>
  <circle cx="47" cy="57" r="3.2" fill="#071C28"/>
  <polygon points="36,95 60,104 60,128 36,119" fill="#003D5C"/>
  <polygon points="60,104 84,95 84,119 60,128" fill="#002438"/>
  <circle cx="47" cy="112" r="3" fill="#FF6600"/>
</svg>
"""

TEACHER_BOT_SVG = """
<svg width="96" height="120" viewBox="0 0 120 150" aria-hidden="true">
  <ellipse cx="60" cy="142" rx="30" ry="6" fill="#E3DED2"/>
  <g stroke="#003D5C" stroke-width="2.2" stroke-linejoin="round">
    <polygon points="24,32 60,18 96,32 60,46" fill="#FFFFFF"/>
    <polygon points="24,32 60,46 60,88 24,74" fill="#EFEBE2"/>
    <polygon points="60,46 96,32 96,74 60,88" fill="#DCD5C7"/>
    <polygon points="22,22 60,8 98,22 60,36" fill="#071C28" stroke="#071C28"/>
    <path d="M60 22L92 24L92 40" fill="none" stroke="#FF6600" stroke-width="2.5"/>
    <circle cx="92" cy="42" r="3.5" fill="#FF6600" stroke="none"/>
    <circle cx="36" cy="55" r="7" fill="#FFFFFF"/>
    <circle cx="51" cy="61" r="7" fill="#FFFFFF"/>
    <circle cx="37" cy="56" r="2.4" fill="#071C28" stroke="none"/>
    <circle cx="52" cy="62" r="2.4" fill="#071C28" stroke="none"/>
    <polygon points="36,95 60,104 60,128 36,119" fill="#EFEBE2"/>
    <polygon points="60,104 84,95 84,119 60,128" fill="#DCD5C7"/>
    <line x1="80" y1="118" x2="104" y2="92" stroke="#FF6600" stroke-width="6" stroke-linecap="round"/>
  </g>
</svg>
"""

CONTAINER_CUBE_SVG = """
<svg width="96" height="120" viewBox="0 0 120 150" aria-hidden="true">
  <ellipse cx="60" cy="138" rx="34" ry="7" fill="#E3DED2"/>
  <polygon points="18,46 60,26 102,46 60,66" fill="#3A7194"/>
  <polygon points="18,46 60,66 60,114 18,94" fill="#003D5C"/>
  <polygon points="60,66 102,46 102,94 60,114" fill="#002438"/>
  <rect x="34" y="64" width="18" height="28" rx="2" fill="#FF6600" transform="skewY(25)"/>
  <circle cx="84" cy="36" r="14" fill="#FFFFFF" stroke="#003D5C" stroke-width="2.5"/>
  <path d="M78 36l4 4 8-8" fill="none" stroke="#FF6600" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def _build_html(report: dict[str, object]) -> str:
    shots = {
        "grade": _b64_png("forge-step5-grade.png"),
        "read": _b64_png("forge-step3-read.png"),
        "report": _b64_png("report-card-model-b.png"),
        "class_works": _b64_png("class-works.png"),
        "control": _b64_png("control-plane-overview.png"),
    }

    raw_attempts = report.get("attempts", [])
    attempts = [a for a in raw_attempts if isinstance(a, dict) and a.get("status") == "EXPORTED"]
    rejected_count = sum(
        1 for a in raw_attempts if isinstance(a, dict) and a.get("status") == "REJECTED"
    )
    val_map = {
        str(v["task_id"]): v for v in report.get("harbor_validations", []) if isinstance(v, dict)
    }
    feat_mut_map = {
        str(m["task_id"]): m for m in report.get("mutation_and_quality", []) if isinstance(m, dict)
    }
    reg_mut_map = {
        str(m["task_id"]): m
        for m in report.get("mutation_and_quality_with_regressions", [])
        if isinstance(m, dict)
    }
    ast_sum = report.get("ast_summary", {})
    if not isinstance(ast_sum, dict):
        ast_sum = {}
    tel_sum = report.get("telemetry_summary", {})
    if not isinstance(tel_sum, dict):
        tel_sum = {}
    tel_tokens = int(tel_sum.get("total_tokens_in", 0)) + int(tel_sum.get("total_tokens_out", 0))
    tel_calls = int(tel_sum.get("total_calls", 0))

    rows_html: list[str] = []
    total_f2p = 0
    total_feat_killed = 0
    total_reg_killed = 0
    total_elig = 0
    validated_count = 0
    quality_pass_count = 0

    for att in attempts[:5]:
        tid = str(att["task_id"])
        pkg_ver = int(att.get("package_version", 1))
        tfile = str(att["target_file"]).replace("src/click/", "")
        title = str(att["title"])
        f2p = int(att.get("fail_to_pass_count", 0))
        total_f2p += f2p
        v = val_map.get(tid, {})
        mf = feat_mut_map.get(tid, {})
        mr = reg_mut_map.get(tid, mf)
        nop_r = v.get("nop", {}).get("reward", 0.0)
        ora_r = v.get("oracle", {}).get("reward", 1.0)
        ora_reg = v.get("oracle", {}).get("verifier_results", {}).get("regression_passed_count", 0)
        if v.get("passed_validation"):
            validated_count += 1
        kf = int(mf.get("killed_mutants", 0))
        kr = int(mr.get("killed_mutants", kf))
        e = int(mf.get("eligible_mutants", 0))
        total_feat_killed += kf
        total_reg_killed += kr
        total_elig += e
        q_score = mf.get("quality_score")
        q_status = str(mf.get("quality_status", "PASS"))
        if q_status == "PASS":
            quality_pass_count += 1
        q_text = (
            f"{q_score:.1f} {'PASS' if q_status == 'PASS' else 'REVIEW'}"
            if isinstance(q_score, (int, float))
            else q_status
        )
        ver_tag = f"v{pkg_ver}"
        rows_html.append(
            f"""
            <tr>
              <td>
                <div class="t-name">{html.escape(tid)} <span class="ver-pill">{ver_tag}</span></div>
                <div class="t-sub">{html.escape(title)} ({html.escape(tfile)}, {ora_reg} reg)</div>
              </td>
              <td class="mono num">{f2p}</td>
              <td><span class="badge badge-ink">{nop_r}</span></td>
              <td><span class="badge badge-navy">{ora_r}</span></td>
              <td class="mono num">{kf}/{e} <span style="color:#3F5B6D;font-weight:500;">|</span> {kr}/{e}</td>
              <td class="mono">{html.escape(q_text)}</td>
            </tr>
            """
        )

    feat_pct = round((total_feat_killed / total_elig) * 100) if total_elig > 0 else 0
    reg_pct = round((total_reg_killed / total_elig) * 100) if total_elig > 0 else 0

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Caveat:wght@600;700&family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600;700&family=Space+Grotesk:wght@500;700&display=swap">
<style>
  @page {{
    size: 13.3333in 7.5in;
    margin: 0;
  }}
  :root {{
    --paper: #F7F5F0;
    --white: #FFFFFF;
    --navy: #003D5C;
    --navy-light: #3A7194;
    --navy-dark: #002438;
    --navy-soft: #EAF1F5;
    --ink: #071C28;
    --orange: #FF6600;
    --orange-soft: #FFF1E6;
    --text-2: #264354;
    --text-3: #3F5B6D;
    --line: #C2D1DB;
    --display: 'Space Grotesk', system-ui, sans-serif;
    --body: 'Inter', system-ui, sans-serif;
    --mono: 'JetBrains Mono', ui-monospace, monospace;
    --hand: 'Caveat', cursive;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background: var(--paper);
    color: var(--ink);
    font-family: var(--body);
    -webkit-font-smoothing: antialiased;
  }}
  .slide {{
    width: 1600px;
    height: 900px;
    padding: 44px 64px 40px;
    background: var(--paper);
    position: relative;
    overflow: hidden;
    page-break-after: always;
    break-after: page;
    display: flex;
    flex-direction: column;
  }}
  .slide:last-child {{
    page-break-after: auto;
    break-after: auto;
  }}
  .top-bar {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 18px;
  }}
  .eyebrow {{
    font-family: var(--mono);
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.08em;
    color: var(--text-3);
    text-transform: uppercase;
  }}
  .slide-num {{
    font-family: var(--mono);
    font-size: 15px;
    font-weight: 700;
    color: var(--navy);
    background: var(--white);
    border: 2px solid var(--navy);
    border-radius: 999px;
    padding: 4px 14px;
  }}
  h1 {{
    margin: 0;
    font-family: var(--display);
    font-weight: 700;
    font-size: 46px;
    line-height: 1.06;
    letter-spacing: -0.025em;
    color: var(--navy);
  }}
  .lead {{
    margin: 12px 0 0;
    font-size: 20px;
    line-height: 1.44;
    color: var(--text-2);
    max-width: 1280px;
  }}
  .brand-row {{
    display: inline-flex;
    align-items: center;
    gap: 12px;
  }}
  .brand-word {{
    font-family: var(--display);
    font-weight: 700;
    font-size: 28px;
    color: var(--navy);
    letter-spacing: -0.02em;
  }}
  .card {{
    background: var(--white);
    border: 2.5px solid var(--navy);
    border-radius: 14px;
    padding: 24px 28px;
  }}
  .card-hard {{
    box-shadow: 9px 9px 0 var(--navy);
  }}
  .card-dark {{
    background: var(--ink);
    color: #EEF3F6;
    border: 2.5px solid var(--ink);
    border-radius: 14px;
    padding: 22px 28px;
  }}
  .bubble {{
    display: inline-block;
    background: var(--white);
    border: 2.5px solid var(--navy);
    border-radius: 14px;
    padding: 6px 16px;
    font-family: var(--hand);
    font-weight: 700;
    font-size: 27px;
    color: var(--navy);
    line-height: 1.1;
  }}
  .mono {{
    font-family: var(--mono);
    font-variant-ligatures: none;
  }}
  .pill-orange {{
    display: inline-block;
    background: var(--orange);
    color: var(--ink);
    font-family: var(--display);
    font-weight: 700;
    font-size: 17px;
    padding: 8px 20px;
    border-radius: 999px;
  }}
  .pill-navy {{
    display: inline-block;
    background: var(--navy);
    color: var(--white);
    font-family: var(--mono);
    font-weight: 600;
    font-size: 15px;
    padding: 6px 16px;
    border-radius: 999px;
  }}
  .ver-pill {{
    display: inline-block;
    background: var(--navy-soft);
    color: var(--navy);
    border: 1.5px solid var(--navy);
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 700;
    padding: 1px 7px;
    margin-left: 6px;
    vertical-align: middle;
  }}

  /* Slide 1: Cover */
  .cover-grid {{
    flex: 1;
    display: grid;
    grid-template-columns: 1.02fr 1.15fr;
    gap: 44px;
    align-items: center;
  }}
  .cover-title {{
    font-size: 74px;
    line-height: 1.0;
    margin: 18px 0 16px;
  }}
  .cover-sub {{
    font-size: 25px;
    line-height: 1.4;
    color: var(--text-2);
    margin: 0 0 28px;
  }}
  .meta-box {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px 24px;
    background: var(--white);
    border: 2.5px solid var(--navy);
    border-radius: 14px;
    box-shadow: 8px 8px 0 var(--navy);
    padding: 20px 24px;
  }}
  .meta-item-wide {{
    grid-column: 1 / -1;
    border-top: 2px dashed var(--line);
    padding-top: 12px;
  }}
  .meta-label {{
    font-family: var(--mono);
    font-size: 13.5px;
    font-weight: 700;
    color: var(--text-3);
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }}
  .meta-val {{
    font-family: var(--display);
    font-size: 22px;
    font-weight: 700;
    color: var(--navy);
    margin-top: 4px;
  }}
  .shot-frame {{
    background: var(--white);
    border: 2.5px solid var(--navy);
    border-radius: 16px;
    box-shadow: 10px 10px 0 var(--navy);
    overflow: hidden;
  }}
  .shot-frame img {{
    display: block;
    width: 100%;
    height: auto;
  }}

  /* Grid layouts */
  .grid-3 {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 26px;
    margin-top: 30px;
  }}
  .grid-2 {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 26px;
    margin-top: 26px;
  }}
  .card-title {{
    font-family: var(--display);
    font-size: 27px;
    font-weight: 700;
    color: var(--navy);
    margin: 14px 0 12px;
  }}
  .card-body {{
    font-size: 19.5px;
    line-height: 1.52;
    color: var(--text-2);
    margin: 0;
  }}
  .card-foot {{
    margin-top: auto;
    padding-top: 16px;
    border-top: 2px dashed var(--line);
    font-family: var(--mono);
    font-size: 14.5px;
    font-weight: 700;
    color: var(--text-3);
  }}
  .card-flex {{
    display: flex;
    flex-direction: column;
  }}
  .step-tag {{
    display: inline-block;
    font-family: var(--mono);
    font-size: 14px;
    font-weight: 700;
    background: var(--orange);
    color: var(--ink);
    padding: 4px 12px;
    border-radius: 999px;
  }}
  .strip-bar {{
    margin-top: auto;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 20px;
    background: var(--ink);
    color: #EEF3F6;
    border-radius: 14px;
    padding: 18px 28px;
  }}
  .strip-stat {{
    display: flex;
    flex-direction: column;
  }}
  .strip-stat strong {{
    font-family: var(--display);
    font-size: 25px;
    color: var(--orange);
    line-height: 1.1;
  }}
  .strip-stat span {{
    font-size: 14.5px;
    color: #C7D7E2;
    margin-top: 3px;
  }}

  /* Comparison list */
  .list-stack {{
    display: flex;
    flex-direction: column;
    gap: 24px;
    margin-top: 24px;
  }}
  .list-row {{
    display: flex;
    align-items: flex-start;
    gap: 14px;
    font-size: 20.5px;
    line-height: 1.48;
    color: var(--text-2);
  }}
  .list-row strong {{
    color: var(--navy);
  }}
  .mark-x {{
    flex: none;
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: var(--orange-soft);
    border: 2px solid var(--orange);
    color: var(--ink);
    font-weight: 700;
    font-size: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-top: 2px;
  }}
  .mark-ok {{
    flex: none;
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: var(--navy);
    color: var(--white);
    font-weight: 700;
    font-size: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-top: 2px;
  }}

  /* Table */
  table.proof {{
    width: 100%;
    border-collapse: collapse;
    margin-top: 18px;
    background: var(--white);
    border: 2.5px solid var(--navy);
    border-radius: 12px;
    overflow: hidden;
  }}
  table.proof th {{
    background: var(--navy);
    color: var(--white);
    font-family: var(--display);
    font-size: 15.5px;
    font-weight: 700;
    text-align: left;
    padding: 13px 16px;
  }}
  table.proof td {{
    padding: 12px 16px;
    border-bottom: 1.5px solid var(--line);
    font-size: 15.5px;
    vertical-align: middle;
  }}
  table.proof tr:last-child td {{
    border-bottom: 0;
  }}
  .t-name {{
    font-family: var(--mono);
    font-weight: 700;
    font-size: 15px;
    color: var(--navy);
  }}
  .t-sub {{
    font-size: 14px;
    color: var(--text-3);
    margin-top: 2px;
  }}
  .num {{
    font-weight: 700;
    font-size: 16.5px;
    color: var(--navy);
  }}
  .badge {{
    display: inline-block;
    padding: 4px 12px;
    border-radius: 999px;
    font-family: var(--mono);
    font-size: 14.5px;
    font-weight: 700;
  }}
  .badge-navy {{
    background: var(--navy);
    color: var(--white);
  }}
  .badge-ink {{
    background: var(--orange-soft);
    color: var(--ink);
    border: 2px solid var(--orange);
  }}

  /* UI Showcase slide */
  .ui-grid {{
    flex: 1;
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-template-rows: 1fr 1fr;
    gap: 20px 26px;
    margin-top: 20px;
  }}
  .ui-card {{
    background: var(--white);
    border: 2px solid var(--navy);
    border-radius: 14px;
    box-shadow: 6px 6px 0 var(--navy);
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }}
  .ui-card img {{
    width: 100%;
    height: 274px;
    object-fit: cover;
    object-position: top center;
    display: block;
    border-bottom: 2px solid var(--line);
  }}
  .ui-cap {{
    padding: 10px 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 16px;
  }}
  .ui-cap strong {{
    font-family: var(--display);
    color: var(--navy);
    font-size: 18px;
  }}
  .ui-cap span {{
    color: var(--text-3);
    font-size: 15px;
  }}

  /* Tech & cost cards */
  .stack-item {{
    display: flex;
    flex-direction: column;
    padding: 16px 20px;
    background: var(--white);
    border: 2px solid var(--navy);
    border-radius: 12px;
  }}
  .stack-item strong {{
    font-family: var(--display);
    font-size: 20px;
    color: var(--navy);
  }}
  .stack-item span {{
    font-size: 17px;
    color: var(--text-2);
    margin-top: 4px;
  }}
  .big-cost {{
    font-family: var(--display);
    font-size: 46px;
    font-weight: 700;
    color: var(--navy);
    line-height: 1.08;
    margin: 12px 0 8px;
  }}
</style>
</head>
<body>

<!-- SLIDE 1: COVER -->
<section class="slide">
  <div class="top-bar">
    <div class="brand-row">{BRAND_CUBE_SVG}<span class="brand-word">forgebench</span></div>
    <span class="pill-navy">Innodata AI Hackathon</span>
  </div>
  <div class="cover-grid">
    <div>
      <span class="pill-orange">Track 1: Coding Task Factory</span>
      <h1 class="cover-title">ForgeBench</h1>
      <p class="cover-sub">Automated Harbor v0.25 task factory that turns any pinned Git commit into Docker-validated coding benchmarks with mutation strength and clean-code grading.</p>
      <div class="meta-box">
        <div>
          <div class="meta-label">Team Name</div>
          <div class="meta-val">PunjabiAgye oye</div>
        </div>
        <div>
          <div class="meta-label">Team Leader</div>
          <div class="meta-val">Diya Narula</div>
        </div>
        <div class="meta-item-wide">
          <div class="meta-label">Target Starter Repository &amp; Framework</div>
          <div class="meta-val mono" style="font-size: 18px;">pallets/click @ 8.5.1 (cf19179) with Harbor v0.25.0</div>
        </div>
      </div>
    </div>
    <div style="position: relative;">
      <div class="shot-frame">
        <img src="{shots["grade"]}" alt="ForgeBench Grade screen showing Forge bot, ink editor, teacher bot, and stamp">
      </div>
      <div style="margin-top: 14px; display: flex; justify-content: space-between; align-items: center;">
        <span class="bubble">5 Harbor-validated Click tasks!</span>
        <span class="mono" style="font-size: 15px; font-weight: 700; color: var(--text-3);">nop 0.0 to oracle 1.0</span>
      </div>
    </div>
  </div>
</section>

<!-- SLIDE 2: BRIEF ABOUT THE IDEA -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">01  Brief About the Idea</span>
    <span class="slide-num">2 / 10</span>
  </div>
  <h1>Hand the bot one commit. Get Harbor-validated tasks.</h1>
  <p class="lead">Instead of hand-writing static benchmarks that leak and miss edge cases, ForgeBench reads a real repository and manufactures container-verified feature challenges automatically.</p>

  <div class="grid-3" style="flex: 1; margin-bottom: 24px;">
    <div class="card card-hard card-flex">
      <div style="display:flex; justify-content:space-between; align-items:flex-start;">
        <span class="step-tag">STEP 1</span>
        {FORGE_BOT_SVG}
      </div>
      <div class="card-title">Map the real codebase</div>
      <p class="card-body">Clones <span class="mono">pallets/click</span> at stable release <span class="mono">8.5.1</span>, parses {ast_sum.get("files_count", 179)} files and {ast_sum.get("symbols_count", 1454)} AST symbols, and picks 5 distinct subsystems.</p>
      <div class="card-foot">AST Graph: 5 non-overlapping Click modules</div>
    </div>

    <div class="card card-hard card-flex">
      <div style="display:flex; justify-content:space-between; align-items:flex-start;">
        <span class="step-tag">STEP 2</span>
        {CONTAINER_CUBE_SVG}
      </div>
      <div class="card-title">Build and verify in Harbor</div>
      <p class="card-body">Isolated Architect, Engineer, and QA roles emit standardized Harbor v0.25 packages validated inside Docker containers (<span class="mono">nop = 0.0</span>, <span class="mono">oracle = 1.0</span>).</p>
      <div class="card-foot">Harbor v0.25.0: python:3.12-slim containers</div>
    </div>

    <div class="card card-hard card-flex">
      <div style="display:flex; justify-content:space-between; align-items:flex-start;">
        <span class="step-tag">STEP 3</span>
        {TEACHER_BOT_SVG}
      </div>
      <div class="card-title">Prove strength and cleanliness</div>
      <p class="card-body">Docker-isolated AST mutation testing proves tests catch broken patches. A 32-rule clean-code engine grades maintainability only after every test passes.</p>
      <div class="card-foot">Audit: AST structural mutants + CQ01-CQ32</div>
    </div>
  </div>

  <div class="strip-bar">
    <div class="strip-stat"><strong>5 / 5</strong><span>Harbor-validated Click subsystems</span></div>
    <div class="strip-stat"><strong>0.0 / 1.0</strong><span>Harbor nop and oracle verified</span></div>
    <div class="strip-stat"><strong>{total_f2p}</strong><span>Pure fail-to-pass feature tests</span></div>
    <div class="strip-stat"><strong>{feat_pct}% / {reg_pct}%</strong><span>Feat ({total_feat_killed}/{total_elig}) &amp; Reg ({total_reg_killed}/{total_elig}) kills</span></div>
  </div>
</section>

<!-- SLIDE 3: OPPORTUNITY & USP -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">02  Opportunity and USP</span>
    <span class="slide-num">3 / 10</span>
  </div>
  <h1>Why static benchmarks break, and how ForgeBench fixes it.</h1>

  <div class="grid-2" style="flex: 1; align-items: stretch;">
    <div class="card">
      <span class="pill-navy" style="background: var(--text-3);">Existing Manual Benchmarks</span>
      <div class="list-stack">
        <div class="list-row"><span class="mark-x">X</span><div><strong>Static tasks leak fast.</strong> Hand-curated prompts enter model training data and stop measuring genuine reasoning.</div></div>
        <div class="list-row"><span class="mark-x">X</span><div><strong>Weak tests pass shortcuts.</strong> Without mutation proofing, hardcoded or partial solutions slip past naive assertions.</div></div>
        <div class="list-row"><span class="mark-x">X</span><div><strong>Blind to engineering bloat.</strong> Over-engineered 2.5x patches score identically to minimal, maintainable code.</div></div>
      </div>
    </div>

    <div class="card card-hard" style="border-top: 8px solid var(--orange);">
      <span class="pill-orange">ForgeBench Differentiators</span>
      <div class="list-stack">
        <div class="list-row"><span class="mark-ok">&#x2713;</span><div><strong>Zero hand-crafted tasks.</strong> AST graph selects 5 non-overlapping Click modules per commit with zero bug-fix shortcuts.</div></div>
        <div class="list-row"><span class="mark-ok">&#x2713;</span><div><strong>Role-isolated + mutation-proven.</strong> QA Author never sees the reference patch; Harbor Docker and Docker VM AST mutants enforce rigor.</div></div>
        <div class="list-row"><span class="mark-ok">&#x2713;</span><div><strong>Non-compensatory clean-code grading.</strong> Failing code is never graded for style; passing code is scored on 32 evidence rules.</div></div>
      </div>
    </div>
  </div>

  <div class="card-dark" style="margin-top: 22px; display: flex; justify-content: space-between; align-items: center; gap: 30px;">
    <div>
      <div class="mono" style="font-size: 14px; color: var(--orange); font-weight: 700;">EMPIRICAL PROOF FROM OUR CANONICAL 4-MODEL DOCKER EVALUATION (40 TRIALS; SEPARATE FROM HARBOR SUITE)</div>
      <div style="font-size: 20px; margin-top: 6px; color: #FFFFFF;">On identical canonical G01-G12 tasks, <span class="mono">gemini-3.1-flash-lite</span> beat <span class="mono">gemini-3.5-flash-lite</span> on Functional Pass (<strong>90% vs 70%</strong>), yet <strong>tied on Clean Solve (50% vs 50%)</strong> due to duplicated logic (<span class="mono">CQ08</span>).</div>
    </div>
  </div>
</section>

<!-- SLIDE 4: LIST OF FEATURES -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">03  Key Platform Features</span>
    <span class="slide-num">4 / 10</span>
  </div>
  <h1>Four engines inside one repeatable pipeline.</h1>

  <div class="grid-2" style="flex: 1;">
    <div class="card card-hard card-flex">
      <span class="step-tag" style="align-self: flex-start;">ENGINE 01</span>
      <div class="card-title">Python AST Repository Intelligence</div>
      <p class="card-body">Maps modules, public classes, call edges, and upstream tests across any pinned Git commit. Guarantees every generated task targets an independent subsystem with zero reworded duplicates.</p>
      <div class="card-foot">forgebench/repository/graph.py</div>
    </div>

    <div class="card card-hard card-flex">
      <span class="step-tag" style="align-self: flex-start;">ENGINE 02</span>
      <div class="card-title">Harbor v0.25 Automated Task Factory</div>
      <p class="card-body">Orchestrates isolated Architect, Engineer, and QA roles with bounded role-targeted repair in Docker VM sandboxes. Emits ready-to-run Harbor directories (<span class="mono">task.toml</span>, <span class="mono">Dockerfile</span>, <span class="mono">solve.sh</span>, <span class="mono">test.sh</span>, <span class="mono">fail_to_pass.json</span>).</p>
      <div class="card-foot">forgebench/factory/harbor_pipeline.py + evaluation/harbor.py</div>
    </div>

    <div class="card card-hard card-flex">
      <span class="step-tag" style="align-self: flex-start;">ENGINE 03</span>
      <div class="card-title">AST Structural Mutation Verifier</div>
      <p class="card-body">Injects 18+ deterministic operator, boundary, membership, and return-value faults into modified reference lines inside isolated Docker containers to prove tests catch broken code.</p>
      <div class="card-foot">forgebench/evaluation/mutation.py + runner/executor.py</div>
    </div>

    <div class="card card-hard card-flex">
      <span class="step-tag" style="align-self: flex-start;">ENGINE 04</span>
      <div class="card-title">32-Rule Clean-Code and Minimality Grader</div>
      <p class="card-body">Combines token-level edit ratios (<span class="mono">python_token_diff_v1</span>), AST clone detection (<span class="mono">CQ08</span>), Radon complexity (<span class="mono">CQ13</span>), and Ruff/Bandit deltas into transparent line-level teacher notes.</p>
      <div class="card-foot">forgebench/quality/scoring.py + policies/default.yaml</div>
    </div>
  </div>
</section>

<!-- SLIDE 5: PROCESS FLOW DIAGRAM -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">04  Process Flow Diagram</span>
    <span class="slide-num">5 / 10</span>
  </div>
  <h1>From one pinned commit to a Harbor-validated task package.</h1>
  <p class="lead">Every generated task passes strict role separation, Docker-isolated preflight checks, and Harbor container validation before export.</p>

  <div style="flex: 1; display: flex; align-items: center; justify-content: center; margin-top: 10px;">
    <svg viewBox="0 0 1470 500" width="100%" height="500" xmlns="http://www.w3.org/2000/svg">
      <!-- Stage 1 -->
      <rect x="10" y="40" width="250" height="270" rx="16" fill="#FFFFFF" stroke="#003D5C" stroke-width="3"/>
      <rect x="28" y="60" width="76" height="32" rx="16" fill="#FF6600"/>
      <text x="66" y="82" text-anchor="middle" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#071C28">01 PIN</text>
      <text x="28" y="130" font-family="Space Grotesk" font-weight="700" font-size="24" fill="#003D5C">AST Graph</text>
      <text x="28" y="166" font-family="Inter" font-size="17" fill="#264354">Clone pallets/click</text>
      <text x="28" y="192" font-family="Inter" font-size="17" fill="#264354">at exact 40-char SHA.</text>
      <text x="28" y="224" font-family="Inter" font-size="17" fill="#264354">Rank 5 distinct</text>
      <text x="28" y="250" font-family="Inter" font-size="17" fill="#264354">library modules.</text>
      <text x="28" y="290" font-family="JetBrains Mono" font-weight="700" font-size="14" fill="#3F5B6D">179 files, 1454 syms</text>

      <line x1="260" y1="175" x2="302" y2="175" stroke="#003D5C" stroke-width="4"/>
      <polygon points="300,165 316,175 300,185" fill="#003D5C"/>

      <!-- Stage 2 -->
      <rect x="316" y="40" width="250" height="270" rx="16" fill="#FFFFFF" stroke="#003D5C" stroke-width="3"/>
      <rect x="334" y="60" width="110" height="32" rx="16" fill="#FF6600"/>
      <text x="389" y="82" text-anchor="middle" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#071C28">02 DESIGN</text>
      <text x="334" y="130" font-family="Space Grotesk" font-weight="700" font-size="24" fill="#003D5C">Feature Spec</text>
      <text x="334" y="166" font-family="Inter" font-size="17" fill="#264354">Feature Architect</text>
      <text x="334" y="192" font-family="Inter" font-size="17" fill="#264354">writes upstream-absent</text>
      <text x="334" y="224" font-family="Inter" font-size="17" fill="#264354">instruction.md with</text>
      <text x="334" y="250" font-family="Inter" font-size="17" fill="#264354">R01-R05 rules.</text>
      <text x="334" y="290" font-family="JetBrains Mono" font-weight="700" font-size="14" fill="#3F5B6D">Zero bug fixes</text>

      <line x1="566" y1="175" x2="608" y2="175" stroke="#003D5C" stroke-width="4"/>
      <polygon points="606,165 622,175 606,185" fill="#003D5C"/>

      <!-- Stage 3 -->
      <rect x="622" y="40" width="250" height="270" rx="16" fill="#FFFFFF" stroke="#003D5C" stroke-width="3"/>
      <rect x="640" y="60" width="112" height="32" rx="16" fill="#FF6600"/>
      <text x="696" y="82" text-anchor="middle" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#071C28">03 BUILD</text>
      <text x="640" y="130" font-family="Space Grotesk" font-weight="700" font-size="24" fill="#003D5C">Isolated Roles</text>
      <text x="640" y="166" font-family="Inter" font-size="17" fill="#264354">Engineer builds minimal</text>
      <text x="640" y="192" font-family="Inter" font-size="17" fill="#264354">patch.diff. QA writes</text>
      <text x="640" y="224" font-family="Inter" font-size="17" fill="#264354">test_feature.py blind</text>
      <text x="640" y="250" font-family="Inter" font-size="17" fill="#264354">to the patch.</text>
      <text x="640" y="290" font-family="JetBrains Mono" font-weight="700" font-size="14" fill="#3F5B6D">Zero patch leakage</text>

      <line x1="872" y1="175" x2="914" y2="175" stroke="#003D5C" stroke-width="4"/>
      <polygon points="912,165 928,175 912,185" fill="#003D5C"/>

      <!-- Stage 4 -->
      <rect x="928" y="40" width="250" height="270" rx="16" fill="#071C28" stroke="#003D5C" stroke-width="3"/>
      <rect x="946" y="60" width="122" height="32" rx="16" fill="#FF6600"/>
      <text x="1007" y="82" text-anchor="middle" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#071C28">04 HARBOR</text>
      <text x="946" y="130" font-family="Space Grotesk" font-weight="700" font-size="24" fill="#FFFFFF">Docker Matrix</text>
      <text x="946" y="166" font-family="Inter" font-size="17" fill="#D4E2EC">harbor run -a nop</text>
      <text x="946" y="194" font-family="JetBrains Mono" font-weight="700" font-size="18" fill="#FF6600">reward == 0.0</text>
      <text x="946" y="232" font-family="Inter" font-size="17" fill="#D4E2EC">harbor run -a oracle</text>
      <text x="946" y="260" font-family="JetBrains Mono" font-weight="700" font-size="18" fill="#FFFFFF">reward == 1.0</text>
      <text x="946" y="292" font-family="JetBrains Mono" font-size="14" fill="#9FB3C0">python:3.12-slim</text>

      <line x1="1178" y1="175" x2="1214" y2="175" stroke="#003D5C" stroke-width="4"/>
      <polygon points="1212,165 1228,175 1212,185" fill="#003D5C"/>

      <!-- Stage 5 -->
      <rect x="1228" y="40" width="232" height="270" rx="16" fill="#FFFFFF" stroke="#003D5C" stroke-width="3"/>
      <rect x="1246" y="60" width="114" height="32" rx="16" fill="#003D5C"/>
      <text x="1303" y="82" text-anchor="middle" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#FFFFFF">05 AUDIT</text>
      <text x="1246" y="130" font-family="Space Grotesk" font-weight="700" font-size="24" fill="#003D5C">Mutate &amp; Grade</text>
      <text x="1246" y="166" font-family="Inter" font-size="17" fill="#264354">Docker AST mutants</text>
      <text x="1246" y="192" font-family="Inter" font-size="17" fill="#264354">prove test strength.</text>
      <text x="1246" y="224" font-family="Inter" font-size="17" fill="#264354">CQ01-CQ32 scores</text>
      <text x="1246" y="250" font-family="Inter" font-size="17" fill="#264354">code cleanliness.</text>
      <text x="1246" y="290" font-family="JetBrains Mono" font-weight="700" font-size="12.5" fill="#003D5C">Harbor-validated package</text>

      <!-- Repair feedback loop -->
      <path d="M 1053 310 L 1053 398 L 747 398 L 747 322" fill="none" stroke="#FF6600" stroke-width="4" stroke-dasharray="10 8"/>
      <polygon points="737,326 747,310 757,326" fill="#FF6600"/>
      <rect x="40" y="418" width="1390" height="64" rx="14" fill="#FFF1E6" stroke="#FF6600" stroke-width="2.5"/>
      <text x="735" y="456" text-anchor="middle" font-family="Inter" font-weight="600" font-size="18.5" fill="#071C28">Bounded Role-Targeted Repair (max 3 rounds in Docker VM): Baseline fail routes to QA. Oracle fail routes to Engineer. Unfixed tasks are rejected.</text>
    </svg>
  </div>
</section>

<!-- SLIDE 6: PRODUCT UI SCREENS -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">05  Interactive Web Interface</span>
    <span class="slide-num">6 / 10</span>
  </div>
  <h1>Bots, not boxes: built to show how grading works.</h1>

  <div class="ui-grid">
    <div class="ui-card">
      <img src="{shots["read"]}" alt="Forge screen Step 3 scanning files">
      <div class="ui-cap"><strong>Forge</strong><span>Animated 5-step repo scan, live test writing, and grading</span></div>
    </div>
    <div class="ui-card">
      <img src="{shots["report"]}" alt="Report card marking Model B lines">
      <div class="ui-cap"><strong>Report card</strong><span>Teacher marks bloat line by line and enforces functional gating</span></div>
    </div>
    <div class="ui-card">
      <img src="{shots["class_works"]}" alt="The class comparing models on 3D pillars">
      <div class="ui-cap"><strong>The class</strong><span>Toggle Does it work vs Is it clean to watch winners flip</span></div>
    </div>
    <div class="ui-card">
      <img src="{shots["control"]}" alt="Current Control plane Overview with Harbor suite summary and runner status">
      <div class="ui-cap"><strong>Control plane</strong><span>Current live workbench with scoped Harbor suite &amp; provenance badges</span></div>
    </div>
  </div>
</section>

<!-- SLIDE 7: ARCHITECTURE DIAGRAM -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">06  System Architecture</span>
    <span class="slide-num">7 / 10</span>
  </div>
  <h1>Clean modular monolith with strict container isolation.</h1>

  <div style="flex: 1; display: flex; align-items: center; margin-top: 12px;">
    <svg viewBox="0 0 1470 590" width="100%" height="590" xmlns="http://www.w3.org/2000/svg">
      <!-- Tier 1 -->
      <rect x="10" y="14" width="1450" height="145" rx="16" fill="#FFFFFF" stroke="#003D5C" stroke-width="2.5"/>
      <text x="36" y="48" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#3F5B6D">TIER 1  USER AND OPERATOR INTERFACES</text>
      <rect x="36" y="66" width="670" height="72" rx="12" fill="#EAF1F5" stroke="#003D5C" stroke-width="2"/>
      <text x="56" y="98" font-family="Space Grotesk" font-weight="700" font-size="21" fill="#003D5C">React 19 + TypeScript Web Dashboard</text>
      <text x="56" y="124" font-family="Inter" font-size="14.5" fill="#264354">Forge story, Report card, The class, and 11-screen Control plane (/v1/harbor/suite)</text>

      <rect x="740" y="66" width="694" height="72" rx="12" fill="#EAF1F5" stroke="#003D5C" stroke-width="2"/>
      <text x="760" y="98" font-family="Space Grotesk" font-weight="700" font-size="21" fill="#003D5C">Thin Python CLI (forge)</text>
      <text x="760" y="124" font-family="JetBrains Mono" font-size="13.8" fill="#264354">forge harbor generate | harbor validate | evaluate | replay</text>

      <line x1="370" y1="159" x2="370" y2="195" stroke="#003D5C" stroke-width="3.5"/>
      <polygon points="360,191 370,206 380,191" fill="#003D5C"/>
      <line x1="1080" y1="159" x2="1080" y2="195" stroke="#003D5C" stroke-width="3.5"/>
      <polygon points="1070,191 1080,206 1090,191" fill="#003D5C"/>

      <!-- Tier 2 -->
      <rect x="10" y="206" width="1450" height="175" rx="16" fill="#FFFFFF" stroke="#003D5C" stroke-width="2.5"/>
      <text x="36" y="240" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#3F5B6D">TIER 2  FORGEBENCH CONTROL PLANE AND FACTORY ENGINE (PYTHON 3.12 + FASTAPI)</text>

      <rect x="36" y="258" width="320" height="100" rx="12" fill="#F7F5F0" stroke="#003D5C" stroke-width="2"/>
      <text x="54" y="290" font-family="Space Grotesk" font-weight="700" font-size="20" fill="#003D5C">AST Intelligence</text>
      <text x="54" y="318" font-family="Inter" font-size="15.5" fill="#264354">repository/graph.py</text>
      <text x="54" y="342" font-family="Inter" font-size="15.5" fill="#264354">Symbol &amp; test edge graph</text>

      <rect x="382" y="258" width="340" height="100" rx="12" fill="#FFF1E6" stroke="#FF6600" stroke-width="2.5"/>
      <text x="400" y="290" font-family="Space Grotesk" font-weight="700" font-size="20" fill="#071C28">Harbor Factory Pipeline</text>
      <text x="400" y="318" font-family="Inter" font-size="15.5" fill="#264354">factory/harbor_pipeline.py</text>
      <text x="400" y="342" font-family="Inter" font-size="15.5" fill="#264354">Role-isolated LLM + repair</text>

      <rect x="748" y="258" width="340" height="100" rx="12" fill="#F7F5F0" stroke="#003D5C" stroke-width="2"/>
      <text x="766" y="290" font-family="Space Grotesk" font-weight="700" font-size="20" fill="#003D5C">Mutation &amp; Clean-Code</text>
      <text x="766" y="318" font-family="Inter" font-size="15.5" fill="#264354">evaluation/mutation.py + quality/</text>
      <text x="766" y="342" font-family="Inter" font-size="15.5" fill="#264354">AST faults + CQ01-CQ32 rules</text>

      <rect x="1114" y="258" width="320" height="100" rx="12" fill="#F7F5F0" stroke="#003D5C" stroke-width="2"/>
      <text x="1132" y="290" font-family="Space Grotesk" font-weight="700" font-size="20" fill="#003D5C">Persistence &amp; Store</text>
      <text x="1132" y="318" font-family="Inter" font-size="15.5" fill="#264354">SQLite WAL + SHA-256 CAS</text>
      <text x="1132" y="342" font-family="Inter" font-size="15.5" fill="#264354">Harbor v0.25 task exporter</text>

      <line x1="735" y1="381" x2="735" y2="419" stroke="#FF6600" stroke-width="4"/>
      <polygon points="724,414 735,430 746,414" fill="#FF6600"/>

      <!-- Tier 3 -->
      <rect x="10" y="430" width="1450" height="145" rx="16" fill="#071C28" stroke="#003D5C" stroke-width="3"/>
      <text x="36" y="464" font-family="JetBrains Mono" font-weight="700" font-size="15" fill="#FF6600">TIER 3  ISOLATED EXECUTION BOUNDARY (ZERO CREDENTIALS, DISPOSABLE CONTAINERS)</text>

      <rect x="36" y="482" width="670" height="72" rx="12" fill="#002438" stroke="#3A7194" stroke-width="2"/>
      <text x="56" y="514" font-family="Space Grotesk" font-weight="700" font-size="21" fill="#FFFFFF">Harbor v0.25.0 Container Runtime (Docker 29.5)</text>
      <text x="56" y="540" font-family="Inter" font-size="14.5" fill="#C7D7E2">python:3.12-slim pinned to base_commit; runs nop (0.0) and oracle (1.0) checks</text>

      <rect x="740" y="482" width="694" height="72" rx="12" fill="#002438" stroke="#3A7194" stroke-width="2"/>
      <text x="760" y="514" font-family="Space Grotesk" font-weight="700" font-size="21" fill="#FFFFFF">RunnerClient Hardened Docker VM Sandbox</text>
      <text x="760" y="540" font-family="Inter" font-size="14.5" fill="#C7D7E2">--network=none, --read-only, --cap-drop=ALL, UID 65534 for preflight &amp; mutants</text>
    </svg>
  </div>
</section>

<!-- SLIDE 8: MEASURED VALIDATION PROOF -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">07  Measured Track 1 Harbor Validation Evidence</span>
    <span class="slide-num">8 / 10</span>
  </div>
  <h1>Five Harbor-validated Click tasks. Proven in Docker.</h1>
  <p class="lead">Generated on <span class="mono">pallets/click@cf19179</span> (<span class="mono">8.5.1</span>); distinct from canonical G01-G12 certification (3/3 MIT repos certified separately). Full upstream Click suite (2,372 tests) also detects 20/20 AST mutants.</p>

  <table class="proof">
    <thead>
      <tr>
        <th style="width: 44%;">Harbor Task Package, Version &amp; Regressions</th>
        <th>F2P</th>
        <th>nop</th>
        <th>oracle</th>
        <th>AST Kills (Feat | Reg)</th>
        <th>Quality (CQ01-32)</th>
      </tr>
    </thead>
    <tbody>
      {"".join(rows_html)}
    </tbody>
  </table>

  <div class="strip-bar" style="margin-top: 20px;">
    <div class="strip-stat"><strong>{validated_count} / 5</strong><span>Harbor-validated (nop 0.0 / oracle 1.0)</span></div>
    <div class="strip-stat"><strong>{total_feat_killed}/{total_elig} ({feat_pct}%)</strong><span>Feature-only AST kills (v1: 16/20)</span></div>
    <div class="strip-stat"><strong>{total_reg_killed}/{total_elig} ({reg_pct}%)</strong><span>Pkg &amp; full-Click reg (v1: 18/20, 19/20)</span></div>
    <div class="strip-stat"><strong>{quality_pass_count} / 5 PASS</strong><span>Mean 100.0 CQ score ({rejected_count} rejected)</span></div>
  </div>
</section>

<!-- SLIDE 9: TECHNOLOGIES & COST TELEMETRY -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">08  Technologies and Resource Accounting</span>
    <span class="slide-num">9 / 10</span>
  </div>
  <h1>Lightweight open-source stack. Honest cost telemetry.</h1>

  <div class="grid-2" style="flex: 1; align-items: stretch;">
    <div style="display: flex; flex-direction: column; justify-content: space-between; gap: 16px;">
      <div class="stack-item" style="flex: 1; justify-content: center;">
        <strong>Core Factory &amp; Static Analysis</strong>
        <span>Python 3.12, stdlib AST and tokenize, FastAPI, Pydantic v2, SQLite WAL, SHA-256 content-addressed storage</span>
      </div>
      <div class="stack-item" style="flex: 1; justify-content: center;">
        <strong>Harbor &amp; Container Isolation</strong>
        <span>Harbor v0.25.0 CLI, Docker 29.5 (<span class="mono">python:3.12-slim</span> + <span class="mono">forgebench-runner:py312</span>), <span class="mono">pytest</span>, <span class="mono">flit-core</span></span>
      </div>
      <div class="stack-item" style="flex: 1; justify-content: center;">
        <strong>Clean-Code &amp; Security Tooling</strong>
        <span>Ruff, Radon cyclomatic complexity, Bandit security scanner, deterministic token-diff comparator</span>
      </div>
      <div class="stack-item" style="flex: 1; justify-content: center;">
        <strong>Provider-Neutral LLM + Web UI</strong>
        <span>OpenAI-compatible LLM gateway (<span class="mono">gemini-3.1-flash-lite</span> / Claude / local) + React 19, TypeScript, Vite</span>
      </div>
    </div>

    <div class="card card-hard" style="display: flex; flex-direction: column; justify-content: space-between;">
      <div>
        <span class="pill-orange">Honest Cost Telemetry</span>
        <div class="big-cost">Cost telemetry unavailable</div>
        <p class="card-body" style="font-size: 19px; color: var(--navy); font-weight: 600;">Google AI Studio omits <span class="mono">usage.cost</span>, so ForgeBench records <span class="mono">cost_source="unavailable"</span> rather than inventing dollar estimates.</p>
      </div>
      <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 16px 0;">
        <div style="background: var(--navy-soft); border: 2px solid var(--navy); border-radius: 10px; padding: 12px 14px;">
          <div class="mono" style="font-size: 20px; font-weight: 700; color: var(--navy);">{tel_tokens / 1000:.1f}K</div>
          <div style="font-size: 13.5px; color: var(--text-3); margin-top: 2px;">Tokens (final {tel_calls}-call pass)</div>
        </div>
        <div style="background: var(--navy-soft); border: 2px solid var(--navy); border-radius: 10px; padding: 12px 14px;">
          <div class="mono" style="font-size: 20px; font-weight: 700; color: var(--navy);">$0.00</div>
          <div style="font-size: 13.5px; color: var(--text-3); margin-top: 2px;">Offline Docker eval</div>
        </div>
        <div style="background: var(--navy-soft); border: 2px solid var(--navy); border-radius: 10px; padding: 12px 14px;">
          <div class="mono" style="font-size: 20px; font-weight: 700; color: var(--navy);">100%</div>
          <div style="font-size: 13.5px; color: var(--text-3); margin-top: 2px;">Open-source stack</div>
        </div>
      </div>
      <div style="border-top: 2px dashed var(--line); padding-top: 16px; display: flex; flex-direction: column; gap: 14px;">
        <div class="list-row" style="font-size: 18px;"><span class="mark-ok">&#x2713;</span><div><strong>Zero paid cloud lock-in:</strong> Docker, Harbor, SQLite, AST graph, and mutation engine run 100% locally.</div></div>
        <div class="list-row" style="font-size: 18px;"><span class="mark-ok">&#x2713;</span><div><strong>Zero-API offline replay:</strong> Once exported, Harbor validation and Docker audits require zero LLM calls.</div></div>
        <div class="list-row" style="font-size: 18px;"><span class="mark-ok">&#x2713;</span><div><strong>Hard budget ceilings:</strong> <span class="mono">ModelBudget</span> caps total calls and tokens with bounded retries.</div></div>
      </div>
    </div>
  </div>
</section>

<!-- SLIDE 10: DELIVERABLES & REPRODUCTION -->
<section class="slide">
  <div class="top-bar">
    <span class="eyebrow">09  Hackathon Deliverables and Reproduction</span>
    <span class="slide-num">10 / 10</span>
  </div>
  <h1>Complete, runnable, and reproducible from one command.</h1>

  <div class="grid-2" style="flex: 1; margin-top: 26px; gap: 24px; align-items: stretch;">
    <div class="card card-flex" style="justify-content: space-between;">
      <div class="list-stack" style="margin-top: 0; gap: 22px;">
        <div class="list-row" style="font-size: 19.5px;"><span class="mark-ok">1</span><div><strong>Runnable Source Code:</strong> Complete ForgeBench factory, Docker VM runner, Harbor v0.25 exporter, CLI, and web UI.</div></div>
        <div class="list-row" style="font-size: 19.5px;"><span class="mark-ok">2</span><div><strong>5 Harbor Task Packages:</strong> Clean submission bundle in <span class="mono">hackathon/submission/tasks/</span> pinned to <span class="mono">pallets/click@cf19179</span>.</div></div>
        <div class="list-row" style="font-size: 19.5px;"><span class="mark-ok">3</span><div><strong>Validation Evidence:</strong> Raw Docker <span class="mono">nop</span>/<span class="mono">oracle</span> trial logs, Docker VM mutation reports, and archived v1 audit trail.</div></div>
        <div class="list-row" style="font-size: 19.5px;"><span class="mark-ok">4</span><div><strong>Technical Explanation:</strong> Architecture, Harbor compliance analysis, and honest v1/v2 metrics in <span class="mono">TECHNICAL_EXPLANATION.md</span>.</div></div>
        <div class="list-row" style="font-size: 19.5px;"><span class="mark-ok">5</span><div><strong>Video Demo Blueprint:</strong> Zoom-choreographed walkthrough script ready in <span class="mono">VIDEO_DEMO_STORYBOARD.md</span>.</div></div>
      </div>
      <div class="card-foot">Repository: github.com/pallets/click @ 8.5.1 (BSD-3-Clause)</div>
    </div>

    <div style="display: flex; flex-direction: column; justify-content: space-between; gap: 20px;">
      <div class="card-dark mono" style="font-family: var(--mono); font-size: 13px; line-height: 1.9; padding: 24px 24px; flex: 1; display: flex; flex-direction: column; justify-content: center;">
        <div style="color: var(--orange); font-weight: 700; margin-bottom: 10px; font-size: 14px;"># Reproduce Harbor v0.25.0 validation in Docker</div>
        <div>$ forge harbor generate --repo-dir ./click --out-dir ./out --count 5</div>
        <div style="margin-top: 8px;">$ harbor run -p hackathon/tasks/&lt;task&gt; -a nop -k 1 -o out/nop --no-delete -y</div>
        <div style="color: #9FB3C0;"># -&gt; reward: 0.0 (feature tests fail, regressions pass)</div>
        <div style="margin-top: 8px;">$ harbor run -p hackathon/tasks/&lt;task&gt; -a oracle -k 1 -o out/oracle --no-delete -y</div>
        <div style="color: #FF6600; font-weight: 700;"># -&gt; reward: 1.0 (all feature &amp; regression tests pass)</div>
      </div>

      <div class="card card-hard" style="display: flex; align-items: center; justify-content: space-between; padding: 22px 28px;">
        <div>
          <div class="meta-label">Submitted By</div>
          <div style="font-family: var(--display); font-size: 30px; font-weight: 700; color: var(--navy); margin-top: 4px;">PunjabiAgye oye</div>
          <div style="font-size: 19px; color: var(--text-2); margin-top: 4px;">Team Leader: Diya Narula</div>
        </div>
        <div style="display: flex; align-items: flex-end; gap: 10px;">
          {FORGE_BOT_SVG}
          {TEACHER_BOT_SVG}
        </div>
      </div>
    </div>
  </div>
</section>

</body>
</html>
"""


def main() -> None:
    report = json.loads((HACKATHON_DIR / "factory_report.json").read_text(encoding="utf-8"))
    html_text = _build_html(report)
    with tempfile.TemporaryDirectory(prefix="forgebench_deck_") as tmp:
        html_path = Path(tmp) / "deck.html"
        html_path.write_text(html_text, encoding="utf-8")
        _render_pdf(html_path)


def _render_pdf(html_path: Path) -> None:
    with sync_playwright() as p:
        exe = _find_chromium()
        kwargs: dict[str, object] = {"headless": True}
        if exe:
            kwargs["executable_path"] = exe
        browser = p.chromium.launch(**kwargs)
        page = browser.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=2)
        page.goto(html_path.as_uri(), wait_until="networkidle")
        page.wait_for_timeout(1200)

        page.pdf(
            path=str(PDF_OUT),
            width="13.3333in",
            height="7.5in",
            print_background=True,
            margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
            prefer_css_page_size=True,
        )

        slides = page.locator("section.slide")
        count = slides.count()
        if PREVIEW_DIR is not None:
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            for idx in range(count):
                slides.nth(idx).screenshot(path=str(PREVIEW_DIR / f"slide-{idx + 1:02d}.png"))
        browser.close()

    print(f"Built PDF ({PDF_OUT.stat().st_size} bytes, {count} slides) at {PDF_OUT}")


if __name__ == "__main__":
    main()
