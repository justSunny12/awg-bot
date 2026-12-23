"""«💳 Подписка» пользователя — эталоны по целевой карте экранов на стенде над собранной ролью сервера (слова 4.2.0
заменены намеренно): экран подписки во всех состояниях, ссылка на него и кнопка уведомления, пауза с пресетом и своим
числом, аварийный код, снятие, отсрочка.

Цена ошибки: пользователь ставит паузу и теряет бота, не узнав, как её снять; видит «активна» при закрытом
администратором доступе; берёт отсрочку дважды или не видит, чем за неё платит.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Awaitable, Callable

import pytest

from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.settings import api as settings_api
from awgbot.agent.subscription import _pause
from awgbot.agent.subscription.model import PAUSE_YEAR
from awgbot.bot.callbacks import CancelCB, GraceCB, Menu, NoteCB, PauseCB
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take, text
from tests5.bot.screens.kit.world import PERSON, World
from tests5.bot.screens.test_client_main import (_admin_paused, _admin_silent, _expired, _expiring, _paused, vasya)

ME = 3                                                   # профиль «Васи»: №1 служебный, №2 администратора
G = P.G
CODE = "DUMMYCODE"
BOX = "box@example.com"
INFO = press(Menu(action="info").pack())
ASK = press(PauseCB(action="ask", ref=ME).pack())
PICK = press(PauseCB(action="pick", ref=ME, days=7).pack())
OTHER = press(PauseCB(action="other", ref=ME).pack())
RESUME = press(PauseCB(action="resume", ref=ME).pack())
MAIN = start("")
WorldFn = Callable[[World], Awaitable[None]]


async def _mail(w: World, cid: int, devs: list) -> None:
    await w.wire(w.admin, mail_api.Api, "notify.mail", "put",
                 Draft(login=BOX, password="dummy", imap_host="imap.example.com", imap_port=993,
                       smtp_host="smtp.example.com", smtp_port=587))


async def _blocked(w: World, cid: int, devs: list) -> None:
    await P.block(w, cid, "admin_notified", None)


async def _soon(w: World, cid: int, devs: list) -> None:
    # порог «7 дней» и предложение отсрочки — уведомлением до ленты; оба чата открыты
    assert await W.seen(w, PERSON) and await W.seen(w, w.admin, "Admin")
    await P.dates(w, cid, datetime(2025, 9, 22, 12, 0, tzinfo=P.YEKT), datetime(2026, 9, 22, 12, 0, tzinfo=P.YEKT))
    P.expiry_tick(w)


def year_credit(days: int, *, spent: bool = False) -> WorldFn:
    """Годовая подписка, чей счёт паузы начислен по `days` дней за год; `spent` — весь израсходован паузой,
    кончившейся по сроку."""
    async def build(w: World) -> None:
        W.at(w, P.NOW - timedelta(days=days + 1))
        await W.admin(w)
        await w.wire(w.admin, settings_api.Api, "settings", "set", PAUSE_YEAR.key, str(days))
        cid = await P.owner(w, "Вася", PERSON)
        await P.device(w, PERSON, cid, "Телефон")
        if spent:
            await P.pause(w, PERSON, cid, days)
        W.at(w, P.NOW)
        P.expiry_tick(w)
        await P.alive(w)
    return build


ONE = vasya(["Телефон"])
PHONE = ["Телефон"]


def _sub(sid: str, world: WorldFn, title: str, times: frozenset[str] = frozenset()) -> Shot:
    return Shot(sid, "client", (INFO,), world, title, ready=(MAIN,), times=times)


def _halted(until: str) -> frozenset[str]:
    """Статус и строка паузы: метка пояса стоит рядом, у конца срока, — второй раз экран её не ставит."""
    return frozenset({f"на паузе до {until}", f"с 15.09 по {until}"})


# экраны, которых в 4.2.0 не было
ADDED = {"cl.sub.unlimited", "cl.sub.blocked", "cl.pause.resume.silent"}
# накопленный трафик через шлюзы экран подписки больше не читает
REMOVED = {"cl.sub.rf_bytes"}
SHOTS = (
    _sub("cl.sub", ONE, "💳 Подписка: годовая активна"),
    _sub("cl.sub.month", vasya(PHONE, kind="month"), "💳 Подписка: ежемесячная"),
    _sub("cl.sub.never", vasya(PHONE, kind="never"), "💳 Подписка: бессрочная"),
    _sub("cl.sub.rf", vasya(PHONE, limit=5, rf=True), "💳 Подписка: с РФ-доступом"),
    _sub("cl.sub.capped", vasya(PHONE, traffic=50 * G), "💳 Подписка: лимит трафика"),
    _sub("cl.sub.unlimited", vasya(PHONE, limit=0), "💳 Подписка: устройств без лимита"),
    _sub("cl.sub.expiring", vasya(PHONE, after=_expiring), "💳 Подписка: истекает"),
    _sub("cl.sub.expired", vasya(PHONE, after=_expired), "💳 Подписка: истекла", frozenset({"истекла 10.09 12:00"})),
    _sub("cl.sub.paused", vasya(PHONE, after=_paused), "💳 Подписка: своя пауза", _halted("25.09 12:00")),
    _sub("cl.sub.admin_paused", vasya(PHONE, after=_admin_paused), "💳 Подписка: приостановлена администратором"),
    _sub("cl.sub.blocked", vasya(PHONE, after=_blocked), "💳 Подписка: заблокирована администратором без паузы"),
    _sub("cl.sub.no_days", year_credit(1, spent=True), "💳 Подписка: дней паузы нет"),
    _sub("cl.sub.admin_silent", vasya(PHONE, after=_admin_silent),
         "💳 Подписка: тихая пауза администратора не видна"),
    Shot("cl.link.sub", "client", (start("sub"),), ONE, "ссылка на подписку"),
    Shot("cl.link.sub.live", "client", (start("sub"),), ONE, "ссылка на подписку при живом меню — правкой на месте",
         ready=(MAIN,)),
    Shot("cl.link.sub.new", "client", (start("sub-n"),), ONE,
         "ссылка на подписку из уведомления — новым сообщением", ready=(MAIN,)),
    Shot("cl.note.sub", "client", (press(NoteCB(kind="sub", ref=0).pack()),), vasya(PHONE, after=_soon),
         "кнопка уведомления — подписка новым меню"),
    Shot("cl.pause.ask", "client", (ASK,), ONE, "⏸️ Пауза: пресеты дней", ready=(MAIN, INFO)),
    Shot("cl.pause.ask.few", "client", (ASK,), year_credit(5), "⏸️ Пауза: дней меньше пресета",
         ready=(MAIN, INFO)),
    Shot("cl.pause.ask.none", "client", (ASK,), year_credit(1, spent=True), "⏸️ Пауза: дней нет — отказ",
         ready=(MAIN,)),
    Shot("cl.pause.ask.mail", "client", (ASK,), vasya(PHONE, after=_mail),
         "⏸️ Пауза: почтовый выход есть — без предупреждения", ready=(MAIN, INFO)),
    Shot("cl.pause.pick.mail", "client", (PICK,), vasya(PHONE, after=_mail),
         "пауза на 7 дней — итог, аварийный код, подписка", ready=(MAIN, INFO, ASK), times=_halted("22.09 12:00")),
    Shot("cl.pause.pick", "client", (PICK,), ONE, "пауза на 7 дней — итог и подписка", ready=(MAIN, INFO, ASK),
         times=_halted("22.09 12:00")),
    Shot("cl.pause.other", "client", (OTHER,), ONE, "пауза: своё число — приглашение", ready=(MAIN, INFO, ASK)),
    Shot("cl.pause.other.bad", "client", (text("100"),), ONE, "пауза: своё число вне диапазона",
         ready=(MAIN, INFO, ASK, OTHER)),
    Shot("cl.pause.other.done", "client", (text("10"),), ONE, "пауза: своё число — итог",
         ready=(MAIN, INFO, ASK, OTHER), times=_halted("25.09 12:00")),
    Shot("cl.pause.other.cancel", "client", (press(CancelCB(kind="sub").pack()),), ONE,
         "пауза: «✖️ Отмена» ввода — подписка", ready=(MAIN, INFO, ASK, OTHER)),
    Shot("cl.pause.cancel", "client", (press(PauseCB(action="cancel", ref=ME).pack()),), ONE,
         "пауза: «⬅️ Отмена» — подписка", ready=(MAIN, INFO, ASK)),
    Shot("cl.pause.resume", "client", (RESUME,), vasya(PHONE, after=_paused), "▶️ Снять паузу", ready=(MAIN, INFO)),
    Shot("cl.pause.resume.admin", "client", (RESUME,), vasya(PHONE, after=_admin_paused),
         "снять паузу администратора — отказ", ready=(MAIN,)),
    Shot("cl.pause.resume.silent", "client", (RESUME,), vasya(PHONE, after=_admin_silent),
         "снять тихую паузу администратора — её для пользователя нет", ready=(MAIN,)),
    Shot("cl.pause.resume.none", "client", (RESUME,), ONE, "снять паузу, которой нет — отказ", ready=(MAIN,)),
    Shot("cl.grace.take", "client", (press(GraceCB(action="take", ref=ME).pack()),), vasya(PHONE, after=_soon),
         "«Продли чуток?» на уведомлении — отсрочка"),
    Shot("cl.grace.stale", "client", (press(GraceCB(action="take", ref=ME).pack()),), vasya(PHONE, kind="month"),
         "отсрочка неактуальна", ready=(MAIN,)),
    Shot("cl.grace.foreign", "client", (press(GraceCB(action="take", ref=99).pack()),), vasya(PHONE, after=_soon),
         "отсрочка с чужим номером профиля — отказ"),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_subscription_section_is_the_one_of_the_target_map(shot, tmp_path, monkeypatch, sockdir):
    monkeypatch.setattr(_pause, "code", lambda ctx: CODE)
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
