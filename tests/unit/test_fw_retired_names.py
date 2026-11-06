"""Сторож: прежнее применение таблицы файервола из процесса бота снято.

Таблицу `inet awg_bot_guard` ставит, закрепляет и возвращает core, срок
проверки входа держит он же. Обращение к снятым именам пакета `nftguard`
(прямой `nft`, запись файла, таймер отката systemd) в коде — путь мимо core:
либо падение на первом вызове, либо две стороны, ставящие одну таблицу, и
таймер, который откатывает уже подтверждённый фильтр. Юнит прежнего таймера
отката упоминает только сторож обновления (отказ, пока таймер прежней версии
идёт).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from awgbot.infra import nftguard

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
RETIRED = ("_nft", "write_file", "check_text", "apply_text", "ensure_persistence", "rollback_armed",
           "arm_rollback", "disarm_rollback", "_set_block", "_ports", "ROLLBACK_UNIT")
UNIT = "awg-bot-fw-" + "rollback"
UNIT_ALLOWED = {"install/lib/update.sh"}


def _code_lines(path: Path):
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.lstrip().startswith("#"):
            yield n, line


def _sources():
    files = [*(ROOT / "awgbot").rglob("*.py"), *(ROOT / "tools").rglob("*.py"), *(ROOT / "install").rglob("*.sh"),
             ROOT / "awg-bot.sh"]
    return sorted(p for p in files if p.is_file())


def test_the_package_no_longer_has_the_retired_names():
    left = [n for n in RETIRED if hasattr(nftguard, n)]
    assert left == [], f"у пакета nftguard снова есть прежние имена: {left}"


def test_no_code_calls_the_retired_names():
    names = "|".join(map(re.escape, RETIRED))
    outside = re.compile(rf"\bnftguard\.({names})\b")
    inside = re.compile(rf"\b(nftguard|pkg)\.({names})\b")     # внутри пакета он сам себе — `pkg`
    bad = []
    for p in _sources():
        if p.suffix != ".py":
            continue
        rel = p.relative_to(ROOT).as_posix()
        pat = inside if rel.startswith("awgbot/infra/nftguard/") else outside
        for n, line in _code_lines(p):
            if pat.search(line):
                bad.append(f"{rel}:{n}: {line.strip()}")
    assert bad == [], "обращения к снятым именам nftguard:\n" + "\n".join(bad)


def test_the_old_rollback_timer_is_named_only_by_the_update_guard():
    bad = []
    for p in _sources():
        rel = p.relative_to(ROOT).as_posix()
        if rel in UNIT_ALLOWED:
            continue
        for n, line in _code_lines(p):
            if UNIT in line:
                bad.append(f"{rel}:{n}: {line.strip()}")
    assert bad == [], f"юнит {UNIT} вне сторожа обновления:\n" + "\n".join(bad)
    guard = (ROOT / "install/lib/update.sh").read_text(encoding="utf-8")
    assert f"systemctl is-active --quiet {UNIT}.timer" in guard, "сторож обновления больше не спрашивает таймер"
