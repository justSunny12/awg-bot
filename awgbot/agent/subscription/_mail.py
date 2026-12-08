"""_mail.py — такт писем с кодом выхода из приостановки.

Пользователь, у которого чат бота доступен только через этот VPN, приостановил подписку и остался без
связи: он присылает код выхода темой письма на ящик установки. Такт читает непрочитанные письма, тема
каждого — код. Отправителю письма не верим (его подделать легко): секрет — только код, одноразовый и
живой, пока идёт приостановка. Ящик читается, только когда есть кому прислать код: TLS, вход и обход
папок ради пустого ящика — лишняя нагрузка и лишний след в сети. Письмо, чей код не принят (или снятие
на нём отказало), — прочитано и без ответа. О снятой приостановке человеку говорится сразу — событием
в транзакции снятия, а не после дочитанного ящика. Взятые письма уже помечены прочитанными: ни снятие,
ни ответ на одно из них не обрывают разбор остальных — иначе их коды пропали бы без следа.
"""
from __future__ import annotations

import logging
from typing import Callable

from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription.model import Resumed
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.subscription")


def tick(ctx: Ctx, live: Callable[[], bool], resume: Callable[[str], Resumed | None]) -> int:
    if not live() or not ctx.mail.resume_where().enabled:
        return 0
    try:
        letters = ctx.mail.unread_take()
    except ApiError as e:
        log.warning("письма с кодом выхода: ящик не прочитан: %s %s", e.name, e.data.get("why", ""))
        return 0
    done = 0
    for letter in letters:
        try:
            got = resume(str(letter.subject).strip())
        except Exception:                                # noqa: BLE001 — одно письмо не роняет прочие
            log.exception("письма с кодом выхода: снятие по письму %d не исполнено", letter.n)
            continue
        if got is None:
            continue
        done += 1
        subject, body = ctx.words.resumed_letter()
        try:
            ctx.mail.reply(letter, "resumed", subject, body)
        except ApiError as e:
            log.warning("письма с кодом выхода: ответ не ушёл: %s %s", e.name, e.data.get("why", ""))
        except Exception:                                # noqa: BLE001 — письма уже сняты: сбой ответа одному
            log.exception("письма с кодом выхода: ответ на письмо %d не ушёл", letter.n)  # не теряет прочие
    return done


__all__ = ["tick"]
