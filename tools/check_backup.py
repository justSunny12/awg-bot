#!/usr/bin/env python3
"""
check_backup.py — сторож метки бэкапа для `awg-bot restore`, до остановки
сервиса: правило приёма копии (domain/backup/meta.accept) — роль сервера,
какая в копии база (по заголовку state/bot.db, а не по метке), версия по линии,
то же поколение AmneziaWG.

    python -m tools.check_backup --meta /tmp/x/state/backup-meta.json [--db /tmp/x/state/bot.db]

--db — база копии; без него — bot.db рядом с меткой. Код 0 — годится; копия
выпуска 4.x, чья база проходит шаг схемы, печатает «step1» (его делает
`tools.restore_merge --migrate`); 1 — нет, причина в stderr (без HTML).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

STEP1 = "step1"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="сторож метки бэкапа awg-bot")
    ap.add_argument("--meta", required=True, help="state/backup-meta.json распакованного бэкапа")
    ap.add_argument("--db", help="state/bot.db распакованного бэкапа (по умолчанию — рядом с меткой)")
    args = ap.parse_args(argv)
    from awgbot.domain.backup import meta
    try:
        with open(args.meta, encoding="utf-8") as f:
            label = json.load(f)
    except (OSError, ValueError):
        label = None
    path = args.db or os.path.join(os.path.dirname(os.path.abspath(args.meta)), "bot.db")
    try:
        with open(path, "rb") as f:
            db: bytes | None = f.read()
    except OSError:
        db = None
    got = meta.accept(label, chat=False, db=db)
    err = meta.words(got)
    if err:
        print(err, file=sys.stderr)
        return 1
    if got.step1:
        print(STEP1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
