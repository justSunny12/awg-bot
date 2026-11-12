"""Всплывашка итога «✍️ Вернуть запись гостю», когда часть правок гостевого экземпляра заменена
более поздними решениями основы (handlers/settings/reserve/guest.py — rearm_go): имя основы — как
записано у пары, без имени — словами, как в сводке (а не запасным словом имени второго сервера);
длина — в пределе всплывашки Telegram (200 единиц UTF-16) при длинном имени и имени из эмодзи.

Нажатия идут через настоящий диспетчер роли на заглушке сессии Bot API; локальный канал к гостю —
подставной слушатель (tests/e2e/test_reserve_rearm_ui.py).

Цена ошибки: всплывашка на резерве называет основу словом про резерв; длинное имя — Telegram
отвергает ответ, и администратор видит бесконечное ожидание вместо итога.
"""
from __future__ import annotations

import pytest

from awgbot.bot.texts.reserve import section as st_t
from awgbot.runtime.pairlink import guestctl
from tests.e2e import test_reserve_rearm_ui as rui
from tests.e2e.test_reserve_move_ui import _toast
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.e2e
rsv = rc.rsv
mv = rm.mv
ui = rui.ui                                          # мир кнопки: резерв принимает, гость только читает
YES, _Srv = rui.YES, rui._Srv

TOAST_MAX = 200


def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _peer_name(ui, name: str) -> None:
    conn = ui.svc.db._connection()
    conn.execute("UPDATE reserve_peer SET name = ?", (name,))
    conn.commit()


async def test_without_a_peer_name_the_toast_names_the_primary_in_words(ui, monkeypatch):
    _peer_name(ui, "")
    monkeypatch.setattr(guestctl, "_server", _Srv(superseded=2))
    t = _toast(await ui.run.press(YES))
    assert t.show_alert is True and t.text == st_t.rearm_done_superseded(2, ""), t.text
    fallback = ui.svc.reserve_peer_name()
    assert fallback and fallback not in t.text and "«" not in t.text, "без имени — запасное слово в кавычках"


@pytest.mark.parametrize("name", ["Ж" * 64, "\U0001F680" * 64, "\U0001F468‍\U0001F469‍\U0001F467" * 20])
async def test_a_long_or_emoji_name_keeps_the_toast_within_the_limit(ui, monkeypatch, name):
    _peer_name(ui, name)
    monkeypatch.setattr(guestctl, "_server", _Srv(superseded=3))
    t = _toast(await ui.run.press(YES))
    assert t.show_alert is True and _u16(t.text) <= TOAST_MAX, _u16(t.text)
    full = st_t.rearm_done_superseded(3, name)
    assert t.text == full if _u16(full) <= TOAST_MAX else t.text.endswith("…"), t.text
