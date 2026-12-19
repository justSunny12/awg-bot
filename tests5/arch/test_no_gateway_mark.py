"""Пометки устройства шлюзом нет ни на одной стороне: ни слова канала, ни токена `GW1`, ни ключа нонсов, ни обещаний
запроса пометки человеку — в коде, установщике и тестах.

Слово `claim` в остальном коде значит другое (занятие письма очереди, код приглашения участника, операции без
администратора) — сторож смотрит его только там, где жила пометка: шлюз, слоты сервера, провод.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "awgbot"
EVERY_DIR = (ROOT, REPO / "install", REPO / "tests5")
SKIP = frozenset({
    Path(__file__).resolve(),                                 # сам сторож называет слова, которых нет
    # снимок ключей живых хостов 4.2.0 — вход разовой миграции данных, а не код: прежнее имя ключа в нём — факт
    REPO / "tests5" / "fixtures" / "live_state_keys.txt",
    REPO / "tests5" / "fixtures" / "db420" / "state_keys.txt",              # то же — с кода тега
})
MARK_PARTS = ("agent/gw", "agent/slots", "agent/wire")
# программа переноса обязана узнать и этот ключ 4.2.0 (опись) и назвать его остающимся (правила) — по строке, не больше
LISTED = (ROOT / "upgrade42" / "catalog" / "state.py", ROOT / "upgrade42" / "rules" / "st_slots.py")
LISTED_KEY = '"gw_claim_nonces"'
EVERYWHERE = re.compile(r"GW1|gw_claim_nonces|gw1_token|токен(?:а|е|у|ом)? пометки|запрос ушёл по каналу")
CLAIM = re.compile(r"(?<![a-z])claim", re.IGNORECASE)


def _files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*") if p.is_file() and p.suffix in (".py", ".toml", ".sh", ".txt")
                  and p.resolve() not in SKIP)


def test_no_mark_token_and_no_nonce_key_anywhere():
    found = [f"{p.relative_to(REPO)}:{n}" for base in EVERY_DIR for p in _files(base)
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if EVERYWHERE.search(line if p not in LISTED else line.replace(LISTED_KEY, "", 1))]
    assert found == []


def test_no_claim_word_where_the_mark_lived():
    found = [f"{p.relative_to(ROOT)}:{n}" for part in MARK_PARTS for p in _files(ROOT / part)
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if CLAIM.search(line)]
    assert found == []
