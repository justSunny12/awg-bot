"""Сопряжение одного шлюза ставит таблицу файервола сервера один раз — при выдаче команды (карантин и порт линка до
команды); прочие перемены доносит такт файервола по коммиту записи слотов. Такты на стенде двух ролей мир зовёт
руками, а такт файервола не зовёт, поэтому каждый `fw.host_put` сервера здесь — прямой вызов.

Цена ошибки: лишний прямой вызов — второй ход сверки (семь вызовов службы хоста) на каждое действие слота.
"""
from __future__ import annotations

from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.pair import pair
from tests5.bot.screens.kit.world_updates import Releases


async def test_pairing_one_gateway_puts_the_server_firewall_once(tmp_path, monkeypatch, sockdir):
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        with p.sessions():
            w = p.server.world
            await WA.base(w)
            await WA.routing(w)
            host = p.server.agent.host
            before = len(host.calls)
            await WP.join(p)
            puts = [c.op for c in host.calls[before:]].count("fw.host_put")
    assert puts == 1, f"за сопряжение одного шлюза сервер ставил таблицу файервола {puts} раз"
