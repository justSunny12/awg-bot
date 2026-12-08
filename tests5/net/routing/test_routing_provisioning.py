"""Доступ через шлюзы, пока обвязка разворачивается после восстановления из копии.

Свойства: пока порт `Provisioning` говорит «развёртывание не кончилось», отказ самопроверки — `why = provisioning`
без слоя и подсети, и это значение проходит провод ответа `engine`; просьба снята после удачного развёртывания —
доступ работает; снята после отказа — снова «самопроверка не прошла» со слоем; без просьбы отказ самопроверки —
прежний `selfcheck`, а прошедшая самопроверка при просьбе — «работает».

Цена ошибки: на новом сервере экран доступа минутами говорит «самопроверка не прошла» о слое, который ещё
разворачивается, — человек чинит то, что не сломано; или «разворачивается» прячет настоящую поломку после отказа.
"""
from __future__ import annotations

import json

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Engine
from awgbot.proto.codec import MethodCodec

from ._make import ON, slot


def _world(make, *, covers: bool, pending: bool):
    w = make(settings=dict(ON), slots=[slot(1, preferred=True)])
    w.route.alive = {1}
    w.nat.reset("covers").answer("covers", covers)
    w.provisioning.reset("pending").answer("pending", pending)
    return w


def _pending(w, value: bool) -> None:
    w.provisioning.reset("pending").answer("pending", value)


def _wire(value: Engine) -> Engine:
    codec = MethodCodec(routing_api.Api.engine, owner=routing_api.__name__)
    wire = json.loads(json.dumps(codec.encode_result(value)))
    back = codec.decode_result(wire)
    assert back == value and type(back) is Engine
    return back


def test_a_failing_selfcheck_while_provisioning_is_told_as_provisioning_over_the_wire(make):
    w = _world(make, covers=False, pending=True)
    with w.as_(1):
        got = _wire(w.rt.engine())
    assert (got.working, got.why, got.layer, got.net) == (False, "provisioning", None, None)


def test_without_the_ask_a_failing_selfcheck_stays_selfcheck(make):
    w = _world(make, covers=False, pending=False)
    with w.as_(1):
        got = w.rt.engine()
    assert (got.why, got.layer) == ("selfcheck", "no_nat")


def test_a_passing_selfcheck_works_even_while_the_ask_stands(make):
    w = _world(make, covers=True, pending=True)
    with w.as_(1):
        got = w.rt.engine()
    assert (got.working, got.why) == (True, None)


def test_after_a_good_provision_the_access_works(make):
    w = _world(make, covers=False, pending=True)
    with w.as_(1):
        assert w.rt.engine().why == "provisioning"
        w.nat.reset("covers").answer("covers", True)       # развёртывание поставило маскарад
        w.rt.provision()
    w.tick("routing.provision")
    with w.as_(1):
        _pending(w, False)                                 # такт снял просьбу по итогу
        got = _wire(w.rt.engine())
    assert (got.working, got.why) == (True, None)


def test_after_a_refused_provision_the_former_reason_returns(make):
    w = _world(make, covers=False, pending=True)
    w.route.provision_end = ("failed", "DUMMY", "dnsmasq")
    with w.as_(1):
        assert w.rt.engine().why == "provisioning"
        w.rt.provision()
    w.tick("routing.provision")
    with w.as_(1):
        _pending(w, False)
        got = _wire(w.rt.engine())
    assert (got.why, got.layer) == ("selfcheck", "no_nat")
