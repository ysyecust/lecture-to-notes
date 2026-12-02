#!/usr/bin/env python3
"""
Numerical-claim ledger: extract every number the lecture states, then check the notes.

The model should not be the one deciding which numbers exist in the source. This
script builds `numerical_claims.tsv` from the subtitle track (and optional OCR
tracks of on-screen text) so the writer only has to discharge each row.

Subcommands:
    extract audio.srt [--ocr hardsubs.srt ...] --out numerical_claims.tsv
        Columns: claim \t value \t source_time \t in_notes (left empty).
    check numerical_claims.tsv notes.tex [--write]
        Fill `in_notes` with yes/no by loose matching against the LaTeX body
        (spacing macros, math delimiters, and unit macros are stripped first).
        Exit 1 when any row is `no`.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

UNITS = (
    r"纳米|微米|毫米|厘米|英寸|英尺|公里|千米|埃|摄氏度|℃|度|倍|亿美元|亿元|万美元|万元|亿|万|千|百|美元|元|"
    r"年|个月|月|天|小时|分钟|秒|毫秒|层|步|种|片|吨|克|公斤|千克|米|寸|次|张|台|颗|位|条|款|家|人|"
    r"%|％|nm|μm|um|mm|cm|km|GHz|MHz|kHz|Hz|TB|GB|MB|KB|ms|K|W|kW|MW|V|A|mA|ppm|ppb|x|X|×"
)
UNIT_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "纳米": ("纳米", "nm"),
    "nm": ("纳米", "nm"),
    "微米": ("微米", "μm", "um"),
    "μm": ("微米", "μm", "um"),
    "um": ("微米", "μm", "um"),
    "毫米": ("毫米", "mm"),
    "mm": ("毫米", "mm"),
    "厘米": ("厘米", "cm"),
    "cm": ("厘米", "cm"),
    "公里": ("公里", "千米", "km"),
    "千米": ("公里", "千米", "km"),
    "km": ("公里", "千米", "km"),
    "英寸": ("英寸", "寸", "inch", "in"),
    "寸": ("英寸", "寸", "inch", "in"),
    "英尺": ("英尺", "ft"),
    "埃": ("埃", "Å", "angstrom", "AA"),
    "摄氏度": ("摄氏度", "℃", "度", "°C", "C"),
    "℃": ("摄氏度", "℃", "度", "°C", "C"),
    "度": ("摄氏度", "℃", "度", "°C", "C"),
    "倍": ("倍", "x", "X", "×"),
    "x": ("倍", "x", "X", "×"),
    "X": ("倍", "x", "X", "×"),
    "×": ("倍", "x", "X", "×"),
    "亿美元": ("亿美元", "亿"),
    "亿元": ("亿元", "亿"),
    "万美元": ("万美元", "万"),
    "万元": ("万元", "万"),
    "亿": ("亿", "亿元", "亿美元"),
    "万": ("万", "万元", "万美元"),
    "千": ("千", "k", "K"),
    "百": ("百",),
    "美元": ("美元", "$", "USD"),
    "元": ("元", "块", "RMB", "CNY"),
    "年": ("年",),
    "个月": ("个月", "月"),
    "月": ("个月", "月"),
    "天": ("天", "日"),
    "小时": ("小时", "h", "hr", "hrs"),
    "分钟": ("分钟", "分", "min"),
    "秒": ("秒", "s", "sec"),
    "毫秒": ("毫秒", "ms"),
    "ms": ("毫秒", "ms"),
    "米": ("米", "m"),
    "吨": ("吨", "t"),
    "公斤": ("公斤", "千克", "kg"),
    "千克": ("公斤", "千克", "kg"),
    "克": ("克", "g"),
    "%": ("%", "％", "百分比", "百分之"),
    "％": ("%", "％", "百分比", "百分之"),
    "KB": ("KB", "KiB", "K"),
    "MB": ("MB", "MiB", "M"),
    "GB": ("GB", "GiB", "G"),
    "TB": ("TB", "TiB", "T"),
    "Hz": ("Hz",),
    "kHz": ("kHz",),
    "MHz": ("MHz",),
    "GHz": ("GHz",),
    "K": ("K", "开尔文"),
    "W": ("W", "瓦"),
    "kW": ("kW", "千瓦"),
    "MW": ("MW", "兆瓦"),
    "V": ("V", "伏"),
    "A": ("A", "安"),
    "mA": ("mA", "毫安"),
    "ppm": ("ppm",),
    "ppb": ("ppb",),
}
NUMBER = r"\d+(?:[.,]\d+)*"
CLAIM_RE = re.compile(
    rf"({NUMBER}(?:\s*[-–~到至]\s*{NUMBER})?)\s*({UNITS})(?![A-Za-z])"
)
TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->")
HEADER = "claim\tvalue\tsource_time\tin_notes"


def parse_srt(text: str) -> list[tuple[float, str]]:
    entries = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line for line in block.split("\n") if line.strip()]
        if len(lines) < 2:
            continue
        match = TIME_RE.search(lines[1]) or TIME_RE.search(lines[0])
        if not match:
            continue
        h, m, s, ms = (int(x) for x in match.groups())
        body_index = 2 if TIME_RE.search(lines[1]) else 1
        body = " ".join(lines[body_index:]).strip()
        if body:
            entries.append((h * 3600 + m * 60 + s + ms / 1000, body))
    return entries


def _mmss(seconds: float) -> str:
    total = int(seconds)
    if total >= 3600:
        return f"{total // 3600}:{total % 3600 // 60:02d}:{total % 60:02d}"
    return f"{total // 60:02d}:{total % 60:02d}"


def extract_claims(entries: list[tuple[float, str]]) -> list[dict]:
    """Return one row per distinct (value, unit) with the first context it appears in."""
    rows = []
    seen = set()
    for seconds, text in entries:
        for match in CLAIM_RE.finditer(text):
            value, unit = match.group(1), match.group(2)
            value = re.sub(r"\s+", "", value)
            key = (value, unit)
            if key in seen:
                continue
            # Bare small counts (1个, 2种…) are structure, not claims.
            if unit in {"个", "种", "步", "层", "片", "次", "张", "台", "颗", "位", "条", "款", "家", "人", "月", "天"} \
                    and re.fullmatch(r"\d", value):
                continue
            seen.add(key)
            start = max(0, match.start() - 14)
            end = min(len(text), match.end() + 14)
            context = text[start:end].strip()
            rows.append({"claim": context, "value": f"{value}{unit}", "source_time": _mmss(seconds), "in_notes": ""})
    return rows


def format_tsv(rows: list[dict]) -> str:
    lines = [HEADER]
    for row in rows:
        lines.append("\t".join(row.get(k, "") for k in ("claim", "value", "source_time", "in_notes")))
    return "\n".join(lines) + "\n"


def parse_tsv(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines()[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        parts += [""] * (4 - len(parts))
        rows.append(dict(zip(("claim", "value", "source_time", "in_notes"), parts[:4])))
    return rows


def flatten_tex(tex: str) -> str:
    """Strip LaTeX spacing, math delimiters, and unit macros so numbers compare as text."""
    body = tex.split(r"\begin{document}", 1)[1] if r"\begin{document}" in tex else tex
    body = re.sub(r"(?<!\\)%[^\n]*", "", body)
    body = re.sub(r"\\(?:,|;|!|quad|qquad|thinspace)", "", body)
    body = re.sub(r"(?:\^\s*)?\\circ\s*(?:\\(?:mathrm|text)\{C\}|C(?![A-Za-z]))", "℃", body)
    body = re.sub(r"\\(?:degC|celsius)(?![A-Za-z])", "℃", body)
    body = re.sub(r"\\(?:angstrom|AA)(?![A-Za-z])", "Å", body)
    body = re.sub(r"\\(?:um|micro)(?![A-Za-z])", "μm", body)
    body = re.sub(r"\\nm(?![A-Za-z])", "nm", body)
    body = re.sub(r"\\(?:mathrm|text|textbf|textit|emph|mathbf|si|SI|num)\{([^{}]*)\}", r"\1", body)
    body = re.sub(r"\\%", "%", body)
    body = re.sub(r"[\$\{\}\^_~\\]", "", body)
    body = body.translate(str.maketrans("０１２３４５６７８９．", "0123456789."))
    return re.sub(r"\s+", "", body)


def numbers_in(value: str) -> list[str]:
    return re.findall(r"\d+(?:[.,]\d+)*", value)


def _num_regex(num: str) -> re.Pattern[str]:
    plain = num.replace(",", "")
    variants = {num, plain}
    if re.fullmatch(r"\d{4,}", plain):
        variants.add(f"{int(plain):,}")
    alts = "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))
    return re.compile(rf"(?<![\d.])(?:{alts})(?!(?:\.\d|\d))")


_CONNECTOR_RE = re.compile(r"^[0-9/.,\-–~到至与和、()（）多余几]*$")


def _unit_matches_adjacent(tail: str, equivalents: tuple[str, ...]) -> bool:
    for token in equivalents:
        if token.isascii() and token.isalpha():
            m = re.search(rf"(?<![A-Za-z]){re.escape(token)}(?![A-Za-z])", tail)
            if m and _CONNECTOR_RE.match(tail[:m.start()]):
                return True
        else:
            idx = tail.find(token)
            if idx != -1 and _CONNECTOR_RE.match(tail[:idx]):
                return True
    return False


def claim_in_notes(value: str, flat: str) -> bool:
    """Every number of the claim must appear in the flattened notes text with an adjacent equivalent unit."""
    cleaned = value.strip()
    match = CLAIM_RE.fullmatch(cleaned)
    unit = match.group(2) if match else ""
    nums = numbers_in(match.group(1) if match else cleaned)
    if not nums:
        return False

    equivalents = UNIT_EQUIVALENTS.get(unit, (unit,) if unit else ())
    if len(nums) == 1:
        num_pat = _num_regex(nums[0])
        for hit in num_pat.finditer(flat):
            if not equivalents:
                return True
            tail = flat[hit.end(): hit.end() + 16]
            head = flat[max(0, hit.start() - 4): hit.start()] if unit in {"%", "％", "美元"} else ""
            if _unit_matches_adjacent(tail, equivalents) or (head and any(t in head for t in equivalents)):
                return True
        return False

    first_pat = _num_regex(nums[0])
    second_pat = _num_regex(nums[-1])
    for hit1 in first_pat.finditer(flat):
        between = flat[hit1.end(): hit1.end() + 16]
        hit2 = second_pat.search(between)
        if not hit2 or not _CONNECTOR_RE.match(between[:hit2.start()]):
            continue
        if not equivalents:
            return True
        tail_start = hit1.end() + hit2.end()
        if _unit_matches_adjacent(flat[tail_start: tail_start + 16], equivalents):
            return True
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_extract = sub.add_parser("extract")
    p_extract.add_argument("srt")
    p_extract.add_argument("--ocr", nargs="*", default=[], help="additional SRT tracks (hard-sub OCR, slide OCR)")
    p_extract.add_argument("--out", required=True)
    p_check = sub.add_parser("check")
    p_check.add_argument("tsv")
    p_check.add_argument("tex")
    p_check.add_argument("--write", action="store_true", help="rewrite the TSV with in_notes filled")
    args = parser.parse_args(argv)

    if args.command == "extract":
        entries = parse_srt(Path(args.srt).read_text(encoding="utf-8"))
        for extra in args.ocr:
            entries += parse_srt(Path(extra).read_text(encoding="utf-8"))
        entries.sort(key=lambda e: e[0])
        rows = extract_claims(entries)
        Path(args.out).write_text(format_tsv(rows), encoding="utf-8")
        print(f"claims={len(rows)} out={args.out}")
        return 0

    rows = parse_tsv(Path(args.tsv).read_text(encoding="utf-8"))
    flat = flatten_tex(Path(args.tex).read_text(encoding="utf-8"))
    missing = []
    for row in rows:
        ok = claim_in_notes(row["value"], flat)
        row["in_notes"] = "yes" if ok else "no"
        if not ok:
            missing.append(row)
    if args.write:
        Path(args.tsv).write_text(format_tsv(rows), encoding="utf-8")
    print(f"claims={len(rows)} in_notes={len(rows) - len(missing)} missing={len(missing)}")
    for row in missing:
        print(f"  MISSING [{row['source_time']}] {row['value']}  ← {row['claim']}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
