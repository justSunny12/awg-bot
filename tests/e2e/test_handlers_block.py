"""E2E: admin-хендлеры ручной блокировки/разблокировки (callback-и BlockCB).

Экраны веток (с паузой и без, тихие и с уведомлением, отмена, разблокировка) —
в эталоне tests/screens/admin.txt; здесь — биты блокировки в БД, пауза и
уведомления владельцу.

Проверяем маршрутизацию бита по kind (silent/notified), каскад на устройства,
проброс уведомлений через бота и ветку menu_unblock: одна причина → снимаем
сразу, несколько → диалог выбора.
"""
import pytest

from awgbot.bot.handlers import admin as admin_h
from awgbot.bot.callbacks import BlockCB
from awgbot.common import config
from awgbot.agent.blocks import ClientBlock, DeviceBlock
from tests import eventkit
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage

pytestmark = pytest.mark.e2e

ADMIN = config.ADMIN_ID


def _thin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


def _admin_cb(bot, data=""):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(data=data, message=nav, user_id=ADMIN, bot=bot), nav


# ── блок устройства ──────────────────────────────────────────────────────────
async def test_block_device_notified(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=7100)
    dc = services.add_device(client.id, "d")
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_block_do,
        cb, BlockCB(target="dev", action="block", ref=dc.device_id, kind="notified"))
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) & int(DeviceBlock.ADMIN_NOTIFIED)
    await eventkit.deliver(services, fake_bot)        # о блокировке — событием: шлёт интерфейс
    assert any(r[0] == "send_message" and r[1] == 7100 for r in fake_bot.records)  # владелец уведомлён


async def test_block_device_silent_no_owner_notice(services, fake_bot, make_active_client):
    """Тихий блок — владельцу ничего (всплывашка с «(тихо)» — снимок
    adm.dev.block.silent)."""
    client = make_active_client(tg_id=7101)
    dc = services.add_device(client.id, "d")
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_block_do,
        cb, BlockCB(target="dev", action="block", ref=dc.device_id, kind="silent"))
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) & int(DeviceBlock.ADMIN_SILENT)
    await eventkit.deliver(services, fake_bot)        # о блокировке — событием: шлёт интерфейс
    assert not any(r[0] == "send_message" and r[1] == 7101 for r in fake_bot.records), "тихий блок уведомил"


# ── блок пользователя ────────────────────────────────────────────────────────
async def test_block_client_notified_cascades(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=7102)
    dc = services.add_device(client.id, "d")
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_block_do,
        cb, BlockCB(target="cli", action="block", ref=client.id, kind="notified", days=-1))
    fresh = services.db.get_client(client.id)
    dev = services.db.get_device(dc.device_id)
    assert int(fresh.block_reason) & int(ClientBlock.ADMIN_NOTIFIED)
    assert int(dev.block_reason) & int(DeviceBlock.ADMIN_NOTIFIED)
    assert not fresh.is_paused                                # days=-1 → без приостановки


# ── разблокировка: одна причина vs несколько ─────────────────────────────────
async def test_unblock_menu_single_reason_auto(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=7103)
    dc = services.add_device(client.id, "d")
    services.block_device_manual(dc.device_id, DeviceBlock.ADMIN_NOTIFIED, notify=False)
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_unblock_menu,
        cb, BlockCB(target="dev", action="menu_unblock", ref=dc.device_id))
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) == 0                         # единственную причину сняли сразу


async def test_unblock_menu_multiple_reasons_shows_dialog(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=7104)
    dc = services.add_device(client.id, "d")
    services.block_device_manual(dc.device_id, DeviceBlock.ADMIN_SILENT, notify=False)
    services.block_device_manual(dc.device_id, DeviceBlock.USER, notify=False)
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_unblock_menu,
        cb, BlockCB(target="dev", action="menu_unblock", ref=dc.device_id))
    dev = services.db.get_device(dc.device_id)
    # две причины → диалог выбора, ничего пока не сняли
    assert int(dev.block_reason) & int(DeviceBlock.ADMIN_SILENT)
    assert int(dev.block_reason) & int(DeviceBlock.USER)


async def test_unblock_do_removes_specific_bit(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=7105)
    dc = services.add_device(client.id, "d")
    services.block_device_manual(dc.device_id, DeviceBlock.ADMIN_SILENT, notify=False)
    services.block_device_manual(dc.device_id, DeviceBlock.USER, notify=False)
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_unblock_do,
        cb, BlockCB(target="dev", action="unblock", ref=dc.device_id, kind="user"))
    dev = services.db.get_device(dc.device_id)
    assert int(dev.block_reason) & int(DeviceBlock.USER) == 0        # снят именно USER
    assert int(dev.block_reason) & int(DeviceBlock.ADMIN_SILENT)     # остальное цело


