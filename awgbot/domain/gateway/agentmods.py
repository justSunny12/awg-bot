"""agentmods.py — модули агента шлюза для прежних миксинов: канал и документ, сопряжение,
копия настроек, команда обновления, доклад серверу.

У `GatewayServices` модули — в его агенте (`GatewayServices.agent`, один на
экземпляр): состояние, которое прежде жило в `self.__dict__`, живёт в полях
модуля и не теряется между потоками канала и экрана. Миксин, собранный отдельно
от `GatewayServices` (тесты и сборщик эталонов провода берут его голым, на
подставной базе), агента не имеет: ему модули собираются над ним самим, один
раз на объект, с теми же портами. Прежний метод зовут и «чужим» объектом
(`CfgRekeyMixin.rekey_next_in(agent, …)`), поэтому модули ищутся у объекта, а
не у класса миксина.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

# первая сборка — под замком: поток канала и поток экрана, пришедшие одновременно,
# иначе собрали бы по своему агенту, и память модулей одного из них пропала бы
_BUILD = threading.Lock()


@dataclass(frozen=True)
class Mods:
    """Модули агента шлюза, которые зовут прежние миксины."""
    cfg: Any
    join: Any
    keep: Any
    upd: Any
    report: Any


def ports(services) -> dict[str, Any]:
    """Порты модулей над прежним объектом — общие у сборки агента и отдельной сборки."""
    from awgbot.domain.gateway import (agentports_cfg, agentports_join, agentports_keep, agentports_report,
                                       agentports_upd)
    return {"cfg": agentports_cfg.ports(services), "join": agentports_join.ports(services),
            "keep": agentports_keep.ports(services), "upd": agentports_upd.ports(services),
            "report": agentports_report.ports(services)}


def _standalone(services) -> Mods:
    from awgbot.agent.gw.cfg.ops import Cfg
    from awgbot.agent.gw.join.ops import Join
    from awgbot.agent.gw.keep.ops import Keep
    from awgbot.agent.gw.report.ops import Report
    from awgbot.agent.gw.upd.ops import Upd
    from awgbot.agent.kernel.clock import Clock
    from awgbot.util import timeutil
    clock = Clock(now=lambda: timeutil.now())
    p = ports(services)
    return Mods(cfg=Cfg(clock=clock, ports=p["cfg"]), join=Join(clock=clock, ports=p["join"]),
                keep=Keep(clock=clock, ports=p["keep"]), upd=Upd(clock=clock, ports=p["upd"]),
                report=Report(clock=clock, ports=p["report"]))


def gw(services) -> Any:
    """Модули для прежнего метода, позванного на `services`."""
    if getattr(type(services), "agent", None) is not None:
        agent = services.__dict__.get("agent")
        if agent is None:
            with _BUILD:
                agent = services.agent
        return agent
    mods = services.__dict__.get("_gw_modules")
    if mods is None:
        with _BUILD:
            mods = services.__dict__.get("_gw_modules")
            if mods is None:
                mods = services.__dict__["_gw_modules"] = _standalone(services)
    return mods
