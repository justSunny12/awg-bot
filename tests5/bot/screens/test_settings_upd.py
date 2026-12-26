"""«⬆️ Обновления» администратора — эталоны на стенде над собранной ролью сервера: выпуски на GitHub отдаёт стенд
(`kit/world_updates.Releases`), проверку делает сам агент по открытию экрана. Набор актуален, доступен новый выпуск
(со шлюзами пары: один на связи, второй нет), проверка не удалась, выпуск без описания пропущен, длинный список
изменений, ход идёт, тумблер уведомлений, срок проверки слоем, входы с кнопки «⬆️ Обновить» и по ссылке.

Цена ошибки: администратор видит «актуальна», когда вышел выпуск, или кнопку хода, когда ход уже идёт; шлюз не на
связи выглядит обновлённым; экран с длинным списком изменений Telegram не показывает вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates._net import Reply
from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.model import POLL_SCHEDULE
from awgbot.bot.callbacks import SetCB, UpdateCB
from awgbot.bot.keyboards.settings import fleet
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.keyboards.settings import updates as kb
from awgbot.core.update.model import UpdateState
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

OPEN = SetCB(sec=kb.SEC).pack()
MUTE = SetCB(sec=kb.SEC, act="do", key=kb.QUIET, val=sections.OFF).pack()
CYCLE = sections.choice(kb.SEC, POLL_SCHEDULE).pack()
WEEK = sections.choice(kb.SEC, POLL_SCHEDULE, "week").pack()
ENTRY = UpdateCB(action=fleet.OPEN, tag="v" + U.TARGET).pack()
OLD_ENTRY = UpdateCB(action=fleet.OPEN).pack()           # «⬆️ Обновить» прежних выпусков: без тега
PI4 = "Pi4"
LONG = "\n".join(f"- DUMMY change number {n} of the release" for n in range(400))


class Releases(U.Releases):
    """Выпуски стенда; `down` — GitHub перестал отвечать: каждый запрос — отказ сети."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False

    def get(self, url: str, accept: str) -> Reply:
        if self.down:
            self.asked.append(url)
            raise UpdateError("сеть недоступна (api.github.com): DUMMY")
        return super().get(url, accept)


def _releases(w: World) -> Releases:
    got: Releases = w.agent.nets["updates"]
    return got


def held(*versions: str, checked: bool = False, body: str = "", bare: str = "", going: bool = False,
         down: bool = False) -> WorldFn:
    """Установка с людьми; на GitHub — выпуски `versions` (пусто — только выпуск поставки стенда). `checked` —
    агент уже проверил выпуски (ссылка открывает экран из памяти); `body` — описание последнего выпуска; `bare` —
    выпуск без описания (метаданных); `going` — ход к последнему начат, такт набора его ещё не брал; `down` — после
    этого GitHub замолчал."""
    async def build(w: World) -> None:
        await A.people(w)
        releases = _releases(w)
        releases.publish(VERSION, *versions)
        if body:
            releases.releases[-1]["body"] = body
        if bare:
            one = next(r for r in releases.releases if r["tag_name"] == "v" + bare)
            one["assets"] = [a for a in one["assets"] if a["name"] != U.META]
        if checked or going:
            await w.wire(w.admin, updates_api.Api, "updates", "check")
        if going:
            # установка хоста свободна: ход начинается, только когда ничего не ставится
            w.agent.host.reset("update.state").answer_with("update.state", lambda: UpdateState(busy=False))
            await w.wire(w.admin, updates_api.Api, "updates", "fleet_start", "v" + versions[-1])
        releases.down = down
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def opened() -> tuple:
    return start(""), press("set:root:open::"), press(OPEN)


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, *, ready: tuple = (start(""), press("set:root:open::")),
          title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world or held(), title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


