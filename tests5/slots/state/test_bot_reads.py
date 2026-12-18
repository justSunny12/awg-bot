"""Чтения канала, сборка документа и такт хвостов обходятся без файла секретов."""
from types import SimpleNamespace

import pytest

from awgbot.agent.backups import _prints
from awgbot.agent.kernel.secretfile import EnvFile
from awgbot.agent.slots.cfg import desired

from ..cfg._make import ADAPTERS, Sess


@pytest.fixture
def no_secrets(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("слоты обратились к файлу секретов")
    for name in ("get", "items", "put", "drop"):
        monkeypatch.setattr(EnvFile, name, forbidden)


@pytest.mark.parametrize("adapters", [ADAPTERS, []], ids=["telegram", "none"])
def test_channel_and_document_do_not_read_secrets(w, no_secrets, adapters):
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


def test_the_tail_tick_does_not_read_or_remove_secrets(w, no_secrets):
    w.usable_slot(1)
    w.tick("slots.links")
    assert w.slots.get(1).id == 1


def test_backup_prints_do_not_read_secrets(w, no_secrets):
    w.usable_slot(1)
    prints = _prints.current(SimpleNamespace(slots=w.slots, configs=None))
    assert "token" not in prints["slots"]["1"]
