"""send.py — слова рассылки: ход, отказы кнопки «📢 Отправить», отчёт о доставке и строки его снимков."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Sequence

from awgbot.render.broadcast.announcement import NAMES_SHOWN, Row, link, people
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import profile_link
from awgbot.render.words import days as days_word

SENDING: Final = "📢 Рассылаю объявление…"
CHANGED: Final = "Черновик изменился — проверь его ещё раз"
# начислены ли дни, неизвестно; рассылки не было наверняка
UNSURE: Final = "Объявление не отправлено: ответа нет в срок. Начислены ли дни, неизвестно — проверь сроки в карточках"
SENDING_TOAST: Final = "Рассылаю…"
NOTHING: Final = "Нечего отправлять"
COOLDOWN: Final = "Только что уже отправляли — подожди немного"
AUDIENCE_TITLE: Final = "📢 Адресаты рассылки"
UNDELIVERED_TITLE: Final = "⚠️ Не доставлено"      # заблокировали бота или удалили аккаунт
LOST_TITLE: Final = "⚠️ Не дошло"                  # связи не было или адрес неизвестен
UNDELIVERED_SHOWN: Final = 3               # недоставленных поимённо; дальше — «и ещё N»


def sending(days: int | None, trace: str) -> str:
    """Ход рассылки; с продлением — и то, что дни уже начислены. `trace` — объявление (`kept`)."""
    said = "" if days is None else rich.para(f"Подписка уже продлена на {days_word(days)}")
    return rich.para(SENDING) + said + trace


def kept(shown: str) -> str:
    """След объявления в сообщении рассылки."""
    return rich.letter_quote(shown)


def _names(rows: Sequence[Row], more: str = "") -> str:
    """Имена дверями, не больше `NAMES_SHOWN`; дальше — `more` или счёт остальных."""
    rest = len(rows) - NAMES_SHOWN
    return ", ".join(map(link, rows[:NAMES_SHOWN])) + ((more or f" и ещё {rest}") if rest > 0 else "")


def _audience(rows: Sequence[Row], friends: bool, more: str) -> str:
    """«владельцам профилей: Ксюша, Петя и тем, с кем они делятся устройствами»; про тех, с кем делятся, — только когда
    они есть среди адресатов."""
    one = len(rows) == 1
    tail = " и тому, с кем он делится устройствами" if one else " и тем, с кем они делятся устройствами"
    return f"{'владельцу профиля' if one else 'владельцам профилей'}: {_names(rows, more)}{tail if friends else ''}"


@dataclass(frozen=True)
class Missed:
    """Кому не доставлено по одной причине: профили поимённо и число адресатов без профиля; `more` — хвост ссылкой."""
    named: Sequence[Row] = ()
    guests: int = 0
    more: str = ""

    def rest(self) -> int:
        """Сколько уходит в хвост «и ещё N»; 0 — хвоста нет: все названы или никто не назван поимённо (одни адресаты
        без профиля — в отчёте только число)."""
        return len(self.named) + self.guests - min(len(self.named), UNDELIVERED_SHOWN) if self.named else 0

    def who(self) -> str:
        if not self.named:
            return str(self.guests) if self.guests else ""
        left = self.rest()
        return (", ".join(link(r) for r in self.named[:UNDELIVERED_SHOWN])
                + ((self.more or f" и ещё {left}") if left > 0 else ""))


def report(owners: Sequence[Row], friends: bool, delivered: int, dead: Missed, lost: Missed, trace: str = "", *,
           days: int | None = None, unlimited: Sequence[Row] = (), owners_more: str = "") -> str:
    """Отчёт — факт доставки и след объявления (`trace`; с картинками след — альбом выше). Молчать о недоставленных
    нельзя — «доставлено» стало бы неправдой. Причин две, и строки две: `dead` повторять бесполезно, `lost` — можно; с
    продлением повтор начислил бы дни ещё раз — сказано повторять без него."""
    verb = "✅ Отправлено" if len(owners) == 1 else "✅ Разослано"
    line = f"{verb} {_audience(owners, friends, owners_more)} — доставлено: {people(delivered)}"
    if days is not None:
        line += f" · продлено на {days_word(days)}"
        if unlimited:
            line += f" ({_names(unlimited)} — без продления)"
    out = [rich.para(line)]
    if who := dead.who():
        out.append(rich.para(f"{UNDELIVERED_TITLE}: {who} — бот заблокирован или аккаунт удалён"
                             + ("; подписка всё равно продлена" if days is not None else "")))
    if who := lost.who():
        out.append(rich.para(f"{LOST_TITLE}: {who} — нет связи или адрес неизвестен"
                             + ("; подписка всё равно продлена, повторить можно без продления" if days is not None
                                else ", можно повторить")))
    return "".join(out) + trace


def owner_rows(rows: Sequence[Row], bot: str) -> list[str]:
    """Строки снимка «📢 Адресаты рассылки»."""
    return [f"профиль {profile_link(name, n, bot, admin=False)}" for n, name in rows]


def missed_rows(missed: Missed, bot: str) -> list[str]:
    """Строки снимка недоставленных: профили и последней строкой — адресаты без профиля."""
    out = owner_rows(missed.named, bot)
    if missed.guests:
        out.append(f"{people(missed.guests)} без профиля — те, с кем делятся устройствами")
    return out


def tail(n: int, param: str) -> str:
    """« и ещё N» дверью в снимок; снимка нет — пусто (хвост останется текстом)."""
    return f" {rich.go(param, f'и ещё {n}')}" if param else ""


__all__ = ["AUDIENCE_TITLE", "CHANGED", "COOLDOWN", "LOST_TITLE", "Missed", "NOTHING", "SENDING", "SENDING_TOAST",
           "UNDELIVERED_SHOWN", "UNDELIVERED_TITLE", "UNSURE", "kept", "missed_rows", "owner_rows", "report", "sending", "tail"]
