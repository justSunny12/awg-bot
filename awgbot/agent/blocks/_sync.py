"""_sync.py — сверка ядра с причинами: закрыт каждый адрес, у записи которого есть причина; с `prune`
— открыт адрес записи без причин.

Чего сверка не трогает: адреса, которых в базе нет (их ставил не этот модуль), и устройства в слотах
шлюзов. Сверяется принятый службой хоста список (`_host.Host.image`): расхождение ядра с принятым, в том
числе после перезагрузки хоста, служба хоста чинит сама. Принятый не прочитан — сверка ничего не трогает.

Такт `blocks.sync` идёт периодом монитора после сверки пиров и зовёт сверку с `prune`: разовый отказ
при снятии блокировки без неё держал бы продлённого закрытым до перезапуска.
"""
from __future__ import annotations

import logging

from awgbot.agent.blocks._core import Core
from awgbot.agent.blocks._host import Image

log = logging.getLogger("awgbot.agent")


def sync(core: Core, prune: bool) -> int:
    diff: list[int] = [0]

    def change(image: Image) -> frozenset[str]:
        # база читается под замком списка, как в `_gate`: решение, принятое до него, открыло бы адрес, который
        # закрыли, пока сверка ждала. Строки — одним запросом: такту нужны номер, адрес и признак слота, а не
        # карточки с кодами передачи и окном переезда
        records = core.devices.wire()
        masks = core.store.devices()
        known = {str(d.address) for d in records}
        skip = {str(d.address) for d in records if d.gateway}
        wanted = {str(d.address) for d in records if not d.gateway and masks.get(int(d.device), 0)} - skip
        lift = (known - skip - wanted) if prune else set()
        want = frozenset((image.addrs - lift) | wanted)
        diff[0] = len(want ^ image.addrs)
        return want
    if core.gate.edit(change) is None:
        return 0
    fixed = diff[0]
    if fixed:
        log.info("blocks: сверка ядра — исправлений %d", fixed)
    return fixed


__all__ = ["sync"]
