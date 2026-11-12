"""Сторож одной постановки: принятую таблицу файервола хоста ставит только
модуль файервола агента (`agent/firewall/_put.py`, через порт службы хоста).

Цена ошибки: постановка мимо модуля снимает идущую пробу и не закрывает её
запись — итог «прервано» никто не узнаёт, кнопка «Подтвердить» висит над
пробой, которой уже нет, а подтверждение в окне становится обрывом.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CALL = re.compile(r"\bhost_put\(")
# где вызов законен: сам модуль, служба хоста (её договор и исполнение), порт модуля и клиент службы хоста
ALLOWED = ("awgbot/agent/firewall/", "awgbot/core/", "awgbot/domain/services/agentports_firewall.py",
           "awgbot/infra/coreclient.py")


def _callers() -> list[str]:
    out = []
    for base in ("awgbot", "tools"):
        for path in sorted((ROOT / base).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(ALLOWED):
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if CALL.search(line):
                    out.append(f"{rel}:{n}: {line.strip()}")
    return out


def test_the_accepted_table_is_put_only_by_the_firewall_module():
    assert _callers() == [], "постановка таблицы мимо модуля файервола:\n" + "\n".join(_callers())


def test_the_guard_sees_a_call_outside_the_module(tmp_path, monkeypatch):
    """Сторож не слеп: вызов в прежнем слое он находит."""
    fake = tmp_path / "awgbot" / "infra" / "nftguard"
    fake.mkdir(parents=True)
    (fake / "apply.py").write_text("coreclient.fw().host_put(spec)\n", encoding="utf-8")
    (tmp_path / "tools").mkdir()
    (tmp_path / "awgbot" / "agent" / "firewall").mkdir(parents=True)
    (tmp_path / "awgbot" / "agent" / "firewall" / "_put.py").write_text("fw.p.core.host_put(spec)\n",
                                                                         encoding="utf-8")
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    assert _callers() == ["awgbot/infra/nftguard/apply.py:1: coreclient.fw().host_put(spec)"]
