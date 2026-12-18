"""Чтения канала, сборка документа и отпечатки копии без токенов ботов шлюзов."""
from types import SimpleNamespace

import pytest

from awgbot.agent.backups import _prints
from awgbot.agent.slots.cfg import desired

from ..cfg._make import ADAPTERS, Sess


@pytest.mark.parametrize("adapters", [ADAPTERS, []], ids=["telegram", "none"])
def test_channel_and_document_have_no_bot_token(w, adapters):
    w.usable_slot(1)
    s = Sess(w, 1)
    s.snap(adapters=adapters)
    s.settle()
    assert not hasattr(w.slots.channel(1), "bot")
    ctx = w.built.api._ctx
    assert not hasattr(ctx, "secrets")
    with ctx.store.snapshot():
        want = desired.want(ctx, ctx.store.rows.get(1))
    assert "bot" not in want.sections


def test_backup_prints_have_no_bot_token(w):
    w.usable_slot(1)
    prints = _prints.current(SimpleNamespace(slots=w.slots, configs=None))
    assert "token" not in prints["slots"]["1"]
