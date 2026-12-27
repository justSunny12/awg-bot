"""Ход обновления парка и его кнопки — эталоны на стенде двух ролей с выпусками на GitHub: «⬆️ Обновить» с экрана
(сообщение хода под меню, экран «идёт обновление»), строки хода по тактам (шлюз обновляется, сервер AWG обновляется,
откат), итоги «отменено» и «откат не удался», «🔁 Повторить» и «В меню» с итога, прежняя кнопка повтора раздела. Ход
идёт настоящий: команда шлюзу словом канала, ступень у установщика его хоста, перезапуск роли, ответ серверу, такт
набора сервера; строку хода рисует построитель, зарегистрированный самим модулем действий в процессе бота. NASPi несёт
трафик и обновляется после резервного Pi4; оба на связи: без любого шлюза ход не начинается. Отказ GitHub и «🔕 Не уведомлять» —
на стенде одной роли: их вид от шлюзов не зависит.

Цена ошибки: администратор нажал «Обновить», а сообщение хода не появилось или встало вторым рядом с «запускаю»;
строка хода застыла на прежнем шаге или называет обновлённым того, кто вернулся; после отката нет «🔁 Повторить», и
ход не начать заново; «Не уведомлять» снимает вместе с собой «Обновить».
"""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates._net import Reply
from awgbot.agent.updates.github.release import UpdateError
from awgbot.bot.callbacks import UpdateCB
from awgbot.bot.keyboards.settings import fleet
from awgbot.proto import events as ev
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.host_gw_update import Installer
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Stand, Step, call, press, press_on, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

PI4 = "Pi4"                                    # второй шлюз эталонов: устройство администратора
SERVER, NASPI, RESERVE = -1, 0, 1                          # роли пары; NASPi несёт трафик — последним
GO = UpdateCB(action=fleet.BEGIN, tag="v" + U.TARGET).pack()
RETRY = UpdateCB(action=fleet.RETRY).pack()
MENU = UpdateCB(action=fleet.MENU).pack()
MUTE = UpdateCB(action=fleet.MUTE).pack()
OLD_RETRY = "set:upd:do:retry:"                # кнопка повтора раздела прежнего образца
OPENED = (start(""), press("set:root:open::"), press("set:upd:open::"))
# стенд двух ролей снимка: пара, её выпуски и открытые сессии ролей (шаги снимка — функции мира без пары)
CUR = SimpleNamespace(p=None, releases=None, online={})


def _p() -> Pair:
    assert CUR.p is not None, "снимок хода — только на стенде двух ролей"
    return CUR.p


async def _tick(p: Pair) -> None:
    await asyncio.to_thread(p.server.agent.tick, "updates.fleet")      # в своём потоке, как у планировщика


def _open(p: Pair, *roles: int) -> None:
    """Сессии ролей `roles` (`SERVER` или номер шлюза) идут до `_shut` — у каждой свои: перезапускается один шлюз, прочие
    остаются на связи."""
    for role in roles:
        stand_ = p.server if role == SERVER else p.gateways[role]
        stack = contextlib.ExitStack()
        stack.enter_context(stand_.agent.tasks(U.RUN))
        CUR.online[role] = stack


def _shut(*roles: int) -> None:
    for role in roles or sorted(CUR.online, reverse=True):         # шлюзы — раньше сервера
        CUR.online.pop(role).close()


async def _restart(p: Pair, gateway: int, how: Callable[[], Awaitable[Any]]) -> None:
    """Установщик перезапустил роль шлюза (`how`), и она снова на связи."""
    _shut(gateway)
    await how()
    _open(p, gateway)
    await _linked(p)


async def _linked(p: Pair) -> None:
    for wire in p.wires.values():
        wire.link.beat(p.now())
    slots = p.server.agent.api("slots")
    ids = [s.id for s in slots.list()]
    await WP.until("шлюзы на связи с сервером", lambda: all(slots.channel(n).online for n in ids))


async def _world(p: Pair, releases: U.Releases) -> None:
    """Типичная установка с трафиком через оба шлюза; на GitHub вышел новый выпуск, администратор его видел."""
    w = p.server.world
    _open(p, SERVER, NASPI, RESERVE)
    await A.base(w)
    await A.routing(w)
    nas = await P.device(w, w.admin, A.ADM, A.GATEWAY)
    pi4 = await P.device(w, w.admin, A.ADM, PI4)
    await WP.join(p, 0, device=nas.id)
    await WP.alive(p)
    await WP.join(p, 1, device=pi4.id)
    await WP.alive(p, 1)
    P.poll(w)                                  # первый опрос со слотами ставит таблицу учёта
    await A.crowd(w, rf=True)
    releases.publish(VERSION, U.TARGET)
    await w.wire(w.admin, updates_api.Api, "updates", "check")
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")
    await _linked(p)


