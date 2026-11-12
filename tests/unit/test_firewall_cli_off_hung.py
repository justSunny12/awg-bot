"""Аварийный `awg-bot firewall off`, когда служба приняла запрос и молчит, и срок ожидания
службы командой перед проверкой входа.

- агент принял выключение и не ответил в срок — одна попытка, без повторов под тем же
  ключом: отказ словами, что делать (остановить службу и повторить `off`), код 1; рычаг
  без службы при живом, но молчащем агенте не тянется;
- обрыв после отправки по-прежнему повторяется под тем же ключом; прочие команды после
  срока ответа повторяют, как прежде;
- срок ожидания службы перед проверкой входа — не меньше наихудшего старта службы до
  сокета (с запасом на запросы к Bot API по их наихудшему сроку).

Цена ошибки: вход заперт, администратор в консоли хостера, а `off` молчит четыре срока
ответа подряд и кончается словами, из которых не понять, что делать дальше; мастер
установщика, переставший ждать службу раньше, чем она подняла сокет, оставляет хост
без фильтра входа.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import RemoteError
from tests import fwcli_scenarios as sc
from tests import fwcliworld as W
from tools import firewall_trial

pytestmark = pytest.mark.unit


@pytest.fixture()
def world(monkeypatch, tmp_path):
    make, close = W.maker(monkeypatch, tmp_path)
    yield make
    close()


def _hung(w, method: str) -> list[str]:
    """Агент принимает `method` и не отвечает в срок — каждый раз."""
    real = w.wire.call
    asked: list[str] = []

    def call(m, params=None, **kw):
        if m == method:
            asked.append(kw.get("idem") or "")
            w.wire.seen.append(m)
            raise RemoteError("timeout", {"op": m}, via="agent")
        return real(m, params, **kw)
    w.wire.call = call
    return asked


def test_off_with_an_agent_that_does_not_answer_tries_once_and_says_what_to_do(world, monkeypatch, capsys):
    from tools import firewall_lever
    w = world(enabled=True, allow=[sc.A])
    monkeypatch.setattr(firewall_lever, "off", lambda: pytest.fail("рычаг при живом агенте"))
    asked = _hung(w, "firewall.disable")
    rc, out = W.run(w, ["off"], capsys)
    assert rc == 1 and len(asked) == 1, (asked, out)
    assert out.rstrip("\n") == f"[ОШИБКА] {firewall_trial.off_hung()}", out
    assert w.store["app.firewall.enabled"] is True


def test_other_commands_still_repeat_after_a_timeout(world, capsys):
    w = world(enabled=True, allow=[sc.A])
    asked = _hung(w, "firewall.rollback")
    rc, _out = W.run(w, ["rollback"], capsys)
    assert rc == 1 and len(asked) == 4 and len(set(asked)) == 1, asked


def test_off_after_a_lost_answer_still_repeats_under_the_same_key(world, capsys):
    w = world(enabled=True, allow=[sc.A])
    w.wire.lose = "firewall.disable"
    rc, _out = W.run(w, ["off"], capsys)
    assert rc == 0 and w.wire.seen == ["firewall.disable", "firewall.disable"]
    assert w.store["app.firewall.enabled"] is False


def test_the_wait_for_the_service_covers_its_worst_start():
    from awgbot.runtime import tgexec
    local_start = 60                                      # база, шаги схемы, сборка, отпечаток поставки
    margin = 2                                            # запросы к Bot API про запас, по наихудшему сроку
    assert firewall_trial.READY_WAIT >= local_start + margin * tgexec.REQUEST_MAX_S
