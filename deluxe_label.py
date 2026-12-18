"""Portable label editor, batch API and dry-run CLI."""

import argparse
import csv
import json
import re
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from labels.layout import Design, Media, render
from labels.zebra import compile_zpl, dispatch


def save(path, m, d):
    media = asdict(m)
    if m.is_lab_stock and m.top == Media().top:
        del media["top"]  # Follow the installed stock calibration when reopened.
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(dict(version=2, media=media, design=asdict(d)), indent=2), encoding="utf8"
    )


def load(path):
    obj = json.loads(Path(path).read_text(encoding="utf8"))
    m = Media(**obj["media"])
    m.check()
    if "version" not in obj and m.is_lab_stock and m.top in (40, 64):
        m = replace(m, top=Media().top)
    return m, Design(**obj.get("design", {}))


def records(path):
    if not path:
        return [{}]
    if str(path).lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = list(wb.active.values)
        finally:
            wb.close()
    else:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
    if not rows:
        raise ValueError("Empty batch")
    keys = [str(k or "").strip() for k in rows[0]]
    if "" in keys or len(set(keys)) != len(keys):
        raise ValueError("Provide unique column headings")
    result = [
        dict(zip(keys, ["" if v is None else str(v) for v in row], strict=True))
        for row in rows[1:]
        if any(v is not None and v != "" for v in row)
    ]
    if not result:
        raise ValueError("No batch rows")
    return result


def prepare(m, d, rows, copies=1):
    now = datetime.now()
    result = []
    for i, row in enumerate(rows):

        def token(match):
            key = match[1]
            if key == "DATE":
                return now.strftime("%Y-%m-%d")
            if key == "TIME":
                return now.strftime("%H:%M")
            if re.fullmatch(r"SEQ:\d{1,12}", key):
                return str(int(key[4:]) + i).zfill(len(key) - 4)
            if key not in row:
                raise ValueError(f"Unknown column {{{key}}}")
            return row[key]

        def expand(s):
            return re.sub(r"\{([^{}]+)\}", token, s)

        try:
            proof = render(m, replace(d, text=expand(d.text), data=expand(d.data)))
            result.append((proof, compile_zpl(m, proof, copies)))
        except Exception as exc:
            raise ValueError(f"Row {i+1} – {exc}") from exc
    return result


def export(batch, path):
    base = Path(path).with_suffix("")
    base.parent.mkdir(parents=True, exist_ok=True)
    for i, (proof, _) in enumerate(batch, 1):
        proof.image.save(str(base) + (f"-{i:03}" if len(batch) > 1 else "") + ".png")
    Path(str(base) + ".zpl").write_bytes(b"".join(job for _, job in batch))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--template")
    p.add_argument("--save-template")
    p.add_argument("--size", help="WIDTHxHEIGHT in inches, or append mm")
    p.add_argument("--lines", nargs="+")
    p.add_argument("--batch")
    p.add_argument("--copies", type=int, default=1)
    p.add_argument("--output", default="outputs/deluxe")
    p.add_argument("--ip", default="192.168.4.113")
    p.add_argument("--timeout", type=float, default=3)
    p.add_argument("--gui", action="store_true")
    actions = p.add_mutually_exclusive_group()
    actions.add_argument("--print", action="store_true")
    actions.add_argument("--dry-run", action="store_true")
    for key in (
        "dpi",
        "margin",
        "top",
        "darkness",
        "speed",
        "rotation",
        "header",
        "points",
        "minimum",
    ):
        p.add_argument("--" + key, type=int)
    for key in (
        "sensing",
        "font",
        "header_font",
        "align",
        "border",
        "icon",
        "code",
        "data",
    ):
        p.add_argument("--" + key.replace("_", "-"))
    p.add_argument("--mode", choices=["best", "uniform", "header", "wrap", "custom"])
    p.add_argument("--dither", action="store_true", default=None)
    args = p.parse_args()
    try:
        m, d = load(args.template) if args.template else (Media(), Design())
        if args.size:
            stock = Media.measured(args.size, args.dpi or m.dpi)
            m = replace(m, width=stock.width, height=stock.height, top=0)

        def update(obj):
            return replace(
                obj,
                **{
                    k: vars(args)[k]
                    for k in asdict(obj)
                    if vars(args).get(k) is not None
                },
            )

        m, d = update(m), update(d)
        if args.lines:
            d = replace(d, text="\n".join(args.lines))
        rows = records(args.batch)
        if args.gui or not any(
            [
                args.lines,
                args.template,
                args.batch,
                args.icon,
                args.code,
                args.print,
                args.dry_run,
            ]
        ):
            from labels.editor import launch

            launch(m, d, args, rows)
            return
        batch = prepare(m, d, rows, args.copies)
        export(batch, args.output)
        if args.save_template:
            save(args.save_template, m, d)
        print(f"{len(batch)} preview(s) and ZPL at {args.output}", batch[0][0].warning)
        if args.print:
            print(dispatch([job for _, job in batch], args.ip, args.timeout))
    except Exception as exc:
        p.error(str(exc))


if __name__ == "__main__":
    import sys

    sys.modules["deluxe_label"] = sys.modules[__name__]
    main()
