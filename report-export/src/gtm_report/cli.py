"""gtm-report <run.json> [--format pdf,docx,md] [--out DIR]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .model import build_blocks, load_report
from .render import to_docx, to_markdown, to_pdf


def export(report: Path, formats: list[str], out: Path) -> list[Path]:
    d = load_report(report)
    blocks = build_blocks(d)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"gtm-plan-{d['run_id']}"
    made: list[Path] = []
    for fmt in formats:
        p = out / f"{stem}.{fmt}"
        if fmt == "md":
            p.write_text(to_markdown(blocks), encoding="utf-8")
        elif fmt == "pdf":
            to_pdf(blocks, p)
        elif fmt == "docx":
            to_docx(blocks, p)
        else:
            raise SystemExit(f"unknown format: {fmt}")
        made.append(p)
    return made


def main() -> None:
    ap = argparse.ArgumentParser(prog="gtm-report")
    ap.add_argument("report", type=Path, help="run report JSON")
    ap.add_argument("--format", default="pdf,docx,md")
    ap.add_argument("--out", type=Path, default=Path("../output/generated-reports"))
    a = ap.parse_args()
    try:
        for p in export(a.report, [f.strip() for f in a.format.split(",")], a.out):
            print(f"wrote {p} ({p.stat().st_size} bytes)")
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
