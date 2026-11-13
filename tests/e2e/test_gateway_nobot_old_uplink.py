"""Диалог «Завершить переезд?» и шлюзы на прежнем аплинке: «без бота» — по номеру слота.

Перечень сервисов несёт (имя, бот, слот); подсказку «подтверди командой на шлюзе»
получает тот слот, чей шлюз без бота по тому же правилу, что у остальных экранов
слота, — даже когда имя у него то же, что у слота с ботом. Слот с ботом — прежняя
строка со ссылкой на его бота.

Цена ошибки: два слота с одним именем — слоту без бота показан чат бота, которого
нет, и новый аплинк не подтверждён до финала (шлюз теряет связь); слоту с ботом —
команда на шлюзе вместо его чата.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.texts import migration as tm
from awgbot.agent.migration.model import FinishPreview
from awgbot.common import config
from tests.botagent import Thin
from tests.e2e.test_gateway_rekey_ui import _acb, _edits

pytestmark = pytest.mark.e2e

BOT_A = {"username": "DUMMY_a_gw_bot", "name": "DUMMY"}
BOT_B = {"username": "DUMMY_b_gw_bot", "name": "DUMMY"}


def _finish(services, monkeypatch, old, off):
    monkeypatch.setattr(services, "migration_available", lambda: True)
    monkeypatch.setattr(services, "migration_running", lambda: True)
    monkeypatch.setattr(services.agent.migration, "finish_preview",
                        lambda: FinishPreview(pairs=0, dropped=[], twinless=[]))
    monkeypatch.setattr(services, "gwcfg_old_uplink", lambda: list(old))
    monkeypatch.setattr(services, "gateway_bot_is_off", lambda slot: slot in off)
    monkeypatch.setattr(services, "gwlink_agent_caps", lambda slot: [])
    monkeypatch.setattr(services, "gwlink_snapshot", lambda slot: {})


async def _text(services, fake_bot) -> str:
    services.ensure_admin_client()                     # администратор — участник: экран переезда ему
    cb, nav = _acb(fake_bot)
    await Thin(services, config.ADMIN_ID, role="admin")(sh.migration_action, cb, SetCB(sec="mig", act="do", key="finish"))
    return _edits(nav)[-1][0]


@pytest.mark.parametrize("off", [{2}, {1}], ids=["second-without", "first-without"])
async def test_two_slots_with_one_name_get_the_hint_of_their_own_slot(services, fake_bot, monkeypatch, off):
    old = [("«NASPi»", BOT_A, 1), ("«NASPi»", BOT_B, 2)]
    _finish(services, monkeypatch, old, off)
    text = await _text(services, fake_bot)
    bot = getattr(services, "bot_username", "") or ""
    assert text == tm.migration_finish_confirm([], old, bot, no_bot=frozenset(off))
    with_bot = BOT_A if off == {2} else BOT_B
    without = BOT_B if off == {2} else BOT_A
    assert f"https://t.me/{with_bot['username']}" in text, "слот с ботом потерял ссылку на своего бота"
    assert without["username"] not in text, "слоту без бота показан чат бота"
    assert text.count("<code>sudo awg-bot ask</code>") == 1


async def test_slots_with_a_bot_keep_the_former_lines(services, fake_bot, monkeypatch):
    old = [("«NASPi»", BOT_A, 1), ("«NASPi»", BOT_B, 2)]
    _finish(services, monkeypatch, old, set())
    text = await _text(services, fake_bot)
    assert text == tm.migration_finish_confirm([], old, getattr(services, "bot_username", "") or "")
    assert "sudo awg-bot ask" not in text


async def test_a_renamed_slot_is_still_told_by_its_number(services, fake_bot, monkeypatch):
    """Имя в перечне и имя слота сейчас разошлись (переименование между вызовами) — решает номер."""
    old = [("«old name»", BOT_A, 3)]
    _finish(services, monkeypatch, old, {3})
    monkeypatch.setattr(services, "_gw_display", lambda gw: "«new name»")
    text = await _text(services, fake_bot)
    assert BOT_A["username"] not in text and "<code>sudo awg-bot ask</code>" in text
