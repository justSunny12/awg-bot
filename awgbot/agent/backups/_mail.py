"""_mail.py — куда уходит копия и письмо с ней.

Канал «почта» действует, только когда ящик настроен (`notify.mail.box()`); иначе копия уходит в чат
администратора, как при канале «чат». Письмо — на сам ящик, вложением шифрованный файл копии (в базе
закрытые ключи — открытых копий нет вовсе). Тема и тело — словами поставщика (`_words.Words`): те же,
что подпись копии в чате. Письмо не ушло — не отказ: копия ждёт доставки в чат, код причины почты —
в ответе.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import CHANNEL, Channel, Made
from awgbot.agent.notify.mail.model import Body, FilePath, Subject
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.backups")

SUBJECT_MAX: Final = 200


def channel(ctx: Ctx) -> Channel:
    """`email` — только при настроенном ящике, иначе `telegram`."""
    chosen = str(ctx.conf.get(CHANNEL) or "telegram").lower()
    return "email" if chosen == "email" and ctx.mail.box() is not None else "telegram"


@dataclass(frozen=True)
class Sent:
    to: str
    failed: bool
    check: str


def send(ctx: Ctx, made: Made, paths: list[Path]) -> Sent:
    """Письмо с копией на свой ящик; ушло — `to`, не ушло — `failed` и код причины почты."""
    box = ctx.mail.box()
    if box is None or ctx.words is None:
        return Sent("", True, "")
    subject, body = ctx.words.copy_letter(made, ctx.conf.tz())
    try:
        ctx.mail.send("copy", Subject(subject[:SUBJECT_MAX]), Body(body), [FilePath(str(p)) for p in paths])
    except ApiError as e:
        check = str(e.data.get("check") or "")
        log.warning("копия: на почту не ушла (%s) — ждёт доставки в чат", check or e.data.get("why") or e.name)
        return Sent("", True, check[:32])
    return Sent(str(box.login)[:254], False, "")


def mailed(made: Made, sent: Sent | None) -> Made:
    """Ответ о копии с исходом письма (`None` — письма не было: канал «чат»)."""
    if sent is None:
        return made
    if sent.failed:
        return replace(made, mail_failed=True, mail_check=sent.check)
    return replace(made, mailed_to=sent.to)


__all__ = ["Sent", "channel", "mailed", "send"]
