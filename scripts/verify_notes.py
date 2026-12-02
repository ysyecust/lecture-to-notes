#!/usr/bin/env python3
"""
Post-compile gate for lecture notes: density, compile log, figures, and provenance.

One call replaces the ad-hoc regex checks an agent otherwise improvises after
`xelatex`. Every check prints one `PASS`/`FAIL`/`SKIP` line; the final line is
`OVERALL PASS` or `OVERALL FAIL` and the exit code follows it.

Checks:
  density     lecture_profile.json + metadata.json duration → CJK, figure, section,
              box, and display-math floors; teaching_atoms.tsv and numerical_claims.tsv
  artifacts   figure_manifest.tsv, figure_verification.txt, audio.srt non-empty
  log         `!` errors, Missing character, undefined references, `invalid in math
              mode`, Overfull \\hbox above --overfull-pt
  layout      figure_manifest.tsv against layout.json, which must exist once the manifest
              lists figures: in a composite recording every figure names a measured panel
              (or `full`) and keeps that panel's pixel size; when layout.json reports no
              panels but names partial candidates, a figure wider than 2:1 fails
  figures     every \\includegraphics file exists
  provenance  every figure's time footnote (\\footnotetext{视频画面时间区间：…} or
              \\srcnote{…}) lands on the same PDF page as its caption

Usage:
    python3 verify_notes.py [--workdir .] [--tex notes.tex] [--log notes.log]
        [--pdf notes.pdf | --pdf-text rendered.txt] [--overfull-pt 10] [--skip-pdf]
        [--check-web]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

CJK = re.compile(r"[一-鿿]")
MODES = {"technical-slide", "conceptual-talk", "mixed"}
PROFILE_FIELDS = ("audience", "central_question", "reader_outcome", "visual_teaching_atoms", "formula_teaching_atoms")


class Report:
    def __init__(self):
        self.ok = True
        self.lines: list[str] = []

    def emit(self, status: str, message: str):
        if status == "FAIL":
            self.ok = False
        line = f"{status} {message}"
        self.lines.append(line)
        print(line)


# ---------------------------------------------------------------- density
def density_gate(workdir: Path, report: Report) -> None:
    tex_path = workdir / "notes.tex"
    if not tex_path.exists():
        report.emit("FAIL", "notes.tex missing")
        return
    tex = tex_path.read_text(encoding="utf-8")
    cn = len(CJK.findall(tex))
    figures_dir = workdir / "figures"
    figs = len([p for p in figures_dir.glob("*") if p.is_file()]) if figures_dir.exists() else 0
    secs = len(re.findall(r"\\section\{", tex))
    boxes = len(re.findall(r"\\begin\{(important|knowledge|warning|practice)box\}", tex))
    maths = len(re.findall(r"\\\[|\\begin\{equation", tex))
    codes = len(re.findall(r"\\begin\{lstlisting\}", tex))
    tables = len(re.findall(r"\\begin\{tabular", tex))
    print(f"CJK_chars={cn} figures={figs} sections={secs} boxes={boxes} display_math={maths} code={codes} tables={tables}")

    meta_path = workdir / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    duration = float(meta.get("duration") or 0) / 60.0

    profile_path = workdir / "lecture_profile.json"
    if not profile_path.exists():
        report.emit("FAIL", "lecture_profile.json missing")
        return
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    mode = profile.get("mode")
    if mode not in MODES:
        report.emit("FAIL", f"invalid lecture mode: {mode!r}")
        return
    for key in PROFILE_FIELDS:
        if key not in profile:
            report.emit("FAIL", f"lecture_profile.json missing field: {key}")
            return
    visual_atoms = int(profile["visual_teaching_atoms"])
    formula_atoms = int(profile["formula_teaching_atoms"])
    if visual_atoms < 0 or formula_atoms < 0:
        report.emit("FAIL", "teaching atom counts must be non-negative")
        return
    if mode == "technical-slide":
        need_cn = max(5000, round(70 * duration)) if duration else 5000
        need_sec = 8 if duration >= 60 else 1
        need_box = 12 if duration >= 60 else 6
    elif mode == "mixed":
        need_cn = max(3500, round(55 * duration)) if duration else 3500
        need_sec = 6 if duration >= 60 else 1
        need_box = 0
    else:
        need_cn = max(2500, round(45 * duration)) if duration else 2500
        need_sec = 5 if duration >= 60 else 1
        need_box = 0
    figure_target = max(20, round(duration / 3.5)) if duration else 20
    need_fig = min(visual_atoms, figure_target)
    math_target = max(10, round(duration / 4)) if duration else 10
    need_math = min(formula_atoms, math_target)
    print(f"mode={mode} duration_min={duration:.1f} need_CJK>={need_cn} need_figures>={need_fig} "
          f"need_sections>={need_sec} need_boxes>={need_box} need_math>={need_math}")
    ok = cn >= need_cn and figs >= need_fig and secs >= need_sec and boxes >= need_box and maths >= need_math
    report.emit("PASS" if ok else "FAIL",
                "density gates" if ok else "density — fill source-backed teaching gaps; never pad prose, formulas, boxes, or figures")

    atoms = workdir / "teaching_atoms.tsv"
    if atoms.exists():
        rows = [r for r in atoms.read_text(encoding="utf-8").splitlines()[1:] if r.strip()]
        bad_rows = []
        broken_anchors = []
        for row in rows:
            cols = row.split("\t")
            if len(cols) < 3 or cols[1].strip() != "ok" or not cols[2].strip():
                bad_rows.append(row)
                continue
            evidence = cols[2].strip()
            for img in re.findall(r"(fig[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp))", evidence):
                if img not in tex:
                    broken_anchors.append(f"{cols[0].strip()}: missing {img} in notes.tex")
            for lbl in re.findall(r"((?:fig|sec|eq|tab):[A-Za-z0-9_-]+)", evidence):
                if f"\\label{{{lbl}}}" not in tex:
                    broken_anchors.append(f"{cols[0].strip()}: missing \\label{{{lbl}}} in notes.tex")
        print(f"teaching_atoms total={len(rows)} missing={len(bad_rows)} broken_anchors={len(broken_anchors)}")
        for msg in broken_anchors[:8]:
            print("  ANCHOR", msg)
        ok_atoms = not bad_rows and not broken_anchors
        report.emit("PASS" if ok_atoms else "FAIL",
                    "teaching atoms" if ok_atoms else "teaching atom gaps or broken anchors remain")
    else:
        report.emit("FAIL", "teaching_atoms.tsv missing")

    claims = workdir / "numerical_claims.tsv"
    if claims.exists():
        rows = [r for r in claims.read_text(encoding="utf-8").splitlines()[1:] if r.strip()]
        miss = [r for r in rows if "yes" not in r.split("\t")[-1].lower()]
        print(f"numerical_claims total={len(rows)} missing_in_notes={len(miss)}")
        if miss:
            report.emit("FAIL", "numerical claims not discharged:")
            for r in miss[:12]:
                print("  ", r)
        else:
            report.emit("PASS", "numerical claims")
    else:
        report.emit("FAIL", "numerical_claims.tsv missing")


# ---------------------------------------------------------------- artifacts
def artifact_gate(workdir: Path, report: Report) -> None:
    for name in ("figure_manifest.tsv", "figure_verification.txt", "audio.srt"):
        path = workdir / name
        if path.exists() and path.stat().st_size > 0:
            report.emit("PASS", f"{name} present")
        else:
            report.emit("FAIL", f"{name} missing or empty")


# ---------------------------------------------------------------- figure layout
WIDE_FIGURE = 2.0
MAX_INSET = 16  # pixels a panel crop may move inside each edge (frame_filter.py crop --inset)


def image_size(path: Path) -> tuple[int, int] | None:
    """Width and height of a PNG or JPEG read from its header, without an imaging library."""
    try:
        with path.open("rb") as handle:
            head = handle.read(24)
            if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) == 24:
                return struct.unpack(">II", head[16:24])
            if not head.startswith(b"\xff\xd8"):
                return None
            handle.seek(2)
            while True:
                if handle.read(1) != b"\xff":
                    return None
                marker = handle.read(1)
                while marker == b"\xff":  # fill bytes
                    marker = handle.read(1)
                if not marker:
                    return None
                code = marker[0]
                if code == 0x01 or 0xD0 <= code <= 0xD8:  # markers without a length
                    continue
                length = handle.read(2)
                if len(length) < 2:
                    return None
                if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):  # start of frame
                    frame = handle.read(5)
                    if len(frame) < 5:
                        return None
                    height, width = struct.unpack(">HH", frame[1:5])
                    return width, height
                handle.seek(struct.unpack(">H", length)[0] - 2, 1)
    except OSError:
        return None


def manifest_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t") if lines else []
    if "figure" not in header:
        return []
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]


def layout_problem(layout) -> str | None:
    """Why a parsed layout.json cannot be used, or None. frame_filter.py crop uses it too."""
    if not isinstance(layout, dict):
        return "must be a JSON object"
    width, height = layout.get("width"), layout.get("height")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        return "needs positive integer width and height"
    if not isinstance(layout.get("composite"), bool):
        return "needs a boolean composite"
    panels = layout.get("panels")
    if not isinstance(panels, list) or (layout["composite"] and not panels):
        return "needs a panels list, non-empty when composite"
    names = set()
    for panel in panels:
        name = panel.get("name") if isinstance(panel, dict) else None
        box = panel.get("box") if isinstance(panel, dict) else None
        if not isinstance(name, str) or not name or name in names:
            return "needs a unique name for every panel"
        names.add(name)
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, int) for v in box)):
            return f"panel {name} needs a box of four integers"
        x0, y0, x1, y1 = box
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            return f"panel {name} box {box} lies outside the {width}x{height} frame"
    return None


def layout_gate(workdir: Path, report: Report) -> None:
    rows = manifest_rows(workdir / "figure_manifest.tsv")
    if not rows:
        report.emit("SKIP", "figure layout check (figure_manifest.tsv has no `figure` column)")
        return
    layout_path = workdir / "layout.json"
    if not layout_path.exists():
        report.emit("FAIL", "layout.json missing; run frame_filter.py layout (composite: false is a valid result)")
        return
    try:
        layout = json.loads(layout_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        report.emit("FAIL", f"layout.json unreadable: {error}")
        return
    problem = layout_problem(layout)
    if problem:
        report.emit("FAIL", f"layout.json {problem}; rerun frame_filter.py layout")
        return
    for warning in layout.get("warnings") or []:
        print(f"  WARN layout.json: {warning}")
    panels = {panel["name"]: panel["box"] for panel in layout["panels"]}
    composite = layout["composite"]
    candidates = not composite and bool(layout.get("candidates"))
    frame_height = layout["height"]
    crop_bottom = 0
    try:
        crop_bottom = int(json.loads((workdir / "bands.json").read_text(encoding="utf-8")).get("crop_bottom", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        pass  # no usable bands.json: panels are compared without a bottom crop
    problems, kept_full = [], []
    for row in rows:
        name = row.get("figure", "").strip()
        path = next((p for p in (workdir / name, workdir / "figures" / name) if name and p.is_file()), None)
        size = image_size(path) if path else None
        if not size or not size[1]:
            problems.append(f"{name}: image missing or unreadable")
            continue
        aspect = size[0] / size[1]
        panel = (row.get("panel") or "").strip()
        if panel == "full":
            kept_full.append(name)
        elif composite and panel not in panels:
            problems.append(f"{name}: `panel` must name one of {', '.join(panels)} or full (got {panel or 'nothing'})")
        elif composite:
            # Compare pixel sizes, not shapes: an uncropped 16:9 frame has the shape of a 16:9
            # slide panel. The figure may or may not have gone through the bands.json crop.
            x0, y0, x1, y1 = panels[panel]
            width, heights = x1 - x0, [y1 - y0]
            if crop_bottom and y0 < frame_height - crop_bottom < y1:
                heights.append(frame_height - crop_bottom - y0)
            slack = 2 * MAX_INSET
            if not (width - slack <= size[0] <= width and any(h - slack <= size[1] <= h for h in heights)):
                problems.append(f"{name}: {size[0]}x{size[1]} is not panel {panel} ({width}x{heights[0]} less its inset); "
                                f"crop it with frame_filter.py crop --layout layout.json --panel {panel} and keep its pixel size")
        elif candidates and aspect > WIDE_FIGURE:
            problems.append(f"{name}: {size[0]}x{size[1]} is wider than 2:1 while layout.json names partial panel "
                            "candidates; check the preview and record panels with --box, or set panel=full on purpose")
    for line in problems[:12]:
        print(f"  LAYOUT {line}")
    for name in kept_full:
        print(f"  FULL {name}: panel=full keeps the whole frame")
    if problems:
        report.emit("FAIL", f"{len(problems)} manifest figures not cropped to a measured panel")
    else:
        kept = f" ({len(kept_full)} kept full on purpose)" if kept_full else ""
        report.emit("PASS", f"{len(rows)} manifest figures fit the frame layout{kept}")


# ---------------------------------------------------------------- compile log
def parse_log(text: str, overfull_pt: float) -> dict:
    errors = [line for line in text.splitlines() if line.startswith("! ")]
    missing_chars = len(re.findall(r"Missing character", text))
    undefined = len(re.findall(r"(?:Reference|Citation) `[^']*' on page \d+ undefined|There were undefined references", text))
    math_invalid = len(re.findall(r"invalid in math mode", text))
    overfull = [float(m) for m in re.findall(r"Overfull \\hbox \(([0-9.]+)pt", text)]
    worst = max(overfull) if overfull else 0.0
    bad_overfull = [o for o in overfull if o > overfull_pt]
    return {"errors": errors, "missing_chars": missing_chars, "undefined": undefined,
            "math_invalid": math_invalid, "overfull": len(overfull), "overfull_bad": len(bad_overfull), "overfull_worst": worst}


def log_gate(log_path: Path, overfull_pt: float, report: Report) -> None:
    if not log_path.exists():
        report.emit("FAIL", f"{log_path.name} missing (compile first)")
        return
    stats = parse_log(log_path.read_text(encoding="utf-8", errors="replace"), overfull_pt)
    print(f"log errors={len(stats['errors'])} missing_chars={stats['missing_chars']} undefined={stats['undefined']} "
          f"math_invalid={stats['math_invalid']} overfull={stats['overfull']} (worst {stats['overfull_worst']:.1f}pt, "
          f">{overfull_pt:g}pt: {stats['overfull_bad']})")
    report.emit("PASS" if not stats["errors"] else "FAIL", "no compile errors" if not stats["errors"] else f"compile errors: {stats['errors'][0]}")
    report.emit("PASS" if not stats["missing_chars"] else "FAIL", "no missing glyphs" if not stats["missing_chars"] else f"{stats['missing_chars']} Missing character warnings")
    report.emit("PASS" if not stats["undefined"] else "FAIL", "no undefined references" if not stats["undefined"] else f"{stats['undefined']} undefined references")
    report.emit("PASS" if not stats["math_invalid"] else "FAIL", "no invalid math-mode commands" if not stats["math_invalid"] else f"{stats['math_invalid']} 'invalid in math mode' warnings (use \\angstrom/\\text{{}} macros)")
    report.emit("PASS" if not stats["overfull_bad"] else "FAIL", f"overfull boxes within {overfull_pt:g}pt" if not stats["overfull_bad"] else f"{stats['overfull_bad']} overfull boxes exceed {overfull_pt:g}pt")


# ---------------------------------------------------------------- figures + provenance
FIGURE_RE = re.compile(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}")
CAPTION_RE = re.compile(r"\\caption\{(.*?)(?:\\vtag|\\protect\\footnotemark|\})", re.S)
TIME_RE = re.compile(r"(?:\\srcnote\{|\\footnotetext\{视频画面时间区间：)\s*([0-9:]+(?:\s*[–—-]+\s*[0-9:]+)?(?:\s*[与和、,]\s*[0-9:]+\s*[–—-]+\s*[0-9:]+)*)")


def strip_macros(text: str) -> str:
    text = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?", " ", text)
    return re.sub(r"[{}$\\]", "", text)


def caption_key(caption: str, length: int = 8) -> str:
    return "".join(CJK.findall(strip_macros(caption)))[:length]


def figure_blocks(tex: str) -> list[dict]:
    """Return one record per \\includegraphics with its caption key and time footnote."""
    blocks = []
    for match in FIGURE_RE.finditer(tex):
        window = tex[match.end(): match.end() + 1200]
        cap = CAPTION_RE.search(window)
        time = TIME_RE.search(window)
        blocks.append({
            "file": match.group(1),
            "caption": cap.group(1).strip() if cap else "",
            "key": caption_key(cap.group(1)) if cap else "",
            "long_key": caption_key(cap.group(1), 18) if cap else "",
            "time": re.sub(r"\s+", "", time.group(1)) if time else "",
            "line": tex.count("\n", 0, match.start()) + 1,
        })
    return blocks


def normalize_page(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("–", "--").replace("—", "--").replace("−", "-")


def pdf_pages(pdf: Path | None, pdf_text: Path | None) -> list[str] | None:
    if pdf_text is not None:
        raw = pdf_text.read_text(encoding="utf-8", errors="replace")
    elif pdf is not None and pdf.exists() and shutil.which("pdftotext"):
        raw = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=False).stdout
    else:
        return None
    return [normalize_page(p) for p in raw.split("\f")]


def _parse_ts_sec(ts: str) -> int | None:
    parts = ts.strip().split(":")
    if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
        return None
    nums = [int(p) for p in parts]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def _normalize_manifest_figure(name: str) -> str:
    cleaned = Path(name.strip()).as_posix()
    if "/" not in cleaned:
        cleaned = f"figures/{cleaned}"
    return cleaned


def figure_gate(workdir: Path, tex: str, pages: list[str] | None, report: Report, duration_sec: float = 0.0) -> None:
    blocks = figure_blocks(tex)
    missing = [b for b in blocks if not b["file"].startswith("\\") and not (workdir / b["file"]).exists()]
    print(f"figures referenced={len(blocks)} missing_files={len(missing)}")
    report.emit("PASS" if not missing else "FAIL",
                "all figure files exist" if not missing else "missing figure files: " + ", ".join(b["file"] for b in missing[:8]))

    provenance = [b for b in blocks if not b["file"].startswith("\\")]
    no_time = [b for b in provenance if not b["time"]]
    if no_time:
        report.emit("FAIL", f"{len(no_time)} figures without a time footnote (first at line {no_time[0]['line']}: {no_time[0]['file']})")
    else:
        report.emit("PASS", "every video-frame figure has a time footnote")

    rows = manifest_rows(workdir / "figure_manifest.tsv")
    if rows:
        tex_figs = {Path(b["file"]).as_posix() for b in provenance}
        man_figs = {_normalize_manifest_figure(r["figure"]) for r in rows if (r.get("figure") or "").strip()}
        extra_in_tex = sorted(tex_figs - man_figs)
        extra_in_manifest = sorted(man_figs - tex_figs)
        if extra_in_tex or extra_in_manifest:
            for item in extra_in_tex[:6]:
                print(f"  UNLISTED_IN_MANIFEST {item}")
            for item in extra_in_manifest[:6]:
                print(f"  UNUSED_FROM_MANIFEST {item}")
            report.emit("FAIL", f"figure_manifest.tsv mismatch (unlisted_in_manifest={len(extra_in_tex)}, unused_in_tex={len(extra_in_manifest)})")
        else:
            report.emit("PASS", f"figure_manifest.tsv matches notes.tex ({len(tex_figs)} figures)")
    else:
        report.emit("SKIP", "figure_manifest.tsv sync check (no manifest rows)")

    bad_times = []
    prev_start = -1
    for b in provenance:
        if not b["time"]:
            continue
        for seg in re.split(r"[与和、,]+", b["time"]):
            bounds = [s for s in re.split(r"-{1,2}|–|—", seg.strip()) if s]
            if not bounds:
                continue
            start_s = _parse_ts_sec(bounds[0])
            end_s = _parse_ts_sec(bounds[-1]) if len(bounds) > 1 else start_s
            if start_s is None or end_s is None:
                bad_times.append(f"line {b['line']} {b['file']}: unparseable timestamp {seg!r}")
                continue
            if start_s > end_s:
                bad_times.append(f"line {b['line']} {b['file']}: start > end in {seg!r}")
            if duration_sec > 0 and (start_s > duration_sec + 15 or end_s > duration_sec + 15):
                bad_times.append(f"line {b['line']} {b['file']}: timestamp {seg!r} exceeds duration {int(duration_sec)}s")
            if prev_start >= 0 and start_s + 60 < prev_start:
                print(f"  INFO line {b['line']} {b['file']}: timestamp {seg!r} jumps backward (reader-first reorder?)")
            prev_start = start_s
    for msg in bad_times[:8]:
        print("  TIME", msg)
    if bad_times:
        report.emit("FAIL", f"{len(bad_times)} invalid figure timestamp interval(s)")
    else:
        report.emit("PASS", "figure timestamps valid")

    if pages is None:
        report.emit("SKIP", "figure/footnote same-page check (no PDF text; pass --pdf or --pdf-text)")
        return
    split = 0
    for b in provenance:
        if not b["time"] or not b["key"]:
            continue
        time_key = normalize_page(b["time"])
        long_key = b.get("long_key") or ""
        cap_pages = {i for i, p in enumerate(pages) if long_key and len(long_key) > len(b["key"]) and long_key in p}
        if not cap_pages:
            cap_pages = {i for i, p in enumerate(pages) if b["key"] in p}
        time_pages = {i for i, p in enumerate(pages) if time_key in p}
        if cap_pages and time_pages and not (cap_pages & time_pages):
            split += 1
            first_time_page = min(time_pages)
            prior_caps = [p for p in cap_pages if p <= first_time_page]
            best_cap_page = max(prior_caps) if prior_caps else min(cap_pages)
            print(f"  SPLIT {b['file']}: caption on page {best_cap_page + 1}, footnote on page {first_time_page + 1}")
        elif not time_pages:
            split += 1
            print(f"  NOFOOT {b['file']}: footnote '{b['time']}' not found in rendered text")
    report.emit("PASS" if split == 0 else "FAIL", "figure footnotes on the same page as captions" if split == 0 else f"{split} figures whose footnote is not on the caption page")


LEAKAGE_RE = re.compile(
    r"\b(?:TODO|FIXME|TBD)\b|\[待补充\]|【待补充】|本来想写|原本打算用|为了满足密度门禁|为凑字数|按提示词要求|这里不采用.{0,10}结构"
)
GREEK_VAR_RE = re.compile(
    r"\\(?:alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|"
    r"lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|omega|"
    r"Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Upsilon|Phi|Psi|Omega)(?![A-Za-z])"
)
DISPLAY_MATH_RE = re.compile(r"\\\[(.*?)\\\]|\\begin\{equation\*?\}(.*?)\\end\{equation\*?\}", re.S)
SYMBOL_CUE_WORDS = ("其中", "式中", "这里", "代表", "表示", "记为")


def _strip_comments_and_code(tex: str) -> str:
    body = tex.split(r"\begin{document}", 1)[1] if r"\begin{document}" in tex else tex
    out_lines = []
    in_code = False
    for line in body.splitlines():
        if r"\begin{lstlisting}" in line:
            in_code = True
        if in_code:
            out_lines.append("")
            if r"\end{lstlisting}" in line:
                in_code = False
            continue
        out_lines.append(re.sub(r"(?<!\\)%.*$", "", line))
    return "\n".join(out_lines)


def prose_hygiene_gate(tex: str, report: Report) -> None:
    body_offset = 0
    if r"\begin{document}" in tex:
        prefix = tex.split(r"\begin{document}", 1)[0]
        body_offset = prefix.count("\n")
    cleaned = _strip_comments_and_code(tex)
    hits = []
    for idx, line in enumerate(cleaned.splitlines(), start=1):
        m = LEAKAGE_RE.search(line)
        if m:
            hits.append(f"line {body_offset + idx}: {m.group(0)!r}")
    for msg in hits[:8]:
        print("  LEAK", msg)
    report.emit("PASS" if not hits else "FAIL",
                "no CoT/drafting leakage markers" if not hits else f"{len(hits)} CoT/drafting leakage marker(s) found")


def _math_variables(expr: str) -> set[str]:
    cleaned = re.sub(r"\\(?:mathrm|text|textbf|textit|emph|operatorname|label|tag|begin|end)\{[^{}]*\}", " ", expr)
    vars_found = set(GREEK_VAR_RE.findall(cleaned))
    cleaned = GREEK_VAR_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\\[A-Za-z]+\*?", " ", cleaned)
    vars_found.update(re.findall(r"(?<![A-Za-z])[A-Za-z](?![A-Za-z])", cleaned))
    return vars_found


def math_symbol_gate(tex: str, report: Report) -> None:
    body_offset = tex.split(r"\begin{document}", 1)[0].count("\n") if r"\begin{document}" in tex else 0
    cleaned = _strip_comments_and_code(tex)
    missing_lists = []
    for match in DISPLAY_MATH_RE.finditer(cleaned):
        expr = match.group(1) if match.group(1) is not None else (match.group(2) or "")
        vars_found = _math_variables(expr)
        if len(vars_found) < 2:
            continue
        tail = cleaned[match.end(): match.end() + 700]
        if r"\begin{itemize}" in tail or any(cue in tail for cue in SYMBOL_CUE_WORDS):
            continue
        line_no = body_offset + cleaned.count("\n", 0, match.start()) + 1
        missing_lists.append(f"line {line_no}: {len(vars_found)} symbols ({', '.join(sorted(vars_found)[:5])})")
    for msg in missing_lists[:8]:
        print("  MATH_SYM", msg)
    report.emit("PASS" if not missing_lists else "FAIL",
                "display math symbol lists present" if not missing_lists else f"{len(missing_lists)} multi-symbol display math block(s) missing symbol explanations")


def web_gate(workdir: Path, tex_path: Path, report: Report) -> None:
    if not tex_path.exists():
        report.emit("FAIL", "web conversion check (notes.tex missing)")
        return
    import importlib.util
    import tempfile
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import web_notes
    try:
        web_notes.prepare_tex(tex_path.read_text(encoding="utf-8"))
        if shutil.which("pandoc") and importlib.util.find_spec("bs4") is not None:
            with tempfile.TemporaryDirectory() as tmp:
                web_notes.convert(
                    tex_path,
                    workdir,
                    Path(tmp),
                    {},
                    {"id": "check", "title": "check", "source_url": "", "sha256": "check"},
                    review=True,
                )
        report.emit("PASS", "web conversion preflight")
    except Exception as error:
        report.emit("FAIL", f"web conversion preflight: {error}")


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workdir", default=".")
    parser.add_argument("--tex", default="notes.tex")
    parser.add_argument("--log", default="notes.log")
    parser.add_argument("--pdf", default="notes.pdf")
    parser.add_argument("--pdf-text", default=None, help="pdftotext output (pages separated by form feeds)")
    parser.add_argument("--overfull-pt", type=float, default=10.0)
    parser.add_argument("--skip-pdf", action="store_true")
    parser.add_argument("--skip-log", action="store_true")
    parser.add_argument("--check-web", action="store_true", help="verify TeX also passes web_notes conversion")
    args = parser.parse_args(argv)

    workdir = Path(args.workdir).resolve()
    report = Report()
    density_gate(workdir, report)
    artifact_gate(workdir, report)
    layout_gate(workdir, report)
    tex_path = workdir / args.tex
    if not args.skip_log:
        log_gate(workdir / args.log, args.overfull_pt, report)
    if tex_path.exists():
        tex = tex_path.read_text(encoding="utf-8")
        meta_path = workdir / "metadata.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        duration_sec = float(meta.get("duration") or 0)
        pages = None if args.skip_pdf else pdf_pages(workdir / args.pdf, Path(args.pdf_text) if args.pdf_text else None)
        figure_gate(workdir, tex, pages, report, duration_sec=duration_sec)
        prose_hygiene_gate(tex, report)
        math_symbol_gate(tex, report)
    if args.check_web:
        web_gate(workdir, tex_path, report)
    print("OVERALL", "PASS" if report.ok else "FAIL")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
