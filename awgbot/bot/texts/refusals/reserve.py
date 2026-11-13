"""reserve.py — слова отказов раздела «🛟 Резерв»: его действий (тумблеры, аварийный код, «🌐 DNS-запись»,
приглашение и принятие, удаление пары) и кнопок хода (переезд, возврат, «вернуть без …», просьба вернуть
пользователей второго сервера, пульт, «не ждать», возврат записи гостю, просьба гостевого экземпляра
о возврате).

Действия раздела. Тела резерва отказывают словами (приглашение, принятие, токен провайдера записи,
удаление пары, смена кода): агент отдаёт их в `data.detail` отказа `said` (простой текст) или `said_html`
(размечено) — они идут как есть, как прежде текст исключения. Свои слова — у кодов: кода нет, резерва
нет, приглашения нет (и кнопка прежнего приглашения), письмо с кодом не ушло — его причина как есть,
файл настроек не пишется — слова хранилища.

Кнопки хода. Тела резерва отказывают словами (причины в состоянии пары — уже словами: кодами они
заговорят у автоматов резерва), агент отдаёт их как есть в `data.said` — те же, что прежний обработчик
показывал текстом отказа; размеченные тем, кто отказал, — своим кодом (разметку снимает показ). У
возврата записи гостю и просьбы гостя о возврате отказы — кодами, слова — прежние всплывашки
обработчиков.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.agent.reserve.acts.model import FOREIGN, GONE, MAIL, NO_CODE, SAID, SAID_HTML, UNWRITABLE
from awgbot.agent.reserve.model import NO_PAIR
from awgbot.agent.reserve.move.model import NO_LINK, REFUSED, REFUSED_MARKED, STALE
from awgbot.bot.texts.reserve.pairing import CODE_GONE
from awgbot.bot.texts.reserve.section import REARM_NO_LINK, REARM_STALE

CODE_NONE: Final = "Кода нет — он появится после подключения резерва"
NO_RESERVE: Final = "Резерва нет"
GUEST_NO_LINK: Final = "Нет связи с ботом резерва — попробуй через минуту"

Entry = Union[str, Callable[[Mapping[str, object]], str]]

# действия раздела — тела, отказывающие словами: простым текстом и размеченными
_SAYS: Final = ("reserve.code_renew", "reserve.dns_provider_next", "reserve.dns_token_put", "reserve.invite",
                "reserve.invite_cancel", "reserve.accept_check", "reserve.accept_go", "reserve.unpair")
_PUTS: Final = ("reserve.ready_put", "reserve.rf_mine_put", "reserve.return_put")
# кнопки хода, чей отказ — слова тела
SAID_OPS: Final = ("reserve.move", "reserve.return_start", "reserve.force", "reserve.evict", "reserve.pult_give",
                   "reserve.c9_drop")


def _detail(data: Mapping[str, object]) -> str:
    return str(data.get("detail") or "")


def _said(data: Mapping[str, object]) -> str:
    return str(data.get("said") or "")


WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    **{(op, SAID): _detail for op in _SAYS},
    **{(op, SAID_HTML): _detail for op in _SAYS},
    **{(op, UNWRITABLE): _detail for op in _PUTS},
    ("reserve.code_show", NO_CODE): CODE_NONE,
    ("reserve.code_mail", NO_CODE): CODE_NONE,
    ("reserve.code_mail", MAIL): _detail,
    ("reserve.code_renew", NO_PAIR): NO_RESERVE,
    ("reserve.invite_cancel", GONE): CODE_GONE,
    ("reserve.invite_cancel", FOREIGN): CODE_GONE,
    **{(op, REFUSED): _said for op in SAID_OPS},
    **{(op, REFUSED_MARKED): _said for op in SAID_OPS},
    ("reserve.rearm", STALE): REARM_STALE,
    ("reserve.rearm", NO_LINK): REARM_NO_LINK,
    ("reserve.guest_back", NO_LINK): GUEST_NO_LINK,
}

MARKUP: Final = (frozenset((op, SAID_HTML) for op in _SAYS)
                 | frozenset((op, REFUSED_MARKED) for op in SAID_OPS))

__all__ = ["CODE_NONE", "GUEST_NO_LINK", "MARKUP", "NO_RESERVE", "SAID_OPS", "WORDS"]
