"""Мастер почтового ящика — эталоны на стенде над собранной ролью сервера: адрес, известный провайдер с подсказкой к
паролю, свои серверы одной строкой и голым именем с портом, переспросы, пароль удачей и неудачей входа, смена ящика,
«изменить» у ответа и мастер, начатый из «Уведомлений». Сеть почты — подставная по протоколу модуля.

Цена ошибки: пароль в чате или на экране; ящик записан без удачного входа; подсказка не того провайдера; переспрос,
который закрывает ввод.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings_mail import mailed, opened
from tests5.service.notify._make import FakeNet, NetFail

SETUP = "set:email:do:setup:"
PASSWORD = "DUMMY-app-password"
REFUSED = mailed(box=False, fail=NetFail("login", "IMAP: [AUTHENTICATIONFAILED] Invalid credentials"))
# незнакомый домен: адрес, затем серверы
OWN = (text("admin@example.org"), text("imap.example.org:993"), text("smtp.example.org:465"))


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, *, ready: tuple = (), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world or mailed(box=False), title or catalog.load("admin")[sid][0], me=ADMIN,
                ready=(*opened(), *ready))


# у 4.2.0 мастер шёл сообщениями без черновика: «изменить» у ответа, пустого пароля и мастера, начатого из
# «Уведомлений», в наборе не было
ADDED = {"adm.set.email.setup.redo", "adm.set.email.password.empty", "adm.set.email.setup.notify"}
SHOTS = (
    _shot("adm.set.email.setup", (press(SETUP),)),
    _shot("adm.set.email.change", (press(SETUP),), mailed()),
    _shot("adm.set.email.setup.known", (text("admin@gmail.com"),), ready=(press(SETUP),)),
    _shot("adm.set.email.setup.icloud", (text("box@icloud.com"),), ready=(press(SETUP),)),
    _shot("adm.set.email.setup.unknown", (text("admin@example.org"),), ready=(press(SETUP),)),
    _shot("adm.set.email.bad_host", (text("imap.corp.example:0"),), ready=(press(SETUP), OWN[0])),
    _shot("adm.set.email.bare_host", (text("imap.corp.example"),), ready=(press(SETUP), OWN[0])),
    _shot("adm.set.email.port.bad", (text("99999"),), ready=(press(SETUP), OWN[0], text("imap.corp.example"))),
    _shot("adm.set.email.smtp", (OWN[1],), ready=(press(SETUP), OWN[0])),
    _shot("adm.set.email.password", (OWN[2],), ready=(press(SETUP), *OWN[:2])),
    _shot("adm.set.email.saved", (text(PASSWORD),), ready=(press(SETUP), text("admin@gmail.com"))),
    _shot("adm.set.email.refused", (text(PASSWORD),), REFUSED,
          ready=(press(SETUP), text("admin@gmail.com"))),
    _shot("adm.set.email.own.saved", (text("DUMMY-password"),), ready=(press(SETUP), *OWN)),
    _shot("adm.set.email.password.empty", (text(" "),), ready=(press(SETUP), text("admin@gmail.com")),
          title="мастер почты: пароль пустой — переспрос"),
    _shot("adm.set.email.setup.redo", (press("set:email:do:setup_redo:imap"),), ready=(press(SETUP), *OWN),
          title="мастер почты: «изменить» у IMAP — тот же вопрос"),
    Shot("adm.set.email.setup.notify", "admin", (text(PASSWORD),), mailed(box=False),
         "мастер почты из «Уведомлений»: ящик подключён, аварии на e-mail включены", me=ADMIN,
         ready=(start(""), press("set:root:open::"), press("set:notify:open::"), press("set:email:do:setup:notify"),
                text("admin@gmail.com"))),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_mail_wizard_is_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone, nets={"notify.mail": FakeNet()}) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
