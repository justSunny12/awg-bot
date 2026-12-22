"""Сроки снимков и кнопки «Скрыть»; моменты хранения.

Срок снимка — полночь в поясе показа после 30 дней: `exp` = 00:00 даты `at` (в поясе показа) + 31 день;
снимок живёт от 30 до 31 дня, и надпись «списки событий бот хранит 30 дней» остаётся правдой. Срок пишется
при записи моментом со смещением: смена пояса показа после создания срок не двигает.

«Скрыть» выходит тактом после полуночи у сообщений не моложе `HIDE_KEEP_S` (сутки минус полчаса — запас к окну
сдвига такта): у администратора снимается кнопка, у остальных удаляется сообщение (`lists/msgs/heal`). Кнопка
живёт около суток и до почти двух и всегда моложе предела удаления Telegram (48 часов) — в том числе через сутки
с переходом времени (проверка «к следующему такту»). Кнопка, которую ставят правкой на старое сообщение (след
погашенного меню, «⬅️ В меню» на итоге), живёт до такта, если такт успевает снять её раньше предела удаления
(`hide_hopeless`): раньше её не снимают — чем дольше она стоит, тем реже сообщение приходится удалять руками.
Сравнивается время хоста со временем Telegram (`sent` — `date` ответа): часы хоста сверены.

Пояс показа и «сейчас» — всегда аргументами: своего пояса у хранилища нет, он у агента и приходит боту.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo

from awgbot.proto.types import Moment
from awgbot.render import moment as _m

TTL_S = 30 * 86400                 # основа срока снимка: 30 дней, затем до полуночи
TOMB_TTL_S = 90 * 86400            # отметка «больше не хранится»
HIDE_KEEP_S = 24 * 3600 - 30 * 60  # «Скрыть» — не моложе 23 ч 30 мин на такте
DELETE_LIMIT_S = 48 * 3600         # Telegram удаляет сообщение бота только первые 48 часов
TICK_END_S = 6 * 60                # такт после полуночи кончается к 00:06
TICK_MARGIN_S = 30 * 60            # запас к пределу удаления


def iso(at: datetime) -> Moment:
    """Момент хранения: ISO 8601 до секунд со смещением — форма, которую читают часы показа."""
    return Moment(at.isoformat(timespec="seconds"))


def parse(at: str) -> datetime:
    """Момент из базы; строка без смещения — как её читают часы показа. Нечитаемое — `ValueError`."""
    return _m.parse_iso(at, timezone.utc)


def _elapsed(since: datetime, until: datetime) -> float:
    # по абсолютному времени: сутки с переходом времени длиннее или короче 24 часов на стенных часах
    return (until - since).total_seconds()


def _midnight_after(at: datetime, tz: tzinfo, days: int) -> datetime:
    day = at.astimezone(tz).date() + timedelta(days=days)
    # полночь — стенные часы пояса показа (fold=0: в сутки с переходом — первый момент этого дня)
    return datetime(day.year, day.month, day.day, tzinfo=tz)


def expires_at(at: datetime, tz: tzinfo) -> datetime:
    """Момент смерти снимка, созданного в `at`: полночь пояса показа после 30 дней."""
    return _midnight_after(at, tz, TTL_S // 86400 + 1)


def is_due(exp: str, now: datetime) -> bool:
    """Снимок пора сжать в отметку: срок наступил или нечитаем (такой снимок считается протухшим)."""
    try:
        return parse(exp) <= now
    except ValueError:
        return True


def older_than(at: str, seconds: int, now: datetime) -> bool:
    """Момент старше `seconds` к `now`; нечитаемый — старше любого срока."""
    try:
        return _elapsed(parse(at), now) > seconds
    except ValueError:
        return True


def hide_hopeless(sent: str, *, now: datetime, tz: tzinfo) -> bool:
    """«Скрыть» на сообщении не доживёт до такта: к следующему такту (следующая полночь пояса показа + 00:06,
    по абсолютному времени — в сутки с переходом времени они длиннее) сообщению было бы не меньше предела
    удаления минус запас. Так решают, ставить ли кнопку правкой на старое сообщение и снимать ли только что
    поставленную. Нечитаемый `sent` — истина: кнопка неизвестного возраста в чате не стоит."""
    try:
        at = parse(sent)
    except ValueError:
        return True
    next_tick = _midnight_after(now, tz, 1) + timedelta(seconds=TICK_END_S)
    return _elapsed(at, next_tick) >= DELETE_LIMIT_S - TICK_MARGIN_S


def hide_due(sent: str, *, now: datetime, tz: tzinfo) -> bool:
    """«Скрыть» на сообщении пора снять тактом: отправлено не позже `HIDE_KEEP_S` назад либо не доживёт до
    следующего такта (`hide_hopeless`)."""
    if hide_hopeless(sent, now=now, tz=tz):
        return True
    return _elapsed(parse(sent), now) >= HIDE_KEEP_S
