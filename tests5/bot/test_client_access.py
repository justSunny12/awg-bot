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
from awgbot.bot.keyboards.client import client_main
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel import client as words


CLOCK = Clock(timezone.utc, datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc))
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
    assert CLOCK.date(RESET) in lines["traffic"] and "03:30" in lines["traffic"]
    assert CLOCK.dt_bare(END) in lines["paused"]
    assert all("UTC" not in x for x in lines.values()), "метка пояса уже стоит строкой выше"


def test_a_pause_without_a_term_names_none():
    assert "None" not in _line("paused") and len(_line("paused")) < len(_line("paused", END))


def _sub(**over: object) -> str:
    said = {"paused": False, "expired": False, "end": END, "warned": False, **over}
    return words.subscription_line(CLOCK, "test_bot", **said)


def test_the_subscription_line_says_how_it_ends():
    plain, warned, gone, never = _sub(), _sub(warned=True), _sub(expired=True), _sub(end=None)
    assert len({plain, warned, gone, never}) == 4
    assert all(CLOCK.dt(END) in x for x in (plain, warned, gone)) and "UTC" in plain
    assert _sub(paused=True, warned=True) == plain, "срок на паузе заморожен: «истекает» было бы неправдой"
    assert _sub(paused=True, end=None) == never
    assert _sub(expired=True, end=None) != never


def test_the_access_through_gateways_is_not_offered_after_the_end_of_the_subscription():
    def pressed(**over: bool) -> list[list[str]]:
        kb = client_main(**{"has_devices": True, "rf_visible": True, "expired": False, "can_add": True, **over}, profile=3)
        return [[b.text for b in row] for row in kb.inline_keyboard]
    assert pressed()[-2:] == [[words.RF_BUTTON, words.SUBSCRIPTION], [words.HELP]]
    assert pressed(expired=True)[-2:] == [[words.SUBSCRIPTION], [words.HELP]]
    assert pressed(rf_visible=False)[-1] == pressed(rf_visible=False, expired=True)[-1] == [words.SUBSCRIPTION, words.HELP]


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
