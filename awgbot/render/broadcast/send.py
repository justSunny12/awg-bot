"""send.py — слова рассылки: ход, отказы кнопки «📢 Отправить», отчёт о доставке и строки его снимков."""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.render.broadcast.announcement import Row, audience, link, names
from awgbot.render.textfmt.tail import more_link
from awgbot.render.units import plural_ru
from awgbot.render.words import days as days_word

SENDING: Final = "📢 Рассылаю объявление…"
CHANGED: Final = "Черновик изменился — дождись нового превью"
# начислены ли дни, неизвестно; рассылки не было наверняка
UNSURE: Final = "⚠️ Объявление не отправлено: ответа нет в срок. Начислены ли дни, неизвестно — проверь сроки в карточках"
SENDING_TOAST: Final = "Рассылаю…"
NOTHING: Final = "Нечего отправлять."
COOLDOWN: Final = "Только что уже отправляли — подожди немного."
AUDIENCE_TITLE: Final = "📢 Адресаты рассылки"
UNDELIVERED_TITLE: Final = "⚠️ Не доставлено"
UNDELIVERED_SHOWN: Final = 3               # недоставленных поимённо; дальше — «и ещё N»


def sending(days: int | None) -> str:
    """Ход рассылки; с продлением — и то, что дни уже начислены."""
    return SENDING if days is None else f"{SENDING}\nПодписка уже продлена на {days_word(days)}"


def too_long(actual: int, limit: int) -> str:
    """Кнопка пережила превью, а черновик с тех пор вырос: уйди он в Telegram — каждый адресат вернул бы отказ, и
    отчёт записал бы их в «заблокировали бота»."""
    return (f"Не отправлено: {actual} символов при лимите {limit} (с картинками текст едет подписью). Сократи и "
            "пришли заново.")


def _who(n: int) -> str:
    return f"{n} {plural_ru(n, 'адресат', 'адресата', 'адресатов')}"


def rest(named: Sequence[Row], guests: int) -> int:
    """Сколько недоставленных уходит в хвост «и ещё N»; 0 — хвоста нет: все названы или никто не назван поимённо
    (одни адресаты без профиля — в отчёте только число)."""
    return len(named) + guests - min(len(named), UNDELIVERED_SHOWN) if named else 0


def report(owners: Sequence[Row], friends: bool, delivered: int, named: Sequence[Row], guests: int, bot: str, *,
           days: int | None = None, unlimited: Sequence[Row] = (), owners_more: str = "",
           failed_more: str = "") -> str:
    """Отчёт — только факт доставки: само объявление стоит в чате выше. Молчать о недоставленных нельзя —
    «доставлено» стало бы неправдой."""
    verb = "✅ Отправлено" if len(owners) == 1 else "✅ Разослано"
    line = f"{verb} {audience(owners, friends, bot, owners_more, dat=True)} — доставлено: {_who(delivered)}"
    if days is not None:
        line += f" · продлено на {days_word(days)}"
        if unlimited:
            line += f" ({names(unlimited, bot)} — без продления)"
    if named or guests:
        if named:
            who = ", ".join(link(r, bot) for r in named[:UNDELIVERED_SHOWN])
            left = rest(named, guests)
            if left > 0:
                who += failed_more or f" и ещё {left}"
        else:
            who = str(guests)
        line += (f"\n⚠️ Не доставлено: {who} — бот заблокирован или аккаунт удалён"
                 + ("; подписка всё равно продлена" if days is not None else ""))
    return line


def owner_rows(rows: Sequence[Row], bot: str) -> list[str]:
    """Строки снимка «📢 Адресаты рассылки»."""
    return [f"профиль {link(r, bot)}" for r in rows]


def failed_rows(named: Sequence[Row], guests: int, bot: str) -> list[str]:
    """Строки снимка «⚠️ Не доставлено»: профили и последней строкой — адресаты без профиля."""
    out = owner_rows(named, bot)
    if guests:
        out.append(f"{_who(guests)} без профиля — те, с кем делятся устройствами")
    return out


def tail(n: int, bot: str, param: str) -> str:
    """« и ещё N» ссылкой на снимок; снимка нет — пусто (хвост останется текстом)."""
    return more_link(n, bot, param) if param else ""


__all__ = ["AUDIENCE_TITLE", "CHANGED", "COOLDOWN", "NOTHING", "SENDING", "SENDING_TOAST", "UNDELIVERED_SHOWN",
           "UNDELIVERED_TITLE", "UNSURE", "failed_rows", "owner_rows", "report", "rest", "sending", "tail", "too_long"]
