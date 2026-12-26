"""«✉️ E-mail» — эталоны на стенде над собранной ролью сервера: раздел без ящика и с ящиком, проверка входа и
тест-письмо удачей и неудачей, вопрос «отключить почту?», адрес для кода вводом и кнопкой «↩️ Сам ящик», опрос ящика
и длина кода выбором слоем. Сеть почты — подставная по протоколу модуля; ящик пишет администратор операцией, как из
чата. Мастер ящика — не здесь.

Цена ошибки: экран говорит «проверен», а вход не прошёл; ответ почтового сервера с разметкой ломает сообщение;
почта стёрта без вопроса; выбор пишет значение, которого не предлагали.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.settings import api as settings_api
from awgbot.proto.types import Port
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings import host
from tests5.service.notify._make import FakeNet, NetFail

DRAFT = Draft(login="admin@example.org", password="DUMMY-password", imap_host="imap.example.org", imap_port=Port(993),
              smtp_host="smtp.example.org", smtp_port=Port(465))
OTHER = {"email.resume_address": "codes@example.org"}
EDIT, POLL, CODE = ("set:email:edit:email.resume_address:", "set:email:pick:email.poll_interval_sec:",
                    "set:email:pick:email.resume_code_len:")


def mailed(conf: dict[str, str] | None = None, *, box: bool = True, checked: bool = True, fail: Any = None) -> WorldFn:
    """Установка с людьми и ящиком: `checked` — вход проверен до снимка, `fail` — отказ сети почты на шаге снимка."""
    async def build(w: World) -> None:
        host(w)
        await A.people(w)
        net = w.agent.nets["notify.mail"]
        if box:
            await w.wire(w.admin, mail_api.Api, "notify.mail", "put", DRAFT)
        for key, value in (conf or {}).items():
            await w.wire(w.admin, settings_api.Api, "settings", "set", key, value)
        if box and checked:
            await w.wire(w.admin, mail_api.Api, "notify.mail", "check")
        net.fail = fail
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def opened() -> tuple:
    return start(""), press("set:root:open::"), press("set:email:open::")


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, *, ready: tuple = opened(), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world or mailed(), title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


# у 4.2.0 опрос и длина кода перебирались по кругу одной кнопкой; теперь — выбор слоем; выключения выхода
# из паузы касанием, переспроса адреса и опроса не кратного минуте в наборе не было
ADDED = {"adm.set.email.poll", "adm.set.email.poll.done", "adm.set.email.code", "adm.set.email.code.done",
         "adm.set.email.toggle", "adm.set.email.resume_addr.bad", "adm.set.email.poll.odd"}
# перебор по кругу заменён выбором слоем: кнопки перебора — устаревшие
REMOVED = {"adm.set.email.cycle.poll", "adm.set.email.cycle.code"}
SHOTS = (
    _shot("adm.set.email", (press("set:email:open::"),), mailed(box=False), ready=opened()[:2]),
    _shot("adm.set.email.on", (press("set:email:open::"),), ready=opened()[:2]),
    _shot("adm.set.email.unchecked", (press("set:email:open::"),), mailed({"email.resume_enabled": "false"}, checked=False),
          ready=opened()[:2]),
    _shot("adm.set.email.poll.odd", (press("set:email:open::"),), mailed({"email.poll_interval_sec": "90"}),
          ready=opened()[:2], title="e-mail: опрос, записанный руками не кратно минуте"),
    _shot("adm.set.email.check", (press("set:email:do:check:"),)),
    _shot("adm.set.email.check.fail", (press("set:email:do:check:"),), mailed(fail=NetFail("login", "IMAP: [AUTHENTICATIONFAILED] Invalid"))),
    _shot("adm.set.email.test", (press("set:email:do:test:"),)),
    _shot("adm.set.email.test.fail", (press("set:email:do:test:"),), mailed(fail=NetFail("refused", "SMTP 535 bad credentials"))),
    _shot("adm.set.email.forget", (press("set:email:do:forget:"),)),
    _shot("adm.set.email.forget.yes", (press("set:email:do:forget!:"),), ready=(*opened(), press("set:email:do:forget:"))),
    _shot("adm.set.email.toggle", (press("set:email:toggle:email.resume_enabled:off"),),
          title="e-mail: выход из паузы выключен касанием"),
    _shot("adm.set.email.resume_addr", (press(EDIT),)),
    _shot("adm.set.email.resume_addr.done", (text("codes@example.org"),), ready=(*opened(), press(EDIT))),
    _shot("adm.set.email.resume_addr.bad", (text("не адрес"),), ready=(*opened(), press(EDIT)),
          title="адрес для кода: не адрес почты — переспрос"),
    _shot("adm.set.email.resume_addr.self", (press("set:email:do:resume_self:"),), mailed(OTHER), ready=(*opened(), press(EDIT))),
    _shot("adm.set.email.resume_addr.self.same", (press("set:email:do:resume_self:"),), ready=(*opened(), press(EDIT))),
    _shot("adm.set.email.poll", (press(POLL),), title="e-mail: опрос ящика — выбор"),
    _shot("adm.set.email.poll.done", (press(f"{POLL}300"),), ready=(*opened(), press(POLL)),
          title="e-mail: опрос ящика выбран"),
    _shot("adm.set.email.code", (press(CODE),), title="e-mail: длина кода — выбор"),
    _shot("adm.set.email.code.done", (press(f"{CODE}12"),), ready=(*opened(), press(CODE)), title="e-mail: длина кода выбрана"),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_mail_section_is_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone, nets={"notify.mail": FakeNet()}) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
