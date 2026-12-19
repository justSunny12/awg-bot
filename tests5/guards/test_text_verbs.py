"""Текст зовёт только существующую команду терминала: каждое `awg-bot <глагол>` в коде, скриптах поставки и README —
глагол, который разбирает `awg-bot.sh` (блок `case "$VERB"`, служебные `__…` не в счёт).

Цена ошибки: уведомление, карточка или подсказка велят набрать на хосте команду, которой нет («неизвестная
команда»), — человек в аварии остаётся без пути; так в текстах жили `awg-bot ask`, `events` и `call` после того, как
глаголы ушли из разбора.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "awg-bot.sh"
# `awg-bot <глагол>`: не часть пути или имени (`awg-bot.sh`, `/opt/awg-bot`), не префикс журнала `[awg-bot …]`;
# глагол — от двух букв (`awg-bot v<версия>` — не команда) и не имя соседнего юнита (перечень `awg-bot awg-agent`)
CALL = re.compile(r"(?<![\w/.\[-])awg-bot +(?!awg-)([a-z]{2}[a-z0-9-]*)(?![\w\]])")


def verbs() -> set[str]:
    src = SCRIPT.read_text(encoding="utf-8")
    block = src[src.index('case "$VERB" in'):]
    block = block[:block.index("\nesac")]
    got = {v.strip('"') for m in re.finditer(r"^ {4}([^\s()#][^)\s]*)\)", block, re.M) for v in m.group(1).split("|")}
    return {v for v in got if v and v != "*" and not v.startswith(("__", "-"))}


def texts() -> list[Path]:
    return sorted([*(ROOT / "awgbot").rglob("*.py"), *(ROOT / "tools").rglob("*.py"), *(ROOT / "install").rglob("*.sh"),
                   SCRIPT, ROOT / "docs" / "README-bot.md"])


def test_the_verbs_are_read_from_the_script():
    got = verbs()
    assert {"status", "update", "rollback", "repair", "restore", "admin"} <= got, sorted(got)
    assert not {"ask", "events", "call"} & got, "разбор снова знает снятый глагол — обнови сторожа"


def test_every_text_calls_an_existing_verb():
    known = verbs()
    bad = [f"{p.relative_to(ROOT)}:{i}: {m.group(0)}"
           for p in texts() for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           for m in CALL.finditer(line) if m.group(1) not in known]
    assert bad == [], "текст зовёт команду терминала, которой нет:\n" + "\n".join(bad)


def test_the_pattern_catches_a_missing_verb_and_skips_names():
    assert [m.group(1) for m in CALL.finditer("ответь: <code>sudo awg-bot ask</code>")] == ["ask"]
    for line in ("[awg-bot fwdrop] отказ", "awg-bot v5.0.0", "/opt/awg-bot status", "awg-bot.sh update",
                 "awg-bot-install.sh", "for u in awg-bot awg-agent awg-core; do"):
        assert list(CALL.finditer(line)) == [], line
