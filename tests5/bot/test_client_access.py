"""Почему доступа нет — на главной пользователя (`bot/handlers/client/main.py`, слова — `render/panel/client`): от самой
сильной причины и с моментом, когда доступ вернётся; истёкшую подписку говорит её же строка.

Цена ошибки: человек ждёт сброса трафика, хотя доступ закрыл администратор; видит «на паузе до» без срока или
просроченную подписку «до …»; доступ закрыт, а главная об этом молчит.
"""
from __future__ import annotations

import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace

from awgbot.agent.routing.model import Subject, Switch
from awgbot.bot.handlers.client import main
from awgbot.bot.keyboards import client as kb
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel import client as words
from awgbot.render.timeutil import left_brief


CLOCK = Clock(timezone.utc, datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc), viewer=True)
RESET = Moment("2027-01-01T03:30:00+00:00")
END = Moment("2026-12-20T18:05:00+00:00")


def _closed(*reasons: str, pause: object = None) -> str:
    return main.closed_by(SimpleNamespace(reasons=list(reasons)), SimpleNamespace(pause=pause))


def _line(closed: str, until: Moment | None = None) -> str:
    return words.access_line(CLOCK, closed, resets_at=RESET, pause_until=until)


def test_the_strongest_reason_is_the_one_that_is_said():
    pause = SimpleNamespace(mode="admin_fixed")
    assert _closed() == _closed("expiry") == ""
    assert _closed("traffic_profile", "expiry") == _closed("traffic_profile", "paused", pause=pause) == "traffic"
    assert _closed("traffic_profile", "admin_notified", "paused", pause=pause) == "admin", "сброс трафика доступ не вернёт"


def test_a_pause_given_by_the_agent_is_shown_whatever_the_reasons():
    """Скрытую приостановку агент не отдаёт вовсе: что пришло, то и видно."""
    assert _closed(pause=SimpleNamespace(mode="user")) == "paused"


def test_the_line_says_when_the_access_returns_and_is_bold():
    assert _line("") == ""
    lines = {c: _line(c, END) for c in ("admin", "traffic", "paused")}
    assert len(set(lines.values())) == 3 and all(x.startswith("<b>") and x.endswith("</b>") for x in lines.values())
    assert CLOCK.tg_dt(RESET) in lines["traffic"] and CLOCK.tg_dt(END) in lines["paused"]


def test_a_pause_without_a_term_names_none():
    assert "None" not in _line("paused") and len(_line("paused")) < len(_line("paused", END))


def _sub(**over: object) -> SimpleNamespace:
    return SimpleNamespace(**{"pause": None, "status": "active", "warned": False, "end_shown": END, **over})


def test_the_main_speaks_of_the_subscription_only_when_it_asks_for_it():
    own, admins = SimpleNamespace(mode="user"), SimpleNamespace(mode="admin_fixed")
    assert main.ending(_sub()) == main.ending(_sub(end_shown=None)) == ""
    assert main.ending(_sub(warned=True)) == "expiring" and main.ending(_sub(status="expired", warned=True)) == "expired"
    assert main.ending(_sub(pause=own, warned=True)) == "paused", "срок на паузе заморожен: «истекает» было бы неправдой"
    assert main.ending(_sub(pause=admins)) == "halted"


def _fold(ending: str, **over: object) -> str:
    said = {"end": END, "balance": 7, "until": None, "frozen_s": 3 * 86400, **over}
    return words.ending_fold(CLOCK, ending, **said)


def test_the_block_of_the_subscription_says_how_it_ends():
    assert _fold("") == ""
    soon, gone, own, admins = _fold("expiring"), _fold("expired"), _fold("paused", until=RESET), _fold("halted")
    assert len({soon, gone, own, admins}) == 4 and all(words.SUBSCRIPTION in x for x in (soon, gone, own, admins))
    assert all(CLOCK.tg_r(END) in x and CLOCK.tg_dt(END) in x for x in (soon, gone))
    assert (words.RENEW in gone) and not any(words.RENEW in x for x in (soon, own, admins))
    assert CLOCK.tg_dt(RESET) in own and CLOCK.tg_dt(END) not in own, "замороженный конец — не дата, а остаток"
    assert all(left_brief(3 * 86400) in x for x in (own, admins)) and "None" not in admins + own


def test_a_subscription_that_ended_without_a_date_names_none():
    assert "None" not in _fold("expired", end=None) and words.RENEW in _fold("expired", end=None)


def test_the_row_of_the_main_gives_or_adds_the_first_device():
    given, add, none = (kb.main_row(has_devices=h, can_add=c) for h, c in ((True, True), (False, True), (False, False)))
    assert given == kb.main_row(has_devices=True, can_add=False) and given.count("<tg-button ") == 3
    assert add.count("<tg-button ") == 1 and 'style="primary"' in add and none == ""


def test_the_screens_of_the_user_and_the_holder_read_no_shown():
    """«Как видит владелец» читает только экран администратора; экраны людей — `reasons`, срезанные агентом."""
    root = pathlib.Path(main.__file__).parents[1]
    files = sorted((root / "client").rglob("*.py")) + [root / "friend.py"]
    assert [str(f) for f in files if ".shown" in f.read_text(encoding="utf-8")] == []


def test_a_broken_layer_is_unavailable_to_the_user_and_the_holder():
    """Обвязка сломана: человеку — то же «недоступен», что при молчащем шлюзе; причина — дело администратора."""
    on = Switch(device=1, on=True, owner=3, held=False, allowed=True, gateway=False)
    seen = {st: main.rf_state(Subject(profile=3, state=st, devices=[on], lent=[], on=1, total=1))
            for st in ("broken", "down", "up")}
    assert seen == {"broken": "down", "down": "down", "up": "up"}
