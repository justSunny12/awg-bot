"""Файл секретов не читается — раздела `bot` в документе нет (бот шлюза не трогается), отказ слышен: одно
предупреждение на одну и ту же ошибку, сколько бы документов ни собиралось.

Цена ошибки: отказ файла секретов немой — шлюз без токена, а в журнале ничего; или журнал забит строкой на каждый
такт документа.
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.secretfile import EnvFile
from awgbot.agent.slots.cfg import desired

from .._make import TOKEN


def test_an_unread_secrets_file_drops_the_bot_section_and_warns_once(w, monkeypatch, caplog):
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN, None)
    real = EnvFile.get

    def get(self, name):
        if name == "GW_BOT_TOKEN_1":
            raise OSError("DUMMY: файл секретов не читается")
        return real(self, name)
    monkeypatch.setattr(EnvFile, "get", get)
    ctx = w.built.api._ctx
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.slots"):
        for _ in range(2):
            with ctx.store.snapshot():
                assert desired.want(ctx, ctx.store.rows.get(1)).sections.get("bot") is None
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name == "awgbot.agent.slots"]
    assert len(warned) == 1, [r.getMessage() for r in warned]
