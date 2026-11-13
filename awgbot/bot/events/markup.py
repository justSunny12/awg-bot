"""markup.py — кнопки под событием: смысловые действия каталога → клавиатура Telegram.

Событие называет действия словами каталога (`open:subscription`, `do:extend`);
какой кнопкой и с какой подписью это показать — знает интерфейс. Действие с
номером сущности берёт его из поля события, названного в таблице. Незнакомое
действие кнопки не даёт: под событием остаётся «Скрыть».
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.bot import keyboards as kb
from awgbot.bot import notifier

# действие каталога → (вид кнопки действия уведомления, поле события с номером сущности или пусто)
NOTE_ACTIONS: Final[Mapping[str, tuple[str, str]]] = {
    "do:extend": ("extend", "profile"),
    "open:subscription": ("sub", ""),
    "open:unassigned": ("unassigned", ""),
    "do:record_back": ("rsv_record_back", ""),
    "do:gateway_retry": ("gw_retry", "slot"),
}
# действие каталога → готовая клавиатура уведомителя по имени; берётся первая знакомая из действий события,
# поэтому порядок действий в месте выпуска значим (`do:move` раньше `open:reserve` — клавиатура лидера)
KEYBOARD_ACTIONS: Final[Mapping[str, str]] = {
    "do:enter_code": "peer_code",
    "open:menu": "update_done",
    "do:move": "quorum_tie",
    "open:reserve": "quorum_tie_cand",
}
# готовая клавиатура с довеском: действие каталога → поле события, чьё имя идёт в подпись кнопки
KEYBOARD_ARGS: Final[Mapping[str, str]] = {
    "do:move": "peer",
}


def _ref(fields: Mapping[str, object], name: str) -> int:
    value = fields.get(name) if name else None
    if isinstance(value, Mapping):
        value = value.get("id")
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _grace(fields: Mapping[str, object]):
    """«Взять отсрочку»: кнопка с номером профиля и числом дней отсрочки из события, под
    ней — «💳 Подписка» (отсрочка не отменяет входа в подписку), «Скрыть» — последней."""
    days = fields.get("grace_days")
    offer = kb.grace_offer(_ref(fields, "profile"), int(days) if isinstance(days, int) and not isinstance(days, bool) else 0)
    return notifier.action_markup(("sub", 0), offer)


def _update(fields: Mapping[str, object]):
    """«⬆️ Обновить» объявленной версии и «🔕 Не уведомлять»: кнопка несёт тег выпуска («v» + версия поля)."""
    version = fields.get("version")
    return kb.update_notify("v" + version if isinstance(version, str) and version else "")


def _device(fields: Mapping[str, object]):
    """Новое устройство: ряд выдачи («🔗 Ссылка», «🔳 QR», «📄 Файл») с номером устройства из события,
    «❓ Как подключить», «Скрыть»."""
    return kb.added_by_admin(_ref(fields, "device"))


# действие каталога → своя клавиатура, собранная из полей события (вместо «Скрыть» и кнопки действия)
BUILT_ACTIONS: Final[Mapping[str, object]] = {
    "do:grace": _grace,
    "do:update": _update,
    "open:device": _device,
}


def _name(fields: Mapping[str, object], name: str) -> str:
    """Имя для подписи кнопки из поля события: строка или имя поля-ссылки; поля нет — пусто."""
    value = fields.get(name) if name else None
    if isinstance(value, Mapping):
        value = value.get("name")
    return str(value) if isinstance(value, str) else ""


def of(actions: tuple[str, ...], fields: Mapping[str, object]):
    """Клавиатура события: своя из полей события, готовая по имени или кнопка действия над
    «Скрыть»; нет знакомых действий — одна «Скрыть»."""
    for action in actions:
        build = BUILT_ACTIONS.get(action)
        if build is not None:
            return build(fields)                       # type: ignore[operator]
    base = None
    for action in actions:
        name = KEYBOARD_ACTIONS.get(action)
        build = notifier.KEYBOARDS.get(name or "")
        if build is not None:
            arg = _name(fields, KEYBOARD_ARGS.get(action, ""))
            base = build(arg) if arg else build()
            break
    for action in actions:
        if action in NOTE_ACTIONS:
            kind, field = NOTE_ACTIONS[action]
            return notifier.action_markup((kind, _ref(fields, field)), base)
    return base or kb.hide_only()
