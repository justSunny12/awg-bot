"""_sync.py — сверка ядра с причинами: закрыт каждый адрес, у записи которого есть причина; с `prune`
— открыт адрес записи без причин.

Чего сверка не трогает: адреса, которых в базе нет (их ставил не этот модуль), и устройства в слотах
шлюзов. Под следованием за вторым сервером пары база устарела — закрыто то, что закрыто у держателя
данных (`Following`). Ядро не прочиталось — только наложить: без того, что стоит, нечего снимать.
Хост перезагружался с прошлой сверки (номер загрузки не тот, что в отметке) — список отдаётся заново
целиком, даже если он тот же.

Такт `blocks.sync` идёт периодом монитора после сверки пиров и зовёт сверку с `prune`: разовый отказ
при снятии блокировки без неё держал бы продлённого закрытым до перезапуска.
"""
from __future__ import annotations

import logging

from awgbot.agent.blocks._core import Core
from awgbot.agent.blocks._host import Image
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent")


def _boot(core: Core) -> str | None:
    """Номер нынешней загрузки хоста; не прочитан — `None` (перезагрузку тогда не узнать)."""
    try:
        return str(core.health.boot().id)
    except (HostRefused, ApiError) as e:
        log.warning("blocks: номер загрузки хоста не прочитан: %s", e)
        return None


def sync(core: Core, prune: bool) -> int:
    records = core.devices.all()
    masks = core.store.devices()
    known = {str(d.address) for d in records}
    skip = {str(d.address) for d in records if d.gateway}
    held = core.following.get().blocks()
    if held is not None:
        wanted = {str(a) for a in held}                  # в следовании — блокировки держателя данных
    else:
        wanted = {str(d.address) for d in records if not d.gateway and masks.get(int(d.id), 0)}
    wanted -= skip
    if prune:
        try:
            core.host.live()
        except HostRefused as e:
            log.warning("blocks: ядро не прочитано — только наложить: %s", e)
            prune = False
    lift = (known - skip - wanted) if prune else set()
    boot = _boot(core)
    rebooted = boot is not None and boot != core.store.boot()
    diff: list[int] = [0]

    def change(image: Image) -> frozenset[str]:
        want = frozenset((image.addrs - lift) | wanted)
        diff[0] = len(want ^ image.addrs)
        return want
    if core.gate.edit(change, force=rebooted) is None:
        return 0
    if boot is not None and rebooted:
        core.store.boot_put(boot)
    fixed = diff[0]
    if fixed:
        log.info("blocks: сверка ядра — исправлений %d", fixed)
    return fixed


__all__ = ["sync"]
