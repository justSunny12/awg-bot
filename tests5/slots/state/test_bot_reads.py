"""Сколько раз чтения слотов берут секрет токена бота шлюза (`GW_BOT_TOKEN_<N>`): «своего бота нет» и «кто бот»
по снимку с адаптерами — без секрета; документ берёт токен один раз.

Цена ошибки: файл секретов читается на каждом снимке, каждом ответе шлюза и каждом чтении канала — ради поля, которое
и так знает снимок.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.secretfile import EnvFile
from awgbot.agent.slots import model as m
from awgbot.agent.slots.cfg import desired
from awgbot.agent.wire.gwchan import doc

from .._make import TOKEN
from ..cfg._make import ADAPTERS, Sess
from ..join._make import GW_ME

NAME = "GW_BOT_TOKEN_1"


def _counted(monkeypatch) -> list[str]:
    got: list[str] = []
    real = EnvFile.get

    def get(self, name):
        if name == NAME:
            got.append(name)
        return real(self, name)
    monkeypatch.setattr(EnvFile, "get", get)
    return got


@pytest.mark.parametrize("adapters", [ADAPTERS, []], ids=["telegram", "none"])
def test_the_channel_read_by_a_snapshot_with_adapters_does_not_read_the_token(w, monkeypatch, adapters):
    w.usable_slot(1)
    w.token_put(1)
    s = Sess(w, 1)
    s.snap(adapters=adapters)
    s.settle()
    got = _counted(monkeypatch)
    ch = w.slots.channel(1)
    assert ch.no_bot is (not adapters)
    assert got == [], f"чтение канала взяло секрет токена {len(got)} раз"


def test_without_a_snapshot_the_bot_is_the_one_named_at_the_token(w):
    """Снимка с адаптерами ещё не было — кто бот, по токену: «нет данных» не «бота нет»."""
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN, GW_ME)
    ch = w.slots.channel(1)
    assert (ch.no_bot, ch.bot) == (False, m.BotIdent(provider="telegram", handle=GW_ME.username, name=GW_ME.name))


def test_the_document_reads_the_token_once(w, monkeypatch):
    w.usable_slot(1)
    with w.admin_acts():
        w.slots.bot_put(1, TOKEN, None)
    got = _counted(monkeypatch)
    ctx = w.built.api._ctx
    with ctx.store.snapshot():
        want = desired.want(ctx, ctx.store.rows.get(1))
    assert want.sections.get("bot") == doc.BotSec(p="telegram", token=TOKEN)
    assert len(got) == 1, f"сборка документа взяла секрет токена {len(got)} раз"