# ── шаги хода: что случилось у сервера и шлюза между нажатиями ─────────────────────────────────────────────────
def _act(fn: Callable[[Pair], Awaitable[None]]) -> Callable[[World], Awaitable[None]]:
    async def run(_w: World) -> None:
        await fn(_p())
    return run


def _stepped(gateway: int) -> Callable[[Pair], Awaitable[None]]:
    """Такт набора отдал команду шлюзу, тот прошёл проверки и отдал ступень установщику."""
    async def run(p: Pair) -> None:
        await _tick(p)
        await U.staged(p, gateway)
    return run


def _gw_done(gateway: int) -> Callable[[Pair], Awaitable[None]]:
    """Установщик шлюза поставил выпуск и перезапустил роль; сервер получил «готово»."""
    async def run(p: Pair) -> None:
        await _restart(p, gateway, lambda: U.installed(p, gateway))
        await U.answered(p, gateway, "done")
    return run


async def _server_step(p: Pair) -> None:
    """Шлюзы обновлены — такт набора отдал ступень сервера установщику его хоста."""
    await _tick(p)
    installer = p.server_installer
    assert installer is not None and installer.busy, "ступень сервера не отдана установщику"


async def _undoing(p: Pair) -> None:
    """Ступень сервера не удалась (юнит установщика не запускается) — набор откатывается, NASPi, обновлённый
    последним, возвращает прежнее первым."""
    assert p.server_installer is not None
    p.server_installer.spawn = False
    await U.reverting(p, NASPI)


async def _returned(p: Pair, gateway: int) -> None:
    """Установщик шлюза вернул прежний выпуск и перезапустил роль на нём; сервер получил «вернул»."""
    installer = p.installers[gateway]

    def back() -> None:
        installer.version, installer.held, installer.busy = installer.held or VERSION, "", False
    await _restart(p, gateway, lambda: p.restart(gateway, stopped=back))
    await U.answered(p, gateway, "reverted")


async def _undone(p: Pair) -> None:
    """Вернулись оба, последний обновлённый — первым; такт закрыл ход."""
    await _returned(p, NASPI)
    await U.reverting(p, RESERVE)
    await _returned(p, RESERVE)
    await _until_run(p, "rolled_back")


async def _stuck(p: Pair) -> None:
    """Ступень сервера не удалась, а NASPi вернуться не на что (прежнее не удержано); Pi4 вернулся — откат не удался."""
    assert p.server_installer is not None
    p.server_installer.spawn = False
    p.installers[NASPI].held = ""
    await U.reverting(p, RESERVE)
    await _returned(p, RESERVE)
    await _until_run(p, "rollback_failed")


async def _until_run(p: Pair, state: str) -> None:
    upd = p.server.agent.api("updates")

    async def got() -> bool:
        await _tick(p)
        run = upd.run()
        return run is not None and run.state == state
    await WP.until_async(f"ход набора: {state}", got)


STEPPED = call("такт набора: команда шлюзу", _act(_stepped(RESERVE)))
UNDOING = call("ступень сервера не удалась", _act(_undoing))
UNDONE = call("шлюзы вернули прежний выпуск", _act(_undone))
# шлюзы обновлены, шаг сервера впереди
RAN = (*OPENED, press(GO), STEPPED, call("резервный обновлён", _act(_gw_done(RESERVE))),
       call("такт набора: команда NASPi", _act(_stepped(NASPI))), call("NASPi обновлён", _act(_gw_done(NASPI))))


def _under(data: str) -> Callable[[Stand], int]:
    """Последнее сообщение бота в чате администратора с кнопкой `data` (итог хода, уведомление)."""
    def find(s: Stand) -> int:
        held = s.bot.tg.chats.get(ADMIN, {})
        found = [mid for mid, v in held.items() if v["mine"] and data in _buttons(v["kb"])]
        assert found, f"сообщения с кнопкой {data} в чате нет"
        return found[-1]
    return find


def _buttons(markup: Any) -> list[str]:
    rows = getattr(markup, "inline_keyboard", None) or []
    return [str(b.callback_data) for row in rows for b in row]


def _shot(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...], title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


