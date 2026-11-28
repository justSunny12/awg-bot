"""Подписка действий «после доставки» собранной роли на очередь: всё объявленное подписано, чужое имя, имя вне каталога
и событие модуля роли, чьё действие никто не объявил, — отказ сборки; сверка — по каталогу самой очереди, одна очередь
подписывается один раз."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

import pytest

from awgbot.agent.acks import wire
from awgbot.agent.kernel.events import Ack
from awgbot.agent.kernel.events.queue import Queue
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.roles import Assembled
from awgbot.proto import events_load
from awgbot.proto.events_load import Catalog, Record
from tests5.roles._make import Rig


def with_acks(rig: Rig, module: str, acks: Mapping[str, Ack]) -> Assembled:
    """Та же роль, у модуля `module` — другие действия."""
    mods = tuple(replace(m, acks=acks) if m.name == module else m for m in rig.assembled.modules)
    return replace(rig.assembled, modules=mods)


def noop() -> Ack:
    return Ack(run=lambda row: None)


def test_every_declared_action_of_every_module_is_subscribed(rig, monkeypatch):
    subscribed: list[str] = []
    real = rig.queue.on_ack

    def on_ack(name: str, ack: Ack) -> None:
        subscribed.append(name)
        real(name, ack)
    monkeypatch.setattr(rig.queue, "on_ack", on_ack)
    wire(rig.queue, rig.assembled)
    declared = [name for m in rig.assembled.modules for name in m.acks]
    assert declared, "у роли нет ни одного действия — проверять нечего"
    assert sorted(subscribed) == sorted(declared)


def test_an_action_named_for_another_module_is_refused(rig):
    health = rig.assembled.of("health")
    taken: dict[str, Any] = dict(health.acks)
    name = next(iter(taken))
    taken[name.replace("health.", "updates.", 1)] = taken.pop(name)
    with pytest.raises(AssemblyError):
        wire(rig.queue, with_acks(rig, "health", taken))


def test_an_action_the_catalog_does_not_name_is_refused(rig):
    health = rig.assembled.of("health")
    with pytest.raises(AssemblyError):
        wire(rig.queue, with_acks(rig, "health", {**health.acks, "health.nothing_like_this": noop()}))


def test_a_catalog_action_of_a_module_of_the_role_left_undeclared_is_refused(rig):
    health = rig.assembled.of("health")
    name = next(iter(health.acks))
    left = {k: v for k, v in health.acks.items() if k != name}
    with pytest.raises(AssemblyError, match=name):
        wire(rig.queue, with_acks(rig, "health", left))


def test_wiring_the_same_queue_twice_is_refused(rig):
    wire(rig.queue, rig.assembled)
    with pytest.raises(AssemblyError):
        wire(rig.queue, rig.assembled)


def named(record: Record) -> set[str]:
    return {name for v in ("", *record.variants) for name in (record.resolved(v).after_ack, record.resolved(v).after_fail)
            if name}


def test_the_reverse_check_is_by_the_catalog_of_the_queue(rig):
    """Очередь без событий, называющих одно действие модуля, принимает модуль без него; та же роль над очередью с
    каталогом поставки — отказ."""
    full = events_load.load_all()
    health = rig.assembled.of("health")
    name = next(iter(health.acks))
    kept = {kind: r for kind, r in full.events.items() if name not in named(r)}
    still = set().union(*(named(r) for r in kept.values()))
    left = {k: v for k, v in health.acks.items() if k in still}
    assert name not in left
    wire(Queue(rig.kernel, catalog=Catalog(kept, full.signals)), with_acks(rig, "health", left))
    with pytest.raises(AssemblyError, match=name):
        wire(Queue(rig.kernel, catalog=full), with_acks(rig, "health", left))
