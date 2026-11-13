#!/usr/bin/env python3
"""
restore_merge.py — слияние распакованного бэкапа с текущим состоянием сервера
для `awg-bot restore` (agent/backups/merge; соседи — domain/backup/mergeports).

    python -m tools.restore_merge --migrate DIR       база копии выпуска 4.x — шагом схемы
                                                      на месте (до остановки сервиса,
                                                      в распакованной копии): тот же
                                                      шаг, что при обновлении, с
                                                      администратором из env копии;
                                                      провал — отказ с причиной
    python -m tools.restore_merge --plan DIR [--save F] план восстановления текстом
                                                      (тот же, что вопрос в чате;
                                                      --save — он же JSON)
    python -m tools.restore_merge --copy DIR [--expect F] слияние после остановки
                                                      сервиса: пишет только в DIR,
                                                      итог — DIR/restore-merge.json;
                                                      план не совпал с вопросом —
                                                      отказ
    python -m tools.restore_merge --apply-blocks FILE блокировка всем адресам из итога
                                                      (до подъёма интерфейсов и
                                                      ещё раз после, до старта
                                                      сервиса)

Коды выхода: 0 — сделано; 1 — нет (причина в stderr), живое не тронуто.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def _migrate(copy_dir: str) -> int:
    import logging
    from awgbot.agent.backups import legacy42
    from awgbot.domain.backup import meta
    from awgbot.infra.db.schema.ddl import statements
    try:
        with open(os.path.join(copy_dir, "state", "env"), "rb") as f:
            env = f.read()
    except OSError:
        env = b""
    # строки ядра о шаге — не в терминал: причину отказа печатает этот вход словами
    quiet = logging.NullHandler()
    logging.getLogger("awgbot.kernel").addHandler(quiet)
    try:
        facts = legacy42.migrate_copy(copy_dir, admin_id=legacy42.admin_number(meta.env_admin_id(env)),
                                      schema=statements())
    except Exception as e:                            # noqa: BLE001 — база копии не читается
        print(f"{meta.step_words('')}: {e}", file=sys.stderr)
        return 1
    finally:
        logging.getLogger("awgbot.kernel").removeHandler(quiet)
    if not facts.ok:
        print(meta.step_words(facts.why, facts.detail), file=sys.stderr)
        return 1
    return 0


def _plan(copy_dir: str, save: str | None = None) -> int:
    from awgbot.domain.backup import meta, plan
    from awgbot.domain.notices import backup as notices
    try:
        with open(os.path.join(copy_dir, meta.META_NAME), encoding="utf-8") as f:
            label = json.load(f)
    except (OSError, ValueError):
        label = None
    err = meta.check(label, chat=False, db=meta.copy_base(copy_dir))
    if err:
        print(err, file=sys.stderr)
        return 1
    try:
        p = plan.plan_for_dir(label, copy_dir)
    except Exception as e:                            # noqa: BLE001 — база бэкапа не читается
        print(f"план не построен: {e}", file=sys.stderr)
        return 1
    print(notices.plain(notices.restore_plan(p)))
    if save:
        with open(save, "w", encoding="utf-8") as f:
            json.dump(p.to_dict(), f, ensure_ascii=False)
    return 0


def _copy(copy_dir: str, expect: str | None = None) -> int:
    from awgbot.domain.backup import mergeports
    want = None
    if expect:
        try:
            with open(expect, encoding="utf-8") as f:
                want = json.load(f)
        except (OSError, ValueError):
            want = None
    try:
        mergeports.restore(copy_dir, expect=want)
    except mergeports.MergeError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def _blocks(path: str) -> int:
    from awgbot.infra import awg
    try:
        with open(path, encoding="utf-8") as f:
            blocked = list(json.load(f).get("blocked") or [])
    except (OSError, ValueError) as e:
        print(f"итог слияния не прочитан: {e}", file=sys.stderr)
        return 1
    bad = 0
    for ip in blocked:
        try:
            awg.block_ip(str(ip))
        except (awg.AwgError, ValueError) as e:
            print(f"DROP {ip} не наложен: {e}", file=sys.stderr)
            bad += 1
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="слияние бэкапа с текущим состоянием сервера AWG")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--migrate", metavar="DIR")
    g.add_argument("--plan", metavar="DIR")
    g.add_argument("--copy", metavar="DIR")
    g.add_argument("--apply-blocks", metavar="FILE")
    ap.add_argument("--save", metavar="FILE", help="с --plan: план — в файл (для сверки после остановки)")
    ap.add_argument("--expect", metavar="FILE", help="с --copy: план из вопроса — обязан совпасть")
    args = ap.parse_args(argv)
    if args.migrate:
        return _migrate(args.migrate)
    if args.plan:
        return _plan(args.plan, args.save)
    if args.copy:
        return _copy(args.copy, args.expect)
    return _blocks(args.apply_blocks)


if __name__ == "__main__":
    sys.exit(main())
