"""remarks.py — замечания при запуске модуля routing.

Только когда доступ развёрнут, включён и пригодные слоты есть (выключенный спит и мешать не должен; без
слотов зондировать нечего — «шлюз не отвечает» приходило бы сразу после развёртывания):
- `routing_down` — самопроверка обвязки не прошла (данные: `layer`, `net`);
- иначе ЗАМЕР сейчас, а не последний вердикт (на старте это сведения из прошлой жизни процесса):
  `active_down` — слот, несущий трафик, не отвечает (`slot`); `standby_down` — резервный слот выбора не
  отвечает (`slot`).
Места строк — по порядку замечаний сервера выпуска 4.2.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Remark
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.routing")

RANKS: Final = {"routing_down": 140, "active_down": 150, "standby_down": 160}


def remarks(c: Core) -> tuple[Remark, ...]:
    try:
        if c.slots.base_link() is None or not c.on():
            return ()
        found = act_mod.cands(c)
        if not found:
            return ()
        ok, layer, net = engine.selfcheck(c, force=True)
        if not ok:
            data: dict[str, int | str] = {"layer": str(layer or "unknown")}
            if net:
                data["net"] = str(net)
            return (Remark("routing_down", RANKS["routing_down"], data),)
        act = act_mod.active(c, found)
        out: list[Remark] = []
        for g in found:
            is_active = act is not None and act.slot == g.slot
            # слот в замене устройства не зондируется: линк в карантине, замер — не про шлюз; несущий в замене
            # недоступен, резервному в замене замечания нет, как у такта
            if g.replacing and not is_active:
                continue
            if not g.replacing and probes.slot_probe(c, g, active=is_active) == "ok":
                continue
            if is_active:
                out.append(Remark("active_down", RANKS["active_down"], {"slot": int(g.slot)}))
            else:
                out.append(Remark("standby_down", RANKS["standby_down"], {"slot": int(g.slot)}))
        return tuple(out)
    except (HostRefused, ApiError) as e:
        log.warning("замечания при запуске: доступ через шлюзы не проверен: %s", e)
        return ()


__all__ = ["RANKS", "remarks"]
