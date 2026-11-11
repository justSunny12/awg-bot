"""«⚠️ Замечания при запуске»: замечание, собранное готовой разметкой (ссылка на
карточку шлюза, имя уже экранировано — `Markup`), идёт в сообщение как есть;
простые строки (в них бывает str(e) с угловыми скобками) экранируются, как и
прежде.

Цена ошибки: «Шлюз &lt;a href=&quot;https://t.me/…?start=gw-1&quot;&gt;…»
буквами — администратор видит мусор вместо имени шлюза в первом же сообщении
после запуска; ослабленное экранирование простых строк — отправка с разметкой из
текста ошибки отвергается, и замечания не приходят вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.runtime import preflight
from awgbot.util.textfmt.base import Markup

from tests.integration.test_gateway_slots import two

pytestmark = pytest.mark.integration
__all__ = ["two"]


def test_ready_markup_is_kept_and_plain_lines_are_escaped():
    link = Markup('Шлюз <a href="https://t.me/DUMMY_bot?start=gw-1">A&amp;B</a> отвечает, но интернета за ним нет')
    msg = preflight.format_warnings([link, "ошибка <Foo object at 0x1> & прочее", "проверь `awg show`"])
    assert '<a href="https://t.me/DUMMY_bot?start=gw-1">A&amp;B</a> отвечает' in msg, msg
    assert "&lt;a href" not in msg and "&amp;amp;" not in msg, msg
    assert "&lt;Foo" in msg and "&amp; прочее" in msg and "<code>awg show</code>" in msg, msg


def test_the_active_gateway_warning_reaches_the_message_as_a_link(two, services, monkeypatch):
    monkeypatch.setattr(services, "bot_username", "DUMMY_bot", raising=False)
    services.probe[1] = "no_path"
    warns = services.routing_startup_warnings()
    assert warns and all(isinstance(w, Markup) for w in warns), warns
    msg = preflight.format_warnings(warns)
    assert '<a href="https://t.me/DUMMY_bot?start=gw-1">NASPi</a>' in msg, msg
    assert "&lt;a" not in msg and "&quot;" not in msg, msg


def test_a_standby_gateway_name_with_markup_characters_is_escaped_once(two, services, monkeypatch):
    admin, g1, g2 = two
    monkeypatch.setattr(services, "_gw_display", lambda g: "Pi<2>&Co" if g.id == 2 else "NASPi", raising=False)
    services.probe[2] = "down"
    msg = preflight.format_warnings(services.routing_startup_warnings())
    assert "Pi&lt;2&gt;&amp;Co" in msg and "&amp;lt;" not in msg, msg
