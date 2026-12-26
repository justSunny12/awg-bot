"""«⚙️ Параметры РФ-доступа» администратора — эталоны на стенде двух ролей (сервер и подключённый шлюз, доступ через
шлюзы развёрнут и включён операциями администратора): параметры со списками, которые ещё не качались, слой выбора и
выбор, обновление списков из источников мира, вопрос о выключении и его «да», выключенный доступ одной строкой. Числа
автомата считает агент сервера; прочие значения слоёв и отказы — поведением (`tests5/bot/gateways/test_params.py`).

Цена ошибки: администратор видит прежний порог после смены окна или «обновлены» списки, которые не качались; кнопка
выключения выключает без вопроса.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.routing.model import WINDOW
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, press, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
OPEN = press("set:rt_params:open::")
LAYER = press(f"set:rt_params:pick:{WINDOW.key}:")
ASK = press("set:rt_params:do:off:")
DOMAINS = ("news.example.org", "video.example.org", "shop.example.org")


class Feeds:
    """Источники общих списков мира: каждый отдаёт свою долю имён; резолвер на вопросы не отвечает."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def fetch(self, url: str) -> tuple[str | None, str, int]:
        self.asked.append(url)
        part = DOMAINS[len(self.asked) % 2::2]
        return "".join(f"{d}\n" for d in part), "", 200

    def ask(self, server: str, domain: str, timeout: float) -> bool:
        return False


def gateway(*, enabled: bool = True) -> PairWorld:
    """Администратор, развёрнутый доступ и шлюз, подключённый сопряжением; `enabled` — доступ включён им же."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w, enabled=enabled)
        await WP.join(p, 0)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...] = (), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=(start(""), *ready))


# выключенный доступ — одной строкой, без таблицы: у 4.2.0 такого экрана параметров не было
ADDED = {"adm.rt.params.off"}
REMOVED = {
    # параметр больше не перебирается по кругу, а выбирается слоем: порог и период списков — тот же слой и та же запись,
    # что у окна (`adm.rt.params.cycle.window`); их значения и всплывашки проверяет tests5/bot/gateways/test_params.py
    "adm.rt.params.cycle.threshold", "adm.rt.params.cycle.lists",
    # «записи, источники, возраст» — та же строка «📋 Списки», что после обновления (`adm.rt.params.lists`)
    "adm.rt.params.lists_age",
    # подраздела «Списки» нет: его кнопка у сообщений прежних выпусков — устаревшая, как любая
    "adm.rt.lists.old", "adm.rt.lists.off",
}
CASES: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.rt.params", (OPEN,), title="параметры: списки ещё не обновлялись"), gateway()),
    (_shot("adm.rt.params.cycle", (LAYER,), (OPEN,), title="окно: слой выбора — все значения настройки"), gateway()),
    (_shot("adm.rt.params.cycle.window", (press(f"set:rt_params:pick:{WINDOW.key}:20"),), (OPEN, LAYER),
           title="окно выбрано — порог пересчитан агентом от окна"), gateway()),
    (_shot("adm.rt.params.lists", (press("set:rt_params:do:lists:"),), (OPEN,),
           title="списки обновлены из двух источников — строка «Списки» с числом и временем"), gateway()),
    (_shot("adm.rt.disable", (ASK,), (OPEN,), title="выключить РФ-доступ для всех? — вопрос слоем"), gateway()),
    (_shot("adm.rt.disable.yes", (press("set:rt_params:do:off!:"),), (OPEN, ASK)), gateway()),
    (_shot("adm.rt.params.off", (OPEN,), title="параметры при выключенном РФ-доступе — одна строка"),
     gateway(enabled=False)),
)
SHOTS = tuple(c[0] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_access_parameters_are_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases(), "routing": Feeds()}) as p:
        with p.sessions():
            await world(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
