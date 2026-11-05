"""Unit: раскладка клавиатур — правила, общие для всех экранов.

- не больше десяти рядов кнопок на экране;
- в рядах по две (и по три) подписи не длиннее 18 знаков — длиннее
  Telegram режет их многоточием на телефоне;
- тумблеры — только ✅/☑️; кружки 🟢/🔴 — состоянию объектов (устройство
  онлайн), не настройкам;
- в подтверждениях первая кнопка — «⬅️ Отмена», она не красная;
- «🏠» нигде: «В меню» — «⬅️ В меню», локальная сеть — не «дом».

Правила живут в tests/screens/harness.problems и прогоняются по клавиатурам
всех снимков эталонов (tests/screens); здесь — точечные раскладки
(главная, карточки, списки) на образцовых данных и статика: клавиатуры
собираются только через ui.rows, хвосты «⬅️ Назад» / «⬅️ В меню» — только
из ui.back / ui.to_menu.
"""

from __future__ import annotations

import ast
import pathlib
from types import SimpleNamespace

import pytest

from awgbot.bot import ui
from awgbot.bot.callbacks import (BlockCB, DelDeviceCB, DeviceCB, FriendCB, RoutingCB)
from awgbot.bot.keyboards import admin as kba
from awgbot.bot.keyboards import client as kbc
from awgbot.bot.keyboards import common as kbm


def _dev(i=1, name="iPhone", **kw):
    base = dict(id=i, name=name, block_reason=0, is_managed=True, is_gateway=0, is_lent=False,
                friend=None, friend_status=None, routing_on=1, last_handshake=None,
                holder_client_id=None, owner_name="Вася", owner_tg_name="", holder_name="Коля",
                holder_tg_name="", address=f"10.8.1.{i + 1}", private_key="k")
    base.update(kw)
    return SimpleNamespace(**base)


DEVS = [_dev(1, "iPhone"), _dev(2, "MacBook", routing_on=0),
        _dev(3, "Планшет", is_lent=True, holder_client_id=9)]
MANY = [_dev(i, f"Устройство {i}") for i in range(1, 15)]
HELD = [_dev(4, "Планшет", is_lent=True)]
BLOCKED = _dev(5, "Ноут", block_reason=int(__import__("awgbot.agent.blocks", fromlist=["x"]).DeviceBlock.USER))
PENDING = _dev(6, "Другу", friend_status="pending", friend=SimpleNamespace(status="pending"))
UNMANAGED = _dev(7, "Пир", is_managed=False, private_key=None)


def _buttons(m):
    return [b for row in m.inline_keyboard for b in row]


def test_toggle_marks_are_ticks_for_both_roles():
    """Тумблеры обеих ролей берут значок из одного места: ✅ / ☑️."""
    assert (kbm._chk(True), kbm._chk(False)) == ("✅", "☑️")
    assert (kbm._tick(True), kbm._tick(False)) == ("✅", "☑️")


# ── статика: клавиатуры только из ui.rows ────────────────────────────────────

_BOT = pathlib.Path(kbm.__file__).parent.parent          # awgbot/bot


def _sources(skip_ui: bool = True):
    for path in sorted(_BOT.rglob("*.py")):
        if skip_ui and path.name == "ui.py":
            continue
        yield path, path.read_text(encoding="utf-8")


def test_keyboards_are_built_only_through_ui_rows():
    """InlineKeyboardBuilder в коде бота не используется: раскладка — рядами
    как есть (ui.rows), иначе правила раскладки проверялись бы в двух местах.
    Смотрим имена в коде, не текст: упоминание в докстринге — не использование."""
    found = set()
    for path, src in _sources(skip_ui=False):
        for node in ast.walk(ast.parse(src)):
            names = ([a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom))
                     else [node.id] if isinstance(node, ast.Name)
                     else [node.attr] if isinstance(node, ast.Attribute) else [])
            if any(n.rsplit(".", 1)[-1] == "InlineKeyboardBuilder" for n in names):
                found.add(str(path.relative_to(_BOT)))
    assert found == set(), sorted(found)