ADDED: set[str] = set()
REMOVED = {
    # сервер AWG в 5.0.0 обновляется последним и возвращается первым — «вернётся следующим» и «возвращается» при откате
    # не бывает; порядок отката — tests5/bot/fleet/test_running.py::test_rolling_back_names_whom_it_returns
    "adm.fleet.rolling_back.server_next", "adm.fleet.rolling_back.server_going",
    # итог «обновлено» наступает после перезапуска сервера AWG на новом выпуске — на стенде бот не переживает
    # перезапуск роли сервера; вид — tests5/bot/fleet/test_running.py::test_done_names_only_those_it_updated_and_those_who_will_later
    "adm.fleet.done",
    # вопроса «Обновить до vX?» больше нет: его «Отмена» — устаревшая кнопка,
    # tests5/bot/settings/test_updates_acts.py::test_a_start_without_its_release_and_the_old_cancel_are_stale
    "adm.upd.cancel",
}
PAIR_SHOTS = (
    _shot("adm.upd.go", (press(GO),), OPENED,
          title="«⬆️ Обновить» — сообщение хода под меню без звука, экран «идёт обновление»"),
    _shot("adm.fleet.live", (STEPPED,), (*OPENED, press(GO)),
          title="ход: шлюз обновляется, второй и сервер AWG ждут"),
    _shot("adm.ev.fleet.tick", (call("такт набора", _act(_server_step)),), RAN),
    _shot("adm.fleet.rolling_back", (UNDOING,), RAN,
          title="откат: ступень сервера AWG не удалась — шлюзы возвращаются"),
    _shot("adm.fleet.rolled_back", (UNDONE,), (*RAN, UNDOING),
          title="набор откатился: причина и шлюз, «🔁 Повторить» · «⬅️ В меню»"),
    _shot("adm.fleet.rollback_failed", (call("такт набора", _act(_stuck)),), RAN),
    _shot("adm.upd.retry", (press_on(RETRY, _under(RETRY)),), (*RAN, UNDOING, UNDONE)),
    _shot("adm.upd.menu", (press_on(MENU, _under(MENU)),), (*RAN, UNDOING, UNDONE)),
    _shot("adm.set.upd.retry", (press(OLD_RETRY),), (*RAN, UNDOING, UNDONE, *OPENED)),
)


class Down(U.Releases):
    """GitHub, который перестал отвечать (`down`): запрос — отказ сети, как у порта `net` без связи."""
    down = False

    def get(self, url: str, accept: str) -> Reply:
        if self.down:
            raise UpdateError("сеть недоступна (api.github.com): DUMMY")
        return super().get(url, accept)


ONE = SimpleNamespace(releases=Down())


async def _alone(w: World) -> None:
    # установщик хоста сервера: «⬆️ Обновить» сначала спрашивает службу хоста, не идёт ли установка
    Installer(Path(w.agent.path).parent / "data").attach(w.agent.host)
    ONE.releases.publish(VERSION, U.TARGET)
    await A.base(w)
    await w.wire(w.admin, updates_api.Api, "updates", "check")
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


async def _github_down(_w: World) -> None:
    ONE.releases.down = True


async def _available(w: World) -> None:
    """Уведомление «доступна новая версия» — в очередь роли, как его выпускает такт проверки выпусков."""
    w.agent.rig.queue.emitter.emit(ev.evt_softwareUpdate_available, "", {"version": U.TARGET, "installed": VERSION,
                                                                         "body": "DUMMY changes"})


def _one(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...], title: str = "") -> Shot:
    return Shot(sid, "admin", steps, _alone, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


ONE_SHOTS = (
    _one("adm.upd.go.offline", (press(GO),), (*OPENED, call("GitHub перестал отвечать", _github_down)),
         title="«⬆️ Обновить»: GitHub не ответил — словами в сообщении «запускаю», хода нет"),
    _one("adm.upd.mute", (press_on(MUTE, _under(MUTE)),), (start(""), call("такт проверки выпусков", _available)),
         title="«🔕 Не уведомлять» на уведомлении — уходит только она"),
)
SHOTS = PAIR_SHOTS + ONE_SHOTS


@pytest.mark.parametrize("shot", PAIR_SHOTS, ids=[s.id for s in PAIR_SHOTS])
async def test_the_fleet_run_is_what_the_admin_sees(shot, tmp_path, monkeypatch, sockdir):
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, server_host=A.HOST, nets={"updates": releases},
                    gateway_nets={"updates": releases}) as p:
        CUR.p, CUR.releases = p, releases
        try:
            await _world(p, releases)
            block = await take(shot, p.server)
        finally:
            _shut()
            CUR.p = CUR.releases = None
    catalog.check("admin", {shot.id: block})


@pytest.mark.parametrize("shot", ONE_SHOTS, ids=[s.id for s in ONE_SHOTS])
async def test_the_update_buttons_without_gateways_are_what_the_admin_sees(shot, named_host, tmp_path,  # noqa: F811
                                                                           monkeypatch, sockdir):
    ONE.releases = Down()
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone, nets={"updates": ONE.releases}) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
