"""_mail.py — такт писем с кодом выхода из приостановки.

Пользователь, у которого чат бота доступен только через этот VPN, приостановил подписку и остался без
связи: он присылает код выхода темой письма на ящик установки. Такт читает непрочитанные письма, тема
каждого — код. Отправителю письма не верим (его подделать легко): секрет — только код, одноразовый и
живой, пока идёт приостановка. Ящик читается, только когда есть кому прислать код: TLS, вход и обход
папок ради пустого ящика — лишняя нагрузка и лишний след в сети. Письмо, чей код не принят, —
прочитано и без ответа. Снятие отказало (база занята) — второй раз ящик это письмо не отдаст: оно ждёт
в памяти, и следующий ход начинает с него, до чтения ящика (ответить можно только на письмо последней
выдачи). О снятой приостановке человеку говорится сразу — событием в транзакции снятия, а не после
дочитанного ящика. Взятые письма уже помечены прочитанными: ни снятие, ни ответ на одно из них не
обрывают разбор остальных — иначе их коды пропали бы без следа.
"""
from __future__ import annotations

import logging
from typing import Callable, Sequence

from awgbot.agent.notify.mail.model import Letter
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription.model import Resumed
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.subscription")


def tick(ctx: Ctx, live: Callable[[], bool], resume: Callable[[str], Resumed | None], owed: list[Letter]) -> None:
    """`owed` — письма прошлых ходов, на которых снятие отказало; живёт у вызывающего."""
    if not live() or not ctx.mail.resume_where().enabled:
        owed.clear()
        return
    again = owed[:]
    owed.clear()
    _each(ctx, again, resume, owed)
    try:
        letters = ctx.mail.unread_take()
    except ApiError as e:
        log.warning("письма с кодом выхода: ящик не прочитан: %s %s", e.name, e.data.get("why", ""))
        return
    _each(ctx, letters, resume, owed)


def _each(ctx: Ctx, letters: Sequence[Letter], resume: Callable[[str], Resumed | None], owed: list[Letter]) -> None:
    for letter in letters:
        try:
            got = resume(str(letter.subject).strip())
        except Exception:                                # noqa: BLE001 — одно письмо не роняет прочие
            log.exception("письма с кодом выхода: снятие по письму %d не исполнено — повторит следующий ход", letter.n)
            owed.append(letter)
            continue
        if got is None:
            continue
        subject, body = ctx.words.resumed_letter()
        try:
            ctx.mail.reply(letter, "resumed", subject, body)
        except ApiError as e:
            log.warning("письма с кодом выхода: ответ не ушёл: %s %s", e.name, e.data.get("why", ""))
        except Exception:                                # noqa: BLE001 — письма уже сняты: сбой ответа одному
            log.exception("письма с кодом выхода: ответ на письмо %d не ушёл", letter.n)  # не теряет прочие


__all__ = ["tick"]
