"""Расход пары в покое: сервер и шлюз подключены, серия живости набрана, в мире ничего не меняется — такты
планировщика (живость маршрутизации и слотов и сроки слотов у сервера, замер и отправка снимка у шлюза) за `TICKS` шагов часов
зовут службу хоста и пишут в базу роли не больше порога. Порог — замер с запасом: рост сверх него — лишняя работа
в покое (чтение хоста или запись базы на каждый такт там, где менять нечего).

Цена ошибки: агент, который в покое пишет базу и дёргает службу хоста каждый такт, изнашивает карту памяти шлюза
и держит замок базы, а стенд этого не видит, пока экраны те же.
"""
from __future__ import annotations

import asyncio
from collections import Counter

from awgbot.agent.gw.host.store import Store
from awgbot.agent.health.model import ALERT_STREAK
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.world_updates import Releases

TICKS = 10
# (вызовов службы хоста, пишущих коммитов) за `TICKS` шагов при закрытых сессиях, по ролям: замер (27, 0) у
# сервера (три такта на шаг: живость маршрутизации и слотов, сроки слотов; в покое ни один не пишет), порог — (31, 0);
# у шлюза — (200, 10) ровно (срок пробы выхода наружу в простое стенд считает по часам мира без случайного
# сдвига; на шаг — 19 вызовов такта и одно чтение строк юнита снимком), порог — с запасом не больше 15 %. На каждом такте шлюза один коммит — факты обхода обвязки (в них момент
# замера); замер монитора в покое не переписывается: в его записи нет изменчивого (возраста рукопожатия, мс пробы)
LIMIT: dict[str, tuple[int, int]] = {"server": (31, 0), "gateway1": (230, 11)}
# первые такты после сессий — ещё не покой: серии тревог шлюза (длина — `app.monitoring.alert_streak`) после смены
# итога на последнем такте сессий добирают счёт до своей длины, и каждый их шаг — запись; тот такт — уже первый шаг
WARM = ALERT_STREAK.default - 1
# чтения службы хоста за один такт монитора шлюза в покое со всеми соседями роли: строки юнита и пир линка — один раз
# (обход отдаёт их соседям), конфиги линка и аплинка — по разу (оба читает обход), прочее — не больше раза
TICK_READS: dict[str, int] = {"link.gw_env": 1, "iface.show": 1, "link.gw_link_get": 2}
# чтения службы хоста сборкой снимка: строки юнита — один раз (и `bundle`, и отпечаток раздела `env`), конфиги линка
# и аплинка — ни разу (их отпечатки — факты обхода), прочего нет
PUSH_READS: dict[str, int] = {"link.gw_env": 1}
# записей в базу за такт монитора шлюза в покое: факты обхода и ресурсы хоста — одним коммитом; чтений ресурсов хоста
# за такт — одно (из него же и температура платы)
TICK_COMMITS, TICK_METRICS = 1, 1


async def _quiet(p: Pair, ticks: int) -> None:
    """`ticks` шагов покоя: часы вперёд на шаг живости, линки рукопожались, такты сервера, затем — через разное число
    секунд — шлюза: те, что зовёт планировщик по сроку."""
    for i in range(ticks):
        p.clock.shift(seconds=WP.BEAT_S)
        for wires in p.wires.values():
            wires.beat(p.now())
        for job in ("routing.liveness", "slots.liveness", "slots.terms"):
            await asyncio.to_thread(p.server.agent.tick, job)
        # рукопожатие было раньше такта шлюза на разное число секунд: возраст рукопожатия от такта к такту другой
        p.clock.shift(seconds=1 + 7 * (i % 3))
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
        await _quiet(p, WARM)
        before = _spent(p)
        await _quiet(p, TICKS)
        after = _spent(p)
    spent = {name: (after[name][0] - before[name][0], after[name][1] - before[name][1]) for name in after}
    over = {name: got for name, got in spent.items() if got[0] > LIMIT[name][0] or got[1] > LIMIT[name][1]}
    assert not over, f"расход в покое за {TICKS} тактов сверх порога {LIMIT}: {spent}"


async def test_an_idle_gateway_tick_reads_each_host_fact_once_with_all_its_neighbours(tmp_path, monkeypatch, sockdir):
    """Сторож повторов: за такт монитора каждый вид чтения службы хоста — не больше `TICK_READS` (прочее — раз), за
    сборку снимка — не больше `PUSH_READS` (прочего нет), долг перевыставления из базы не читается вовсе (его нет)."""
    owed = Store.owed
    debt: list[int] = []

    def spy(self: Store) -> bool:
        debt.append(1)
        return owed(self)
    monkeypatch.setattr(Store, "owed", spy)
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await WA.base(w)
            await WA.routing(w)
            await WP.join(p)
            await WP.alive(p, uplink=True)
        await _quiet(p, WARM)
        host = p.gateway.agent.host
        debt.clear()
        over: list[dict[str, int]] = []
        for i in range(3):
            p.clock.shift(seconds=WP.BEAT_S + 1 + 7 * i)
            for wires in p.wires.values():
                wires.beat(p.now())
            before = len(host.calls)
            await asyncio.to_thread(p.gateway.agent.tick, "gw.mon.tick")
            got = Counter(c.op for c in host.calls[before:])
            extra = {op: n for op, n in got.items() if n > TICK_READS.get(op, 1)}
            if extra:
                over.append(extra)
            before = len(host.calls)
            await asyncio.to_thread(p.gateway.agent.tick, "gw.mon.push")
            pushed = Counter(c.op for c in host.calls[before:])
            extra = {op: n for op, n in pushed.items() if n > PUSH_READS.get(op, 0)}
            if extra:
                over.append(extra)
    assert not over, f"такт монитора шлюза или сборка снимка в покое перечитывают факты хоста: {over}"
    assert debt == [], f"такт без долга читал долг перевыставления из базы {len(debt)} раз"


async def test_an_idle_gateway_measures_its_host_once_a_period_with_one_write(tmp_path, monkeypatch, sockdir):
    """Такт монитора шлюза в покое: чтение ресурсов хоста одно, коммит один, и ресурсы записаны этим же тактом (своего
    такта у них на шлюзе нет — сверяет `tests5/net/health/test_health_gateway.py`)."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await WA.base(w)
            await WA.routing(w)
            await WP.join(p)
            await WP.alive(p, uplink=True)
        await _quiet(p, WARM)
        agent = p.gateway.agent
        spent: list[tuple[int, int]] = []
        for i in range(3):
            p.clock.shift(seconds=WP.BEAT_S + 1 + 7 * i)
            for wires in p.wires.values():
                wires.beat(p.now())
            calls, commits = len(agent.host.calls), agent.commits()
            await asyncio.to_thread(agent.tick, "gw.mon.tick")
            ops = Counter(c.op for c in agent.host.calls[calls:])
            spent.append((agent.commits() - commits, ops["host.metrics"]))
        got = await asyncio.to_thread(agent.api("health").resources)
    assert spent == [(TICK_COMMITS, TICK_METRICS)] * 3, f"(коммитов, чтений ресурсов хоста) за такт: {spent}"
    assert got is not None and got.fresh is True and got.at == p.clock.moment(), "такт не записал ресурсы хоста"