def test_tail_labels_come_only_from_ui():
    """«⬅️ Назад» и «⬅️ В меню» — только ui.back / ui.to_menu: литерал в
    модуле клавиатур — вторая копия подписи, которую правка в ui не тронет."""
    found = set()
    for path, src in _sources():
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value.replace("\ufe0f", "") in (ui.BACK_LABEL.replace("\ufe0f", ""),
                                                        ui.MENU_LABEL.replace("\ufe0f", "")):
                    found.add((str(path.relative_to(_BOT)), node.value))
    assert found == set(), found


def test_no_house_icon_in_keyboard_literals():
    """«🏠» ищем и в исходнике: кнопка может появиться только в ветке, до
    которой эталоны не дошли."""
    found = set()
    for path, src in _sources():
        if "keyboards" not in path.parts and "sections" not in path.parts:
            continue
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "🏠" in node.value:
                found.add((path.stem, node.value))
    assert found == set(), found


# ── главная и карточки пользователя и гостя ──────────────────────────────────

def test_main_client_screen_is_four_rows_at_most():
    """Главная пользователя — ряд выдачи, устройства, РФ-доступ с подпиской,
    помощь; без устройств — без ряда выдачи."""
    rows = [[b.text for b in r] for r in kbc.client_main(has_devices=True, routing_visible=True,
                                                        client_id=1).inline_keyboard]
    assert rows == [["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["📱 Устройства", "➕ Устройство"],
                    ["🇷🇺 РФ-доступ", "💳 Подписка"], ["❓ Как подключить"]], rows
    rows = [[b.text for b in r] for r in kbc.client_main(has_devices=False).inline_keyboard]
    assert rows == [["➕ Устройство"], ["💳 Подписка", "❓ Как подключить"]], rows
    rows = [[b.text for b in r] for r in kbc.client_main(has_devices=True, can_add=False).inline_keyboard]
    assert rows == [["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["📱 Устройства"],
                    ["💳 Подписка", "❓ Как подключить"]], "лимит исчерпан — без «➕ Устройство»"
    callbacks = [b.callback_data for r in kbc.client_main(has_devices=True, routing_visible=True,
                                                          client_id=7).inline_keyboard for b in r]
    assert RoutingCB(action="panel", ref=7).pack() in callbacks
    assert DeviceCB(action="add").pack() in callbacks


def test_guest_main_rows():
    rows = [[b.text for b in r] for r in kbc.guest_main(routing_visible=True, client_id=1).inline_keyboard]
    assert rows == [["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["📱 Устройства", "🇷🇺 РФ-доступ"], ["❓ Как подключить"]]
    rows = [[b.text for b in r] for r in kbc.guest_main(has_devices=False).inline_keyboard]
    assert rows == [["❓ Как подключить"]], "без устройств — только помощь"


def test_card_rows_follow_the_device_kind():
    """Карточки: своё — ряд выдачи, имя/лимит, передать/заблокировать,
    удалить, назад (выход — отдельным последним рядом); переданное —
    имя/лимит, удалить, назад; от друга — выдача, заблокировать/удалить,
    назад; добавленное не ботом — без ряда выдачи и без «Передать другу»."""
    def rows(m):
        return [[b.text for b in r] for r in m.inline_keyboard]
    assert rows(kbc.device_actions(DEVS[0], is_admin=False, back_target="m:devices")) == [
        ["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["✏️ Имя", "✏️ Лимит трафика"],
        ["👤 Передать другу", "🔒 Заблокировать"], ["🗑 Удалить"], ["⬅️ Назад"]]
    assert rows(kbc.device_actions(PENDING, is_admin=False, back_target="x"))[2] == ["🔁 Приглашение", "🔒 Заблокировать"]
    assert rows(kbc.device_actions(BLOCKED, is_admin=False, back_target="x"))[2] == ["👤 Передать другу", "🔓 Разблокировать"]
    assert rows(kbc.device_actions(UNMANAGED, is_admin=False, back_target="x")) == [
        ["✏️ Имя", "✏️ Лимит трафика"], ["🔒 Заблокировать"], ["🗑 Удалить"], ["⬅️ Назад"]]
    assert rows(kbc.lent_out_device_actions(DEVS[2], "x")) == [
        ["✏️ Имя", "✏️ Лимит трафика"], ["🗑 Удалить"], ["⬅️ Назад"]]
    assert rows(kbc.held_device_actions(HELD[0], "x")) == [
        ["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["🔒 Заблокировать", "🗑 Удалить"], ["⬅️ Назад"]]
    gen = [b.callback_data for b in _buttons(kbc.held_device_actions(HELD[0], "x", cb_cls=FriendCB))][:3]
    assert gen == [FriendCB(action=a, device_id=4).pack() for a in ("gen_link", "gen_qr", "gen_file")]
    deleted = [b.callback_data for b in _buttons(kbc.held_device_actions(HELD[0], "x"))]
    assert DelDeviceCB(device_id=4, stage="ask").pack() in deleted
    assert BlockCB(target="dev", action="menu_block", ref=4).pack() in deleted


# ── главная, карточка профиля и списки администратора ───────────────────────

def _cli(i=1, name="Ксюша", **kw):
    from awgbot.agent.enums import ActivationStatus
    base = dict(id=i, name=name, tg_id=100 + i, block_reason=0,
                activation_status=ActivationStatus.ACTIVE, period_end=None, status="active",
                effective_period_end=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _card(n_devices, **kw):
    from awgbot.agent.blocks import ClientBlock
    from awgbot.agent.enums import ActivationStatus
    extra = {}
    if kw.pop("paused", False):
        extra["block_reason"] = int(ClientBlock.PAUSED)
    if kw.pop("pending", False):
        extra["activation_status"] = ActivationStatus.PENDING
    return kba.admin_client_actions(_cli(**extra), MANY[:n_devices], **kw)


def test_admin_main_is_seven_buttons_with_gateways_always():
    """Главная админа — семь кнопок (перечитать статус — ссылкой в тексте, не
    кнопкой); «🛰 Шлюзы» — всегда: это единственный вход и к развёртыванию
    РФ-доступа, и к его включению — спрячь её, и функцию на новом сервере не
    найти."""
    full = [["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["📱 Мои устройства", "🇷🇺 Мой РФ-доступ"], ["👥 Профили", "➕ Профиль"],
            ["📢 Объявление", "🛰 Шлюзы"], ["⚙️ Настройки"]]
    rows = [[b.text for b in r] for r in kba.admin_main(routing_visible=True, self_client_id=1).inline_keyboard]
    assert rows == full, rows
    rows = [[b.text for b in r] for r in kba.admin_main().inline_keyboard]
    assert rows == [["🔗 Ссылка", "🔳 QR", "📄 Файл"], ["📱 Мои устройства"], ["👥 Профили", "➕ Профиль"],
                    ["📢 Объявление", "🛰 Шлюзы"], ["⚙️ Настройки"]], rows


@pytest.mark.parametrize("n", [1, 3, 5, 6, 8, 14])
def test_profile_card_fits_ten_rows_with_every_conditional_row(n):
    """Карточка профиля при любом числе устройств — не больше десяти рядов и
    с условными рядами (пауза, приглашение, РФ-доступ) тоже. Устройства
    списком, пока влезают по рядам; не влезли — одной кнопкой «📱 Устройства:
    N». Сворачивать раньше, чем кончились ряды, — лишний экран на пути к
    устройству."""
    for paused in (False, True):
        for pending in (False, True):
            for routing in (False, True):
                m = _card(n, routing_visible=routing, paused=paused, pending=pending)
                rows = [[b.text for b in r] for r in m.inline_keyboard]
                labels = [t for r in rows for t in r]
                assert len(rows) <= kbm.MAX_ROWS, rows
                listed = [l for l in labels if l.startswith("🔴 Устройство")]
                if listed:
                    assert len(listed) == n, rows
                else:
                    assert f"📱 Устройства: {n}" in labels, rows
                    assert len(rows) - 1 + n > kbm.MAX_ROWS, f"свёрнуто, хотя {n} устройств влезали: {rows}"
                assert ("▶️ Снять паузу" in labels) is paused and ("🔁 Новое приглашение" in labels) is pending
                assert rows[-1] == ["➕ Устройство", "⬅️ Назад"], rows


def test_profile_card_rows():
    """[⏱ Продлить] [✏️ Изменить] / [🇷🇺 РФ-доступ] [🔒 Заблокировать] / устройства /
    [➕ Устройство] [⬅️ Назад]; условные ряды — сверху."""
    rows = [[b.text for b in r] for r in _card(1, routing_visible=True).inline_keyboard]
    assert rows == [["⏱ Продлить", "✏️ Изменить"], ["🇷🇺 РФ-доступ", "🔒 Заблокировать"],
                    ["🔴 Устройство 1"], ["➕ Устройство", "⬅️ Назад"]], rows
    rows = [[b.text for b in r] for r in _card(1, paused=True, pending=True).inline_keyboard]
    assert rows[:3] == [["▶️ Снять паузу"], ["🔁 Новое приглашение"], ["⏱ Продлить", "✏️ Изменить"]], rows
    assert rows[3] == ["🔒 Заблокировать"], "без РФ-доступа «Заблокировать» один в ряду"
    # счёт по рядам: пять устройств при всех условных рядах — ровно десять рядов
    rows = [[b.text for b in r] for r in _card(5, routing_visible=True, paused=True, pending=True).inline_keyboard]
    assert len(rows) == 10 and ["📱 Устройства: 5"] not in rows, rows
    # шестое уже не влезает — сворачиваются все
    rows = [[b.text for b in r] for r in _card(6, routing_visible=True, paused=True, pending=True).inline_keyboard]
    assert ["📱 Устройства: 6"] in rows and not any(r[0].startswith("🔴 Устройство") for r in rows), rows


@pytest.mark.parametrize("n, shown", [(0, 0), (1, 1), (15, 15), (16, 16), (17, 16), (40, 16)])
def test_expiring_list_takes_up_to_eight_rows_of_two_plus_paging(n, shown):
    """«Истекают»: по два профиля в ряд, ряд листания и «В меню» — до
    шестнадцати профилей страницы в десяти рядах; кнопки — профили той же
    страницы текста (срез Page), дальше — следующая страница."""
    from awgbot.bot import texts
    from awgbot.util import timeutil
    items = [(_cli(i + 1, f"Профиль {i + 1}", period_end=timeutil.to_iso(timeutil.now())), 3600) for i in range(n)]
    pg = texts.expiring_page(items)
    rows = kba.expiring_kb(items, pg).inline_keyboard
    names = [b.text for r in rows for b in r if b.text.startswith("⏱ ")]
    assert len(names) == shown, (n, len(names))
    assert len(rows) <= kbm.MAX_ROWS, len(rows)
    assert all(len(r) <= 2 for r in rows), [[b.text for b in r] for r in rows]


def test_gateways_with_many_slots_and_a_long_body_stay_within_ten_rows():
    """«🛰 Шлюзы»: слоты режутся на страницы тем же page_slice, что и прочие
    списки кнопок, — при длинном теле (переключение, автопереключение, три
    сопряжения, SMB) и двух рядах хвоста экран не выходит за десять рядов."""
    from awgbot.bot.keyboards import routing as kbr
    states = [{"gateway": SimpleNamespace(id=i, label="", lan_mode=0), "device": SimpleNamespace(name=f"Gw{i}"),
               "active": i == 1, "preferred": False, "unavailable": False} for i in range(1, 31)]
    joins = [{"slot": 40 + k, "name": f"j{k}", "id": f"id{k}"} for k in range(3)]
    for page in (0, 5, 99):
        rows = kbr.gateways_kb(states, smb_on=True, joins=joins, page=page).inline_keyboard
        assert len(rows) <= kbm.MAX_ROWS, (page, [[b.text for b in r] for r in rows])
        labels = [b.text for r in rows for b in r]
        assert kbm.PREV_LABEL in labels or kbm.NEXT_LABEL in labels, labels


def test_gateway_slot_buttons_on_the_pages_forced_by_joins_are_the_buttons_without_paging():
    """Восемь слотов влезают в «🛰 Шлюзы» без листания; два сопряжения в теле
    («⬅️ Не подключать …») отнимают у слотов два ряда — слоты уходят на две
    страницы. Кнопки слотов на страницах подряд — те же кнопки и в том же
    порядке, что без листания (ни один слот не пропал и не повторился, подписи
    не обрезались иначе); сопряжения — на каждой странице, вторая тоже; ряд
    листания — под слотами; не больше десяти рядов."""
    from awgbot.bot.keyboards import routing as kbr
    states = [{"gateway": SimpleNamespace(id=i, label=f"дача {i}", lan_mode=0),
               "device": SimpleNamespace(name=f"Шлюз с длинным именем {i}"),
               "active": i == 1, "preferred": i == 1, "unavailable": False} for i in range(1, 9)]
    joins = [{"slot": 20 + k, "name": f"Новый {k}", "id": f"id{k}"} for k in range(2)]

    def slot_buttons(rows):
        return [(b.text, b.callback_data) for r in rows for b in r if b.callback_data.startswith("gws:card:")]

    plain = kbr.gateways_kb(states, smb_on=True).inline_keyboard
    labels = [b.text for r in plain for b in r]
    assert kbm.PREV_LABEL not in labels and kbm.NEXT_LABEL not in labels, f"восемь слотов без сопряжений листаются: {labels}"
    want = slot_buttons(plain)
    assert len(want) == 8, want
    seen = []
    for page in (0, 1):
        rows = kbr.gateways_kb(states, smb_on=True, joins=joins, page=page).inline_keyboard
        texts = [[b.text for b in r] for r in rows]
        assert len(rows) <= kbm.MAX_ROWS, (page, texts)
        got = slot_buttons(rows)
        seen += got
        nav = len({i for i, r in enumerate(rows) for b in r if b.callback_data.startswith("gws:card:")})
        assert [b.text for b in rows[nav]] == ([kbm.NEXT_LABEL] if page == 0 else [kbm.PREV_LABEL]), \
            f"стр. {page + 1}: ряд листания не сразу под слотами: {texts}"
        cancels = [b.text for r in rows for b in r if b.text.startswith("⬅️ Не подключать")]
        assert cancels == ["⬅️ Не подключать «Новый 0»", "⬅️ Не подключать «Новый 1»"], \
            f"стр. {page + 1}: сопряжений не видно: {texts}"
    assert seen == want, f"кнопки слотов при листании — не те, что без него:\n{seen}\n{want}"


def test_edit_submenu_rows():
    rows = [[b.text for b in r] for r in kba.client_edit_kb(1).inline_keyboard]
    assert rows == [["✏️ Имя", "✏️ Период"], ["✏️ Устройства", "✏️ Трафик"],
                    ["🗑 Удалить профиль"], ["⬅️ Назад"]], rows


# ── ui.rows: правила сборки ──────────────────────────────────────────────────

def test_rows_drops_none_and_empty_rows_and_keeps_order():
    m = ui.rows([("a", "m:a"), None, ("b", "m:b")], None, [None], ("c", "m:c"),
                [("d", "m:d", "danger")], ui.btn("u", url="https://example.com"))
    assert [[b.text for b in r] for r in m.inline_keyboard] == [["a", "b"], ["c"], ["d"], ["u"]]
    assert m.inline_keyboard[2][0].style == "danger" and m.inline_keyboard[0][0].style is None
    assert m.inline_keyboard[3][0].url == "https://example.com"
    assert ui.grid([1, None, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert ui.back("m:x") == ("⬅️ Назад", "m:x") and ui.to_menu("m:main") == ("⬅️ В меню", "m:main")


def test_hour_buttons_carry_no_zone_label(monkeypatch):
    """Кнопки с часом — без метки пояса (её несёт текст раздела): «С 20:00
    (UTC+5:30)» в ряду из двух не влезла бы в 18 знаков."""
    from awgbot.bot import roles
    from awgbot.bot.sections import backup, notify
    assert backup.backup_when_label(1, 12) == "✏️ 1-е, 12:00"
    monkeypatch.setattr(notify, "_bool", lambda key: True)
    monkeypatch.setattr(notify, "_int", lambda key: {"quiet_hours.quiet_hours_start": 20,
                                                     "quiet_hours.quiet_hours_end": 7}.get(key, 80))
    labels = [b.text for row in notify.keyboard(roles.MAIN).inline_keyboard for b in row]
    assert "С 20:00" in labels and "До 07:00" in labels, labels
    assert not [x for x in labels if "UTC" in x]
