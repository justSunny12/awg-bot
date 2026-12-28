"""remarks.py — замечания при запуске модуля routing.

Только когда доступ развёрнут, включён и пригодные слоты есть (выключенный спит и мешать не должен; без
слотов зондировать нечего — «шлюз не отвечает» приходило бы сразу после развёртывания):
- `routing_down` — самопроверка обвязки не прошла (данные: `layer`, `net`);
- иначе ЗАМЕР сейчас, а не последний вердикт (на старте это сведения из прошлой жизни процесса):
  `active_down` — слот, несущий трафик, не проходит (`slot`, `name`, `verdict` — `down` молчит / `path` отвечает,
  а наружу нет; несущий в замене — `down` без зонда); `standby_down` — резервный слот выбора не отвечает (`slot`,
  `name`, `active` — имя несущего, пусто — несущего нет); `all_down` — не проходит ни один из двух и более слотов:
  одна строка вместо построчных (`names` — имена всех слотов через перевод строки: запятая бывает в самом имени).
  Слот в замене устройства не зондируется (линк в карантине, замер — не про шлюз) и считается не прошедшим
  (`down`): карантин наружу не пускает — так и прежний выпуск, мерявший все слоты, видел его.
Имя — как его показывают экраны («имя (подпись)»). Места строк — по порядку замечаний сервера выпуска 4.2:
строки шлюзов — одним местом, по номеру слота, несущий среди них.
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
from awgbot.agent.routing.live.window import Cand
from awgbot.agent.routing.model import Verdict
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.routing")

RANKS: Final = {"routing_down": 140, "all_down": 145, "active_down": 150, "standby_down": 150}
# имя слота в данных: имя (до 64) и подпись (до 32) в скобках — потолок с запасом, длиннее не бывает
NAME_MAX: Final = 100


def _name(g: Cand) -> str:
    return g.name[:NAME_MAX]


def remarks(c: Core) -> tuple[Remark, ...]:
    try:
        if c.slots.base_link() is None or not c.on():
            return ()
        found = sorted(act_mod.cands(c), key=lambda g: g.slot)
        if not found:
            return ()
        ok, layer, net = engine.selfcheck(c, force=True)
        if not ok:
            data: dict[str, int | str] = {"layer": str(layer or "unknown")}
            if net:
                data["net"] = str(net)
            return (Remark("routing_down", RANKS["routing_down"], data),)
        act = act_mod.active(c, found)
        dead: list[tuple[Cand, Verdict]] = []
        for g in found:
            is_active = act is not None and act.slot == g.slot
            verdict: Verdict = "down" if g.replacing else probes.slot_probe(c, g, active=is_active)
            if verdict != "ok":
                dead.append((g, verdict))
        if len(found) > 1 and len(dead) == len(found):
            return (Remark("all_down", RANKS["all_down"], {"names": "\n".join(_name(g) for g in found)}),)
        out: list[Remark] = []
        for g, verdict in dead:
            if act is not None and act.slot == g.slot:
                out.append(Remark("active_down", RANKS["active_down"],
                                  {"slot": int(g.slot), "name": _name(g), "verdict": verdict},
                                  about=str(int(g.slot))))
            else:
                out.append(Remark("standby_down", RANKS["standby_down"],
                                  {"slot": int(g.slot), "name": _name(g), "active": _name(act) if act else ""},
                                  about=str(int(g.slot))))
        return tuple(out)
    except (HostRefused, ApiError) as e:
        log.warning("замечания при запуске: доступ через шлюзы не проверен: %s", e)
        return ()


__all__ = ["RANKS", "remarks"]
