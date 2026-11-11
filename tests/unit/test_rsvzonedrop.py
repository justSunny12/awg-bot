"""tools/rsvzonedrop.py — снятие гостевой зоны службой хоста для возврата на
прежнюю версию: --teardown и --wipe тем же вызовом, что у бота (infra/rsvzone).

Цена ошибки: --wipe, не позванный после отказа --teardown, — расшифрованные
данные второго сервера в хранилище гостя до перезагрузки; код 0 при отказе —
вызвавший не снимет зону скриптом напрямую.
"""
from __future__ import annotations

import pytest

from awgbot.infra import rsvzone
from tools import rsvzonedrop

pytestmark = pytest.mark.unit


def _modes(monkeypatch, fail: set[str]) -> list[str]:
    done: list[str] = []

    def step(name):
        def run() -> str:
            done.append(name)
            if name in fail:
                raise rsvzone.ZoneError(f"зона: {name} — DUMMY отказ")
            return "ok"
        return run
    monkeypatch.setattr(rsvzone, "teardown", step("teardown"))
    monkeypatch.setattr(rsvzone, "wipe", step("wipe"))
    return done


def test_both_modes_go_and_the_answer_is_zero(monkeypatch, capsys):
    done = _modes(monkeypatch, set())
    assert rsvzonedrop.main([]) == 0
    assert done == ["teardown", "wipe"] and capsys.readouterr() == ("", "")


@pytest.mark.parametrize("fail", [{"teardown"}, {"wipe"}, {"teardown", "wipe"}])
def test_a_refusal_still_wipes_and_says_why(monkeypatch, capsys, fail):
    done = _modes(monkeypatch, fail)
    assert rsvzonedrop.main([]) == 1
    assert done == ["teardown", "wipe"], "после отказа --teardown хранилище не стёрто"
    err = capsys.readouterr().err
    assert all(f"{name} — DUMMY отказ" in err for name in fail), err
