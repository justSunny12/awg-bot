"""Пометки устройства шлюзом нет ни на одной стороне: ни слова канала, ни токена `GW1`, ни ключа нонсов.

Слово `claim` в остальном коде значит другое (занятие письма очереди, код приглашения участника, операции без
администратора) — сторож смотрит его только там, где жила пометка: шлюз, слоты сервера, провод.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "awgbot"
MARK_PARTS = ("agent/gw", "agent/slots", "agent/wire")
EVERYWHERE = re.compile(r"GW1|gw_claim_nonces|gw1_token")
CLAIM = re.compile(r"(?<![a-z])claim", re.IGNORECASE)


def _files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*") if p.is_file() and p.suffix in (".py", ".toml", ".sh", ".txt"))


def test_no_mark_token_and_no_nonce_key_anywhere():
    found = [f"{p.relative_to(ROOT)}:{n}" for p in _files(ROOT)
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if EVERYWHERE.search(line)]
    assert found == []


def test_no_claim_word_where_the_mark_lived():
    found = [f"{p.relative_to(ROOT)}:{n}" for part in MARK_PARTS for p in _files(ROOT / part)
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if CLAIM.search(line)]
    assert found == []
