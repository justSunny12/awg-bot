"""Развёртывание обвязки выключило системную службу dnsmasq на адресе перехвата (предупреждение `dnsmasq_disabled`
в исходе задания): администратору — одно событие в той же транзакции, что исход, и при удаче, и при отказе позднего
шага (служба остаётся выключенной, что бы ни вышло дальше).

Цена ошибки: чужая служба на хосте выключена, а администратор об этом не узнал — строка терялась, когда исход
переписывал поздний шаг, и агент транзита предупреждений не разбирал.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import HostRefusal

from ._make import ON, seen, slot

OFF = "evt_regionalRouting_system_dnsmasq_disabled"
EVT = "evt_regionalRouting_provision"
TICK = "routing.provision"
KEY = "routing_deploy"


def _deploy(w):
    with w.as_(1):
        w.rt.provision()
    w.tick(TICK)


@pytest.mark.parametrize("end, warns, said", [
    (("ok", None, None), ("dnsmasq_disabled",), 1),
    (("refused", "link_down", "link"), ("dnsmasq_disabled",), 1),
    (("ok", None, None), (), 0),
    (("refused", "link_down", "link"), (), 0),
], ids=["done-disabled", "failed-later-disabled", "done-plain", "failed-plain"])
def test_the_system_dnsmasq_disabled_by_the_deployment_is_said_once(make, end, warns, said):
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)])
    w.route.alive = {1}
    w.route.provision_end = end
    w.route.provision_warns = warns
    _deploy(w)
    assert len(seen(w, EVT)) == 1
    assert len(seen(w, OFF)) == said
    w.tick(TICK)
    assert len(seen(w, OFF)) == said, "повтор такта сказал ещё раз"


def _meanwhile(w, during):
    """Пока задание идёт (`job.wait`), запись развёртывания меняет `during(w)`; повторный взгляд на итог из хода
    внутри него — «задание неизвестно», как после перезапуска службы хоста: такой ход судит факт."""
    host = w.route.host
    calls: list[str] = []

    def wait(id, seconds):
        calls.append(id)
        if len(calls) == 1:
            during(w)
            return w.route._wait(id, seconds)
        raise HostRefused(HostRefusal(op="job.wait", code="invalid", why="unknown", detail="DUMMY"))
    host.reset("job.wait").answer_with("job.wait", w.route._logged("job.wait", wait))


def _by_fact(w):
    w.tick(TICK)


def _cleared(w):
    w.rt._core.store.put(KEY, "")


@pytest.mark.parametrize("end", [("ok", None, None), ("refused", "link_down", "link")], ids=["done", "failed-later"])
@pytest.mark.parametrize("during, events", [(_by_fact, 1), (_cleared, 0)], ids=["settled-by-fact", "record-changed"])
def test_the_disabled_service_is_said_even_when_the_record_was_settled_meanwhile(make, end, during, events):
    """Выключение — факт хоста: запись, рассуженная за время задания фактом или сменённая иначе, его не отменяет."""
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)])
    w.route.alive = {1}
    w.route.provision_end = end
    w.route.provision_warns = ("dnsmasq_disabled",)
    _meanwhile(w, during)
    _deploy(w)
    assert len(seen(w, EVT)) == events, "исход сказан не тем числом событий"
    assert len(seen(w, OFF)) == 1
    w.tick(TICK)
    assert len(seen(w, OFF)) == 1, "повтор такта сказал ещё раз"
