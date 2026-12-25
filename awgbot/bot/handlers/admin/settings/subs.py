"""subs.py — «💳 Подписки»: бонус при исчерпании лимита, отсрочка, дни паузы. Действующие значения называют владельцы
правил (`traffic.bonus`, `subscription.rules`): испорченная запись бонуса у них — умолчание, а не слово файла."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import GRACE_DAYS, PAUSE_MONTH, PAUSE_YEAR, Rules
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import BONUS, BONUS_SETTING, Bonus
from awgbot.bot import screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section, values
from awgbot.render.settings import subs as words
from awgbot.render.settings import terms

SEC: Final = kb.SUBS
YEAR_CAP: Final = 2                      # годовая пауза копится за два продления
MONTH_CAP: Final = 12                    # ежемесячная — за двенадцать
WORD_MAX: Final = 32                     # запись бонуса короче; длиннее — заведомо не она


@dataclass(frozen=True)
class Seen:
    bonus: Bonus
    rules: Rules


async def _seen(link: Link) -> Seen:
    bonus, rules = batch_ok(await link.batch(link.of(traffic_api.Api, "traffic").bonus.call(),
                                             link.of(subscription_api.Api, "subscription").rules.call()), "")
    return Seen(bonus, rules)


def _bonus(s: Seen) -> str:
    return words.bonus(int(s.bonus.gb), int(s.bonus.pct), int(s.bonus.cap))


def _parts(s: Seen, gateways: bool) -> screens.Parts:
    year, month = int(s.rules.pause_total_days), int(s.rules.pause_month_days)
    rows = [(words.BONUS, kb.value(SEC, BONUS_SETTING, _bonus(s))),
            (words.GRACE, kb.value(SEC, GRACE_DAYS, words.days(int(s.rules.grace_days)))),
            (words.PAUSE, ""), (words.YEAR, kb.value(SEC, PAUSE_YEAR, words.pause(year, YEAR_CAP * year))),
            (words.MONTH, kb.value(SEC, PAUSE_MONTH, words.pause(month, MONTH_CAP * month)))]
    return terms.page(kb.path(), terms.SUBS, rows, words.NOTE), common.under(gateways)


def _typed(text: str) -> str:
    """Форму записи знает владелец ключа; пустое и заведомо не запись — переспрос здесь же."""
    if not text or len(text) > WORD_MAX:
        raise section.Bad(words.BONUS_BAD)
    return text


async def _put_bonus(link: Link, word: str) -> None:
    await values.put(link, BONUS_SETTING, word)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts,
    fields=(section.Field(BONUS_SETTING, words.BONUS, lambda s: terms.ask(words.BONUS_ASK, _bonus(s), *words.BONUS_HINT),
                          _typed, _put_bonus, {BONUS: words.BONUS_BAD}),
            section.number(GRACE_DAYS, words.GRACE, words.GRACE_ASK, words.DAYS, lambda s: int(s.rules.grace_days)),
            section.number(PAUSE_YEAR, words.YEAR, words.YEAR_ASK, words.DAYS, lambda s: int(s.rules.pause_total_days)),
            section.number(PAUSE_MONTH, words.MONTH, words.MONTH_ASK, words.DAYS, lambda s: int(s.rules.pause_month_days)))))
