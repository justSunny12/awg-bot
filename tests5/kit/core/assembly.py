"""Сборка службы хоста над подставной системой — единственная точка стыковки обвязки с телом.

Договор службы хоста называет, что открыто какому классу и как отвечают операции, но не
называет, как собрать её исполнителя в процессе теста. Обвязка берёт его одним входом —
`ENTRY`: функция `(env: Mapping[str, str]) -> Core` с полем `dispatcher`
(`proto.dispatch.Dispatcher`), та же сборка, что у процесса `awg-core` по его окружению, но
без сокета. Корень хоста и программы она берёт из окружения (`FakeSystem.env()`:
`AWG_CORE_ROOT` — корень, остальные пути — внутри него). Сменится вход — правится только
`ENTRY`.

Сборка для зоны — договор `core/guest.py::build` над подставным исполнителем зоны.
"""
from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any, Final, Mapping

from awgbot.core import guest as core_guest
from awgbot.proto.dispatch import Dispatcher

from tests5.kit.core.system import FakeSystem
from tests5.kit.core.zone import FakeZoneRunner

ENTRY: Final = "awgbot.core.main:assemble"


def assemble(env: Mapping[str, str]) -> Any:
    """Собранная служба хоста по окружению `env` (объект с `dispatcher`)."""
    module, name = ENTRY.split(":")
    build = getattr(importlib.import_module(module), name, None)
    if build is None:
        raise AssertionError(f"нет входа сборки службы хоста {ENTRY} — его ждёт обвязка tests5/kit/core "
                             "(сборка по окружению без сокета; см. README обвязки)")
    return build(env)


def dispatcher_of(core: Any) -> Dispatcher:
    found = getattr(core, "dispatcher", None)
    assert found is not None, f"у собранной службы хоста нет диспетчера: {core!r}"
    disp: Dispatcher = found
    return disp


def close(core: Any) -> None:
    """Остановить собранную службу хоста, если у сборки есть остановка (потоки заданий)."""
    stop = getattr(core, "close", None) or getattr(core, "stop", None)
    if callable(stop):
        stop()


def guest_host(system: FakeSystem, runner: FakeZoneRunner, *, state: Path | None = None,
               dns_reload: core_guest.DnsReload = "watch") -> core_guest.GuestHost:
    """Сборка службы хоста для зоны над `runner`: каталоги клона и списков — под корнем системы."""
    conf_dir = system.dir("/var/lib/awg-bot-guest/awg", 0o700)
    dnsmasq = system.file("/var/lib/awg-bot-guest/dnsmasq/lists.conf", b"", 0o644)
    return core_guest.build(runner, conf_dir=str(conf_dir), state=state, dnsmasq_conf=str(dnsmasq),
                            dns_reload=dns_reload)


__all__ = ["ENTRY", "assemble", "dispatcher_of", "close", "guest_host"]
