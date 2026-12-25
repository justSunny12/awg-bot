"""roster.py — слова списков профилей администратора: отбор «Все · 🟢 · 🟡», строки таблиц «профиль | места | срок
или расход», устройства на связи раскрываемым блоком, пустые списки; значок состояния профиля.

Двери, слова-кнопки и ряды приходят готовыми. Имена экранируются здесь."""
from __future__ import annotations

from collections.abc import Sequence
from typing import AbstractSet, Final

from awgbot.proto.types import Moment
from awgbot.render import links
from awgbot.render.clock import INFINITY, Clock
from awgbot.render.device_label import GATEWAY
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.timeutil import left_brief
from awgbot.render.units import amount, unit_for, volume

EMPTY: Final = "Профилей пока нет"
NOBODY_ONLINE: Final = "Сейчас никто не подключён"
NONE_EXPIRING: Final = "Истекающих подписок нет"
NO_OWNER: Final = "без владельца"
EXPIRED: Final = "истекла"
FOREVER: Final = "бессрочная"
SOON: Final = "🟡"
OPEN_LINES: Final = 24                   # строк экрана с раскрытым блоком: дальше его не охватить взглядом


def filters(everyone: int, online: int, expiring: int) -> tuple[str, str, str]:
    """Подписи отбора: все, на связи, истекают."""
    return f"Все {everyone}", f"🟢 {online}", f"{SOON} {expiring}"


def picked(label: str) -> str:
    """Отбор, который сейчас на экране."""
    return f"• {label}"


def state_icon(*, reasons: AbstractSet[str], expired: bool, pending: bool, online: bool) -> str:
    """Один значок по приоритету: ⛔ закрыт чем-то, кроме паузы → ⏸️ пауза → ⛔ подписка истекла (и когда такт
    сроков ещё не закрыл профиль: доступа нет) → ⏳ приглашение не принято → 🟢 на связи → 🔴 не на связи."""
    if set(reasons) - {"paused"}:
        return "⛔"
    if "paused" in reasons:
        return "⏸️"
    if expired:
        return "⛔"
    if pending:
        return "⏳"
    return "🟢" if online else "🔴"


def entry(icon: str, name: str) -> str:
    """Подпись двери профиля в списке."""
    return f"{icon} {name}"


def seats(used: int, limit: int) -> str:
    """«📱 2 из 3»; без предела — «📱 2 из ∞»."""
    return f"📱 {used} из {limit or INFINITY}"


def term(*, expired: bool, forever: bool, left_s: int, soon: bool) -> str:
    """Срок подписки: сколько осталось (🟡 — истекает), «истекла» или «бессрочная»."""
    if expired:
        return EXPIRED
    if forever:
        return FOREVER
    return (f"{SOON} " if soon else "") + left_brief(left_s)


def spent(used: int, limit: int, bonus: int = 0) -> str:
    """Расход за месяц: «8,99 из 50 ГБ», с добавкой этого месяца — «8,99 из 50(+5) ГБ», единица — одна на все числа; без
    предела — «8,99 ГБ из ∞»."""
    if not limit:
        return f"{volume(used)} из {INFINITY}"
    unit, size = unit_for(used, limit)
    extra = f"(+{amount(bonus, size)})" if bonus else ""
    return f"{amount(used, size)} из {amount(limit, size)}{extra} {unit}"


def ending(left_s: int, extend: str) -> str:
    """«2 дн. · продлить»; что истекает — сказал отбор."""
    return f"{left_brief(left_s)} · {extend}"


def device(n: int, name: str, owner: str | None, address: str) -> tuple[str, str]:
    """Устройство на связи: дверь в карточку, чьё оно (`None` — без владельца) и адрес."""
    return (rich.go(links.param(links.DEV, n), name),
            f"{NO_OWNER if owner is None else _e(owner)} · <code>{_e(address)}</code>")


def gateway(slot: int, name: str, address: str) -> tuple[str, str]:
    """Шлюз на связи: дверь в карточку слота и адрес."""
    return (f"{GATEWAY} {rich.go(links.param(links.GW, slot), name or f'шлюз {slot}')}",
            f"шлюз · <code>{_e(address)}</code>")


def devices_fold(devices: Sequence[tuple[str, str]], gateways: Sequence[tuple[str, str]], *, above: int) -> str:
    """Устройства на связи, под ними — шлюзы (в счёт устройств не входят). `above` — строк экрана вне блока: что не
    встаёт до `OPEN_LINES`, — «ещё N»."""
    room = max(OPEN_LINES - above - len(gateways), 2)
    shown = devices if len(devices) <= room else devices[:room - 1]
    left = len(devices) - len(shown)
    return rich.fold(f"📱 Устройства на связи · {len(devices)}",
                     rich.facts([*shown, *([(f"ещё {left}", "")] if left else []), *gateways]))


def refreshed(clock: Clock, at: Moment | None) -> str:
    """«обновлено 2 минуты назад 🔄» — 🔄 открывает этот же список заново; замера нет — «сейчас»."""
    return rich.foot(f"обновлено {clock.tg_r(clock.after(0) if at is None else at)} {rich.go(links.ONLINE, '🔄')}")


__all__ = ["EMPTY", "EXPIRED", "FOREVER", "NOBODY_ONLINE", "NONE_EXPIRING", "NO_OWNER", "OPEN_LINES", "device",
           "devices_fold", "ending", "entry", "filters", "gateway", "picked", "refreshed", "seats", "spent", "state_icon",
           "term"]
