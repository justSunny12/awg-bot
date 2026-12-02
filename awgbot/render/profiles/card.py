"""card.py — слова карточки профиля у администратора и подписи её кнопок.

Строки собираются из простых значений, которые обработчик берёт из ответов агента: шапка (имя ссылкой на учётку
Telegram и «онлайн / офлайн / ждёт активации»), ручная блокировка, строка состояния доступа, подписка, счёт
приостановки, места и доступ через шлюзы, трафик месяца, трафик через шлюзы и ход переезда — последним, отдельным
абзацем: это временное.

Строка состояния доступа есть, только когда доступа нет, и говорит почему: исчерпан предел трафика, приостановка,
подписка истекла (причина, которую поставил такт сроков; конец, прошедший до такта, говорит строка подписки).
Ручная блокировка — не здесь, своей строкой «⛔ Заблокирован …». Приостановка на время блокировки — часть
блокировки: о ней говорит строка подписки, третья строка про тот же факт лишняя.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import AbstractSet, Final

from awgbot.render.blocks import profile_reasons
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.panel.client import EXPIRED, PAUSED, RF_NAME, TRAFFIC_EXHAUSTED
from awgbot.render.textfmt.base import gb, rf_value, sub_line, updown_brief
from awgbot.render.timeutil import ceil_days
from awgbot.render.units import volume

MANUAL: Final = frozenset({"admin_silent", "admin_notified"})
_KIND_SHORT: Final = {"day": "день", "week": "неделя", "month": "месяц", "year": "год"}
_KIND_OF_CAP: Final = {"year": "годовой", "month": "месячной"}

RESUME: Final = "▶️ Снять паузу"
REINVITE: Final = "🔁 Новое приглашение"
EXTEND: Final = "⏱ Продлить"
EDIT: Final = "✏️ Изменить"
RF: Final = f"🇷🇺 {RF_NAME}"
ADD_DEVICE: Final = "➕ Устройство"


def devices_button(n: int) -> str:
    """«📱 Устройства: 9» — когда устройства в карточку не влезли."""
    return f"📱 Устройства: {n}"


@dataclass(frozen=True)
class SubFacts:
    """Подписка профиля для строки «💳»: поля `Sub` и вид идущей приостановки."""
    kind: str | None
    start: Moment | None
    end: Moment | None                 # как записан: `None` — без срока либо открытая приостановка
    end_shown: Moment | None
    expired: bool
    left_s: int
    warned: bool
    pause_mode: str | None             # `None` — приостановки нет
    pause_until: Moment | None


def left_brief(seconds: int) -> str:
    """Остаток коротко по секундам агента (`Sub.left_s`): «18 дн.» (дни — вверх), меньше суток — «11 ч», меньше
    часа — «40 мин»."""
    if seconds >= 86400:
        return f"{ceil_days(seconds)} дн."
    if seconds >= 3600:
        return f"{seconds // 3600} ч"
    return f"{max(1, seconds // 60)} мин"


def head_line(name_html: str, *, pending: bool, online: bool) -> str:
    """«👤 Имя 🟢 онлайн»; ни разу не входил — «ждёт активации»: «офлайн» вводил бы в заблуждение."""
    state = "⏳ ждёт активации" if pending else "🟢 онлайн" if online else "🔴 офлайн"
    return f"👤 {name_html} {state}"


def manual_line(reasons: AbstractSet[str]) -> str:
    """«⛔ Заблокирован администратором · без уведомления»; ручных причин нет — пусто."""
    words = profile_reasons(reasons & MANUAL, for_admin=True)
    return "⛔ Заблокирован " + ", ".join(words) if words else ""


def access_line(reasons: AbstractSet[str]) -> str:
    """Почему доступа нет — по причинам на профиле; доступ есть — пусто."""
    if "traffic_profile" in reasons:
        return TRAFFIC_EXHAUSTED
    if "paused" in reasons:
        return PAUSED
    if "expiry" in reasons:
        return EXPIRED
    return ""


def sub_text(clock: Clock, s: SubFacts) -> str:
    """«💳 🟢 до 12.10 18:00 (UTC+5) · 18 дн. · месяц, с 12.09» и варианты: бессрочная, истекла, истекает, своя
    приостановка, приостановка на время блокировки."""
    if s.pause_mode == "user":
        return "💳 ⏸️ на паузе" + (f" до {clock.date(s.pause_until)}" if s.pause_until else "")
    if s.pause_mode is not None:
        return "💳 ⏸️ на паузе на время блокировки"
    if s.end_shown is None:
        return "💳 🟢 бессрочная"
    kind = _KIND_SHORT.get(s.kind or "", "")
    since = f", с {clock.date(s.start)}" if s.start else ""
    tail = f" · {kind}{since}" if kind else (f" · {since[2:]}" if since else "")
    if s.expired:
        return f"💳 🔴 истекла {clock.date(s.end_shown)}{tail}"
    dot = "🟡 истекает" if s.warned else "🟢 до"
    return f"💳 {dot} {clock.end(s.end_shown)} · {left_brief(s.left_s)}{tail}"


def pause_line(balance: int, cap: int, kind: str | None) -> str:
    """«⏸️ Дней паузы: 4 из 24»; счёт, доставшийся от прежнего вида подписки, больше потолка — «(максимум …)».
    Счёт паузы бывает только у годовой и месячной подписки — у прочих видов строки нет; у них же потолок может
    быть выключен настройкой, и тогда пустой счёт не выводится (нули не выводим), а оставшийся — с «(максимум …)»."""
    if kind not in _KIND_OF_CAP or (not cap and not balance):
        return ""
    if balance > cap:
        return f"⏸️ Дней паузы: {balance} (максимум {_KIND_OF_CAP.get(kind or '', '')} подписки — {cap})"
    return f"⏸️ Дней паузы: {balance} из {cap}"


def seats_line(n: int, limit: int, rf: tuple[int, int] | None) -> str:
    """«📱 2 из 3 · 🇷🇺 вкл на всех»; `rf` — (включено, всего) у видимого доступа через шлюзы, иначе `None`."""
    line = f"📱 {n}" + (f" из {limit}" if limit else "")
    if rf is None:
        return line
    on, total = rf
    if not total or not on:
        return line + " · 🇷🇺 выкл"
    return line + (" · 🇷🇺 вкл на всех" if on >= total else f" · 🇷🇺 вкл на {on} из {total}")


def traffic_line(rx: int, tx: int, limit: int, bonus: int) -> str:
    """«📊 4,2 из 100(+5) ГБ (↑3,5 ↓0,7)»; без предела — объём, без трафика — «0 ГБ (безлимит)»."""
    arrows = f" {updown_brief(rx, tx)}" if rx + tx else ""
    if limit:
        extra = f"(+{gb(bonus)})" if bonus else ""
        return f"📊 {gb(rx + tx)} из {gb(limit)}{extra} ГБ{arrows}"
    if rx + tx:
        return f"📊 {volume(rx + tx)}{arrows}"
    return "📊 0 ГБ (безлимит)"


def rf_line(rx: int, tx: int) -> str:
    """«└ 🇷🇺 РФ-доступ: 0,6 ГБ» — ноль при включённом доступе тоже: видно, что учёт не идёт."""
    return sub_line(f"🇷🇺 {RF_NAME}: {rf_value(rx, tx, arrows=False)}")


def migration_line(moved: int, live: int) -> str:
    return f"🚚 Переезд: {moved} из {live} недавно активных устройств"


def card(*, head: str, reasons: AbstractSet[str], admin_pause: bool, sub: str, pause: str, seats: str,
         traffic: str, rf: str, migration: str) -> str:
    """Карточка целиком: пустые строки частей пропускаются, переезд — отдельным абзацем."""
    manual = manual_line(reasons)
    lines = [head, ""] + ([manual] if manual else [])
    access = access_line(reasons)
    if access and not (manual and admin_pause and "paused" in reasons and "traffic_profile" not in reasons):
        lines.append(access)
    lines += [sub] + ([pause] if pause else []) + [seats, traffic] + ([rf] if rf else [])
    if migration:
        lines += ["", migration]
    return "\n".join(lines)


__all__ = ["ADD_DEVICE", "EDIT", "EXTEND", "MANUAL", "REINVITE", "RESUME", "RF", "SubFacts", "access_line", "card",
           "devices_button", "head_line", "left_brief", "manual_line", "migration_line", "pause_line", "rf_line", "seats_line",
           "sub_text", "traffic_line"]
