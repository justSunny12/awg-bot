"""actions.py — кнопки уведомления по действиям строки очереди.

Действие (`actions` каталога: `open:<что>` / `do:<что>`) — смысл кнопки; раскладка и данные кнопок — те же,
что у уведомлений выпущенного бота: кнопки под сообщениями прежней сборки разбираются теми же классами
(`bot/callbacks.py`). Номер профиля, устройства, слота, отпечаток копии — из полей строки; строк для
человека в данные не кладём (предел — 64 байта).

Кнопки действия идут над «Скрыть»; «Скрыть» — последней строкой всегда, кроме итога с «⬅️ В меню»: нажатая
раньше меню, она оставила бы администратора без меню. Пары действий одного решения («Обновить» и «Не
уведомлять», «Повторить» и «В меню», «Отмена» и «Восстановить») стоят одним рядом. Уместна ли кнопка — решает
агент при нажатии; таблица кнопку не прячет. Действия вне таблицы — строка журнала, кнопки нет (сторож
полноты держит таблицу закрытой в обе стороны).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Final, Mapping, Sequence

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import ui
from awgbot.bot.callbacks import DeviceCB, GraceCB, GwCB, HelpCB, HideCB, ListCB, NoteCB, SetCB, UpdateCB
from awgbot.render import chat, notice
from awgbot.render import links as grammar
from awgbot.render.panel import client as panel

log = logging.getLogger("awgbot.bot.events")

Row = list[ui.Button]
MENU: Final = "open:menu"
SNAP_KIND: Final = "snap"


def ident(fields: Mapping[str, Any], name: str) -> int:
    """Номер из поля-ссылки (`{id, name}`) или числа; нет — 0."""
    value = fields.get(name)
    if isinstance(value, dict):
        value = value.get("id")
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _device(f: Mapping[str, Any], _snap: str) -> list[Row]:
    dev = ident(f, "device")
    return [[(panel.ISSUE_LINK, DeviceCB(action="gen_link", device_id=dev)),
             (panel.ISSUE_QR, DeviceCB(action="gen_qr", device_id=dev)),
             (panel.ISSUE_FILE, DeviceCB(action="gen_file", device_id=dev))],
            [(panel.HELP, HelpCB(platform="root"))]]


def _private_dns(_f: Mapping[str, Any], _snap: str) -> list[Row]:
    return [[(notice.DNS_NOW, SetCB(sec="dns", act="do", key="now"))],
            [(notice.DNS_LATER, SetCB(sec="dns", act="do", key="later")),
             (notice.DNS_NEVER, SetCB(sec="dns", act="do", key="never"))]]


def _grace(f: Mapping[str, Any], _snap: str) -> list[Row]:
    return [[(notice.grace(ident(f, "grace_days")), GraceCB(action="take", ref=ident(f, "profile")))]]


def _lost_rows(_f: Mapping[str, Any], snap: str) -> list[Row]:
    found = grammar.parse(snap) if snap else None
    if found is None or found.kind != SNAP_KIND or not found.key:
        return []                                         # все устройства в тексте — снимок не нужен
    return [[(notice.LOST_ROWS, ListCB(kind=SNAP_KIND, key=found.key, new=1))]]


def _one(label: str, cb: Callable[[Mapping[str, Any]], ui.Cb]) -> Callable[[Mapping[str, Any], str], list[Row]]:
    return lambda f, _snap: [[(label, cb(f))]]


def _restore(f: Mapping[str, Any], _snap: str) -> list[Row]:
    return [[(notice.RESTORE, SetCB(sec="backup", act="do", key="restore!", val=str(f.get("fp") or "")), "danger")]]


# действие → ряды кнопок (поля строки, параметр снимка)
TABLE: Final[Mapping[str, Callable[[Mapping[str, Any], str], list[Row]]]] = {
    "open:subscription": _one(notice.SUBSCRIPTION, lambda f: NoteCB(kind="sub", ref=0)),
    "do:extend": _one(notice.EXTEND, lambda f: NoteCB(kind="extend", ref=ident(f, "profile"))),
    "do:grace": _grace,
    "open:device": _device,
    "open:unassigned": _one(notice.UNASSIGNED, lambda f: NoteCB(kind="unassigned", ref=0)),
    "do:gateway_retry": _one(notice.RETRY, lambda f: NoteCB(kind="gw_retry", ref=ident(f, "slot"))),
    "do:answer": _one(notice.ANSWER, lambda f: GwCB(action="cfg_ask")),
    "do:private_dns": _private_dns,
    "do:update": _one(notice.UPDATE, lambda f: UpdateCB(action="install", tag=str(f.get("version") or ""))),
    "do:update_mute": _one(notice.MUTE, lambda f: UpdateCB(action="mute")),
    "do:fleet_retry": _one(notice.RETRY, lambda f: UpdateCB(action="retry")),
    MENU: _one(chat.TO_MENU, lambda f: UpdateCB(action="menu")),
    "do:restore_drop": _one(chat.CONFIRM_CANCEL, lambda f: SetCB(sec="backup", act="do", key="restore_drop",
                                                                 val=str(f.get("fp") or ""))),
    "do:restore": _restore,
    "do:migration_prepare": _one(notice.MIGRATION_PREPARE, lambda f: SetCB(sec="mig_prep", act="do", key="go")),
    "do:migration_start": _one(notice.MIGRATION_START, lambda f: SetCB(sec="mig", act="do", key="start")),
    "open:lost_rows": _lost_rows,
}

# пары одного решения — одним рядом, в этом порядке, когда у строки есть обе
PAIRS: Final[tuple[tuple[str, str], ...]] = (("do:update", "do:update_mute"), ("do:fleet_retry", MENU),
                                             ("do:restore_drop", "do:restore"))


def rows(actions: Sequence[str], fields: Mapping[str, Any], snap: str = "") -> list[Row]:
    """Ряды кнопок действий в порядке действий строки (без «Скрыть»)."""
    present = set(actions)
    partner = {a: b for a, b in PAIRS} | {b: a for a, b in PAIRS}
    out: list[Row] = []
    done: set[str] = set()
    for action in actions:
        if action in done:
            continue
        build = TABLE.get(action)
        if build is None:
            log.warning("events: действия %s нет в таблице кнопок — кнопки нет", action)
            continue
        mate = partner.get(action)
        if mate is not None and mate in present and mate in TABLE:
            first, second = next(p for p in PAIRS if action in p)
            out.append([b for a in (first, second) for row in TABLE[a](fields, snap) for b in row])
            done |= {first, second}
            continue
        out += build(fields, snap)
        done.add(action)
    return out


def markup(actions: Sequence[str], fields: Mapping[str, Any], snap: str = "") -> InlineKeyboardMarkup:
    """Клавиатура уведомления: кнопки действий, «Скрыть» последней (у итога с «⬅️ В меню» — без неё)."""
    out: list[ui.Row] = list(rows(actions, fields, snap))
    if MENU not in actions:
        out.append((chat.HIDE, HideCB()))
    return ui.rows(*out)


def hide_only() -> InlineKeyboardMarkup:
    """Одна «Скрыть» — сводка и уведомление без действий."""
    return ui.rows((chat.HIDE, HideCB()))


__all__ = ["MENU", "PAIRS", "TABLE", "hide_only", "ident", "markup", "rows"]
