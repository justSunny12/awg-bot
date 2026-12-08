"""Расход пары в покое: сервер и шлюз подключены, серия живости набрана, в мире ничего не меняется — такты
планировщика (живость маршрутизации и слотов и сроки слотов у сервера, замер и отправка снимка у шлюза) за `TICKS` шагов часов
зовут службу хоста и пишут в базу роли не больше порога. Порог — замер с запасом: рост сверх него — лишняя работа
в покое (чтение хоста или запись базы на каждый такт там, где менять нечего).

Цена ошибки: агент, который в покое пишет базу и дёргает службу хоста каждый такт, изнашивает карту памяти шлюза
и держит замок базы, а стенд этого не видит, пока экраны те же.
"""
from __future__ import annotations

import asyncio

from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.world_updates import Releases

TICKS = 10
# (вызовов службы хоста, пишущих коммитов) за `TICKS` шагов при закрытых сессиях, по ролям: замер (24, 0) у
# сервера; у шлюза — (300, 20) ровно (срок пробы выхода наружу в простое стенд считает по часам мира без случайного
# сдвига), порог — с запасом не больше 15 %. На каждом такте шлюза два коммита: факты обхода обвязки и замер монитора
# (в нём возраст рукопожатия линка — он меняется каждый такт)
LIMIT: dict[str, tuple[int, int]] = {"server": (40, 2), "gateway1": (345, 23)}


async def _quiet(p: Pair, ticks: int) -> None:
    """`ticks` шагов покоя: часы вперёд на шаг живости, линки рукопожались, такты сервера и шлюза — те, что зовёт
    планировщик по сроку."""
    for _ in range(ticks):
        p.clock.shift(seconds=WP.BEAT_S)
        for wires in p.wires.values():
            wires.beat(p.now())
        for job in ("routing.liveness", "slots.liveness", "slots.terms"):
            await asyncio.to_thread(p.server.agent.tick, job)
        for job in ("gw.mon.tick", "gw.mon.push"):
            await asyncio.to_thread(p.gateway.agent.tick, job)


def _spent(p: Pair) -> dict[str, tuple[int, int]]:
    named = {"server": p.server, **{f"gateway{i + 1}": g for i, g in enumerate(p.gateways)}}
    return {name: (len(s.agent.host.calls), s.agent.commits()) for name, s in named.items()}


async def test_an_idle_pair_calls_the_host_and_writes_its_base_no_more_than_the_ceiling(tmp_path, monkeypatch,
                                                                                         sockdir):
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await WA.base(w)
            await WA.routing(w)
            await WP.join(p)
            await WP.alive(p, uplink=True)
        await _quiet(p, 1)                       # первый такт после сессий — ещё не покой
        before = _spent(p)
        await _quiet(p, TICKS)
        after = _spent(p)
    spent = {name: (after[name][0] - before[name][0], after[name][1] - before[name][1]) for name in after}
    over = {name: got for name, got in spent.items() if got[0] > LIMIT[name][0] or got[1] > LIMIT[name][1]}
    assert not over, f"расход в покое за {TICKS} тактов сверх порога {LIMIT}: {spent}"