# срок проверки выбран в слое — у 4.2.0 выбор писался без вида после него
ADDED = {"adm.set.upd.cycle.week"}
REMOVED = {
    # выпуск в 5.0.0 один на весь парк: «только для сервера», «серверу нужны шлюзы» и выпуск для одной роли не бывают
    "adm.set.upd.main_only", "adm.upd.install.needs_gw",
    # обратного хода агента и чата бота шлюза нет; сборку не из выпуска и другую линию проверяет поведение
    # (tests5/bot/settings/test_updates.py, строки шлюзов)
    "adm.set.upd.agents", "adm.set.upd.old_agent",
    # второго вопроса «Обновить до vX?» нет: кнопка открывает экран и тег не сверяет — вид тот же, что у открытия
    "adm.upd.install.changed", "adm.upd.install.running",
    # догон, отменённый ход, запрет и пятнадцать шлюзов собираются только часами, переездом или ходом с откатом;
    # их кнопку, строки и предел сообщения проверяет поведение (tests5/bot/settings/test_updates.py)
    "adm.set.upd.catchup_failed", "adm.set.upd.rolled_back", "adm.set.upd.blocked", "adm.set.upd.many",
    # карточка шлюза в 5.0.0 о ходе обновления не говорит: шлюз не на связи и «обновится, когда выйдет на связь» —
    # строкой экрана «⬆️ Обновления» (снимок adm.set.upd.found)
    "adm.fleet.card",
}
SHOTS_ALONE = (
    _shot("adm.set.upd", (press(OPEN),),
          title="обновления: набор актуален — сервер на выпуске поставки, шлюзов нет"),
    _shot("adm.set.upd.failed", (press(OPEN),), held(U.TARGET, checked=True, down=True),
          title="обновления: проверка не удалась — найденный прежде выпуск по памяти"),
    _shot("adm.set.upd.skipped", (press(OPEN),), held(U.TARGET, "1.4.0", bare="1.4.0")),
    _shot("adm.set.upd.huge", (press(OPEN),), held(U.TARGET, body=LONG)),
    _shot("adm.set.upd.running", (press(OPEN),), held(U.TARGET, going=True)),
    _shot("adm.set.upd.notify", (press(MUTE),), ready=opened()),
    _shot("adm.set.upd.cycle", (press(CYCLE),), ready=opened()),
    _shot("adm.set.upd.cycle.week", (press(WEEK),), ready=(*opened(), press(CYCLE)),
          title="расписание проверки: выбрана неделя — раздел со сроком в строке"),
    _shot("adm.upd.install", (press(ENTRY),), held(U.TARGET, checked=True), ready=(start(""),),
          title="«⬆️ Обновить до v1.3.0» главной — экран «⬆️ Обновления» на месте меню"),
    _shot("adm.upd.install.old_button", (press(OLD_ENTRY),), held(U.TARGET, checked=True), ready=(start(""),),
          title="«⬆️ Обновить» прежнего образца без тега — тот же экран «⬆️ Обновления»"),
    _shot("adm.link.upd", (start("upd"),), held(U.TARGET, checked=True), ready=(start(""),)),
)


async def two_gateways(p: Pair) -> None:
    """Типичная установка с двумя шлюзами на выпуске поставки стенда (агент его уже проверил): NASPi на связи с
    сервером, Pi4 с последнего такта живости молчит; затем на GitHub вышел 1.3.0. Нужно `p.sessions()`: «на связи» у
    сервера — сессия открыта и рукопожатие линка свежее."""
    w = p.server.world
    releases = _releases(w)
    releases.publish(VERSION)
    await A.base(w)
    await A.routing(w)
    nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
    pi4 = await P.device(w, w.admin, A.ADM, PI4)
    nas_slot = await WP.join(p, 0, device=nas.id)
    await WP.alive(p)
    await WP.join(p, 1, device=pi4.id)
    await WP.alive(p, 1)
    await w.wire(w.admin, updates_api.Api, "updates", "check")
    await A.finish(w)
    # часы встали на `NOW`: рукопожался к нему только линк NASPi, у Pi4 рукопожатие несвежее
    p.wires[0].link.beat(p.now())
    slots = p.server.agent.api("slots")
    await WP.until("NASPi на связи с сервером", lambda: slots.channel(nas_slot).online)
    releases.publish(U.TARGET)
    await W.seen(w, w.admin, "Admin")


FOUND = Shot("adm.set.upd.found", "admin", (press(OPEN),), None, catalog.load("admin")["adm.set.upd.found"][0], me=ADMIN,
             ready=(start(""), press("set:root:open::")))
SHOTS = (*SHOTS_ALONE, FOUND)


@pytest.mark.parametrize("shot", SHOTS_ALONE, ids=[s.id for s in SHOTS_ALONE])
async def test_the_updates_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone, nets={"updates": Releases()}) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_the_updates_with_a_gateway_off_the_link_say_it_updates_later(tmp_path, monkeypatch, sockdir):
    releases = Releases()
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, server_host=A.HOST, zone=FOUND.zone,
                    nets={"updates": releases}, gateway_nets={"updates": releases}) as p:
        with p.sessions():
            await two_gateways(p)
            block = await take(FOUND, p.server)
    catalog.check("admin", {FOUND.id: block})