# ── блокировка профиля: пауза до снятия, без выбора срока ───────────────────

async def _pick(services, bot, client_id, *, pause: bool, notify: bool):
    """«🔒 Заблокировать» профиля — один экран с тумблерами «⏸️ Пауза» и
    «Уведомить» (снимок adm.cl.block): открыть с нужным состоянием тумблеров
    (их нажатие приходит в тот же обработчик с kind и days) и вернуть кнопки
    экрана по подписям."""
    cb, nav = _admin_cb(bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(admin_h.admin_block_menu, cb, BlockCB(
        target="cli", action="menu_block", ref=client_id, kind="notified" if notify else "silent",
        days=0 if pause else -1))
    markup = [s for s in nav.sent if s[0] == "edit_text"][-1][2]
    return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}


async def test_block_profile_with_pause_pauses_until_unblocked(services, fake_bot, make_active_client):
    """«⏸️ Пауза: вкл» и «✅ Уведомить» → «🔒 Заблокировать»: профиль
    заблокирован и подписка приостановлена до снятия блокировки (бессрочная
    админская пауза) — ни шага ввода дней, ни выбора срока. Снятие блокировки
    закрывает паузу, срок подписки возвращается. Пауза «на 7 дней» вместо
    «до снятия» оживила бы подписку посреди блокировки."""
    from awgbot.agent.enums import PauseMode
    client = make_active_client(tg_id=7110, period_kind="year")
    dc = services.add_device(client.id, "d")
    buttons = await _pick(services, fake_bot, client.id, pause=True, notify=True)
    assert "⏸️ Пауза: вкл" in buttons and "✅ Уведомить" in buttons, buttons
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_block_do, cb, BlockCB.unpack(buttons["🔒 Заблокировать"]))
    fresh = services.db.get_client(client.id)
    assert int(fresh.block_reason) & int(ClientBlock.ADMIN_NOTIFIED)
    assert fresh.is_paused and fresh.pause_mode == PauseMode.ADMIN_OPEN, fresh.pause_mode
    assert int(services.db.get_device(dc.device_id).block_reason) & int(DeviceBlock.PAUSED)
    await eventkit.deliver(services, fake_bot)        # о блокировке — событием: шлёт интерфейс
    assert any(r[0] == "send_message" and r[1] == 7110 for r in fake_bot.records), "владелец не уведомлён"

    cb2, _ = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_unblock_menu, cb2, BlockCB(target="cli", action="menu_unblock", ref=client.id))
    back = services.db.get_client(client.id)
    assert int(back.block_reason) == 0 and not back.is_paused, "снятие блокировки не закрыло паузу"
    assert back.period_end, "срок подписки не вернулся после паузы"


async def test_block_profile_without_pause_and_silently(services, fake_bot, make_active_client):
    """«⏸️ Пауза: выкл» и «☑️ Не уведомлять»: блок без паузы и без уведомления
    владельцу (карточка и всплывашка «без уведомления» — снимок adm.cl.block.silent)."""
    client = make_active_client(tg_id=7111, period_kind="year")
    buttons = await _pick(services, fake_bot, client.id, pause=False, notify=False)
    assert "⏸️ Пауза: выкл" in buttons and "☑️ Не уведомлять" in buttons, buttons
    cb, _ = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_block_do, cb, BlockCB.unpack(buttons["🔒 Заблокировать"]))
    fresh = services.db.get_client(client.id)
    assert int(fresh.block_reason) & int(ClientBlock.ADMIN_SILENT)
    assert not fresh.is_paused, "пауза без просьбы"
    await eventkit.deliver(services, fake_bot)        # о блокировке — событием: шлёт интерфейс
    assert not any(r[0] == "send_message" and r[1] == 7111 for r in fake_bot.records), "тихий блок уведомил"
    assert BlockCB.unpack(buttons["✖️ Отмена"]).action == "cancel"


async def test_block_profile_cancel_changes_nothing(services, fake_bot, make_active_client):
    """Отмена ничего не блокирует (возврат в карточку — снимок adm.cl.block.cancel)."""
    client = make_active_client(tg_id=7112)
    buttons = await _pick(services, fake_bot, client.id, pause=True, notify=True)
    cb, nav = _admin_cb(fake_bot)
    await _thin(services)(admin_h.admin_block_cancel, cb, BlockCB.unpack(buttons["✖️ Отмена"]))
    assert int(services.db.get_client(client.id).block_reason) == 0, "отмена заблокировала профиль"
