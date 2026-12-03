"""Файл секретов не читается — раздела `bot` в документе нет (бот шлюза не трогается), отказ слышен: одно
предупреждение на одну и ту же ошибку, сколько бы документов ни собиралось.

Цена ошибки: отказ файла секретов немой — шлюз без токена, а в журнале ничего; или журнал забит строкой на каждый
такт документа.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.secretfile import EnvFile
from awgbot.agent.slots.cfg import desired
from awgbot.agent.slots.model import SlotId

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


def test_a_secrets_file_not_in_utf8_drops_only_the_bot_section_and_warns_once(w, caplog):
    """Байт не UTF-8 в файле секретов — тот же отказ чтения: документ едет без раздела `bot`, а не не едет вовсе."""
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN, None)
    with open(w.secrets_path, "ab") as fh:
        fh.write(b"# \xff\n")
    ctx = w.built.api._ctx
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.slots"):
        for _ in range(3):
            with ctx.store.snapshot():
                want = desired.want(ctx, ctx.store.rows.get(1))
            assert want.sections.get("bot") is None
            assert want.sections.get("env") is not None, "документ без токена не собран"
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name == "awgbot.agent.slots"]
    assert len(warned) == 1, [r.getMessage() for r in warned]


def test_an_error_of_the_code_at_the_token_read_is_not_taken_for_an_unread_file(w, monkeypatch):
    """Отказ чтения — «токена нет»; исключение не из чтения — ошибка кода: его не глотают."""
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN, None)
    real = EnvFile.get

    def get(self, name):
        if name == "GW_BOT_TOKEN_1":
            raise RuntimeError("DUMMY")
        return real(self, name)
    monkeypatch.setattr(EnvFile, "get", get)
    with pytest.raises(RuntimeError):
        w.built.api._ctx.parts.bot.pushed(SlotId(1))
