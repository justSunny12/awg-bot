"""«🔧 Сервис» — эталоны на стенде над собранной ролью сервера: пояс сервера, заданный здесь и нераспознанный; выбор
пояса и свой ввод; переезд подготовлен и идёт; перезапуски AWG и бота с вопросом, удачей и отказом службы хоста.

Пояс хоста роль берёт из окружения (`TZ`): эталон не зависит от пояса машины, где идёт прогон.

Цена ошибки: администратор видит не тот пояс, в котором бот рисует даты и считает расписания; кнопка «да» рвёт
соединения без вопроса; отказ перезапуска выглядит удачей.
"""
from __future__ import annotations

import pytest

from awgbot.agent.migration import api as migration_api
from awgbot.agent.settings.model import TIMEZONE
from tests5.bot.screens.kit.agent import ZONE
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings import held, opened

TZ = "app.timezone"
HOST = {TZ: ""}                                           # ключа нет — пояс сервера
LONDON = "Europe/London"                                   # пояс хоста, когда здесь задан другой
PICK, EDIT = "set:svc:pick:app.timezone:", "set:svc:edit:app.timezone:"
AWG, BOT = "set:svc:do:awg:", "set:svc:do:bot:"
# выбора пояса и своего ввода у 4.2.0 не было: пояс менялся только ключом в файле
ADDED = {"adm.set.svc.zone", "adm.set.svc.zone.done", "adm.set.svc.zone.edit", "adm.set.svc.zone.edit.done",
         "adm.set.svc.zone.edit.bad"}
# кнопки «🤖 Токен бота» в «🔧 Сервис» больше нет: токен шлюза меняется у самого шлюза
REMOVED = {"adm.set.svc.token"}
HOSTS = {"adm.set.svc.zone_conf": LONDON}                  # пояс хоста снимка; прочие — пояс стенда


def bad(w: World) -> None:
    """В файле — пояс с опечаткой: запись операцией такого не пропустит, так пишут только руками."""
    w.agent.api("settings")._conf.put(TIMEZONE, "Europe/Moskva")


def restarts(conf: dict[str, str], *, refused: bool = False) -> WorldFn:
    """Установка `held`; служба хоста перезапускает интерфейс и службу агента (модель хоста их не ведёт), а `refused` —
    отказывает в перезапуске интерфейса своим текстом."""
    base = held(conf)

    async def build(w: World) -> None:
        await base(w)
        if refused:
            w.agent.host.refuse("iface.restart", "failed", detail="awg-quick: интерфейс не поднялся")
        else:
            w.agent.host.answer("iface.restart").answer("unit.restart")
    return build


def prepared(conf: dict[str, str] | None = None, *, typo: bool = False) -> WorldFn:
    """Установка `held`; `typo` — ключ пояса с опечаткой, иначе — подготовлен переезд: второй интерфейс поднят."""
    base = held(conf)

    async def build(w: World) -> None:
        await base(w)
        if typo:
            bad(w)
        else:
            await w.wire(w.admin, migration_api.Api, "migration", "prepare", None, None)
    return build


def _shot(sid: str, steps: tuple, world: WorldFn, *, ready: tuple = (start(""),), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


SVC = opened("svc")
SHOTS = (
    _shot("adm.set.svc", (press("set:svc:open::"),), held(HOST)),
    _shot("adm.set.svc.zone_conf", (press("set:svc:open::"),), held()),
    _shot("adm.set.svc.zone_bad", (press("set:svc:open::"),), prepared(typo=True)),
    _shot("adm.set.svc.mig", (press("set:svc:open::"),), prepared(HOST)),
    _shot("adm.set.svc.running", (press("set:svc:open::"),), held(HOST, moving=True)),
    _shot("adm.set.svc.awg", (press(AWG),), held(HOST), ready=SVC),
    _shot("adm.set.svc.awg.yes", (press("set:svc:do:awg!:"),), restarts(HOST), ready=(*SVC, press(AWG))),
    _shot("adm.set.svc.awg.fail", (press("set:svc:do:awg!:"),), restarts(HOST, refused=True), ready=(*SVC, press(AWG))),
    _shot("adm.set.svc.bot", (press(BOT),), held(HOST), ready=SVC),
    _shot("adm.set.svc.bot.yes", (press("set:svc:do:bot!:"),), restarts(HOST), ready=(*SVC, press(BOT))),
    _shot("adm.set.svc.zone", (press(PICK),), held(HOST), ready=SVC, title="сервис: выбор часового пояса"),
    _shot("adm.set.svc.zone.done", (press(PICK + "UTC+3"),), held(HOST), ready=(*SVC, press(PICK)),
          title="сервис: пояс выбран касанием — экран уже в нём"),
    _shot("adm.set.svc.zone.edit", (press(EDIT),), held(HOST), ready=(*SVC, press(PICK)),
          title="сервис: свой часовой пояс — приглашение"),
    _shot("adm.set.svc.zone.edit.done", (text("4"),), held(HOST), ready=(*SVC, press(PICK), press(EDIT)),
          title="сервис: свой сдвиг без «UTC» — записан словом ключа"),
    _shot("adm.set.svc.zone.edit.bad", (text("Mars/Base"),), held(HOST), ready=(*SVC, press(PICK), press(EDIT)),
          title="сервис: такого пояса нет — переспрос"),
)


@pytest.fixture
def host_zone(request, monkeypatch):
    monkeypatch.setenv("TZ", HOSTS.get(request.node.callspec.params["shot"].id, ZONE))


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_service_is_what_the_admin_sees(shot, host_zone, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
