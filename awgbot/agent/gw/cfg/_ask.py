"""_ask.py — очередь вопросов человеку: что висит, что открыть первым, что снято ручной правкой.

Одно живое меню — один вопрос: остальные ждут в очереди (аплинк, администратор,
почта, копия настроек шлюза — в этом порядке); решил одно — открывается
следующее. Срока у вопроса нет.

Что вопрос ждёт человека, говорит событие (`agent/gw/_question.py`): его выпускает
клиент канала, когда вопрос повис по слову сервера, и старт процесса — о висящих
вопросах, о которых очередь ещё не говорит (`announce`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw import _question
from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _decide, _id1
from awgbot.agent.kernel.keys import pubkey_or_empty
from awgbot.common import wgconf
from awgbot.common.gwchan import id1

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg


def questions(c: "Cfg") -> list[str]:
    """Разделы с висящими вопросами по порядку очереди; вопросы, потерявшие
    смысл после ручной правки, по дороге снимаются."""
    _decide.drop_stale_questions(c)
    wait = _decide.wait(c)
    keep = c.p.svc.keep_section()
    # очередь новой формы: вопрос об администраторе висит только у неё, у прежней
    # очередь та же, что прежде
    return c.rekey.pending_section() + [keep if s == "keep" else s for s in id1.QUESTION_SECTIONS
                                        if s in wait or (s == "keep" and keep)]


def announce(c: "Cfg", *, again: bool) -> list[str]:
    """Старт процесса: событие о каждом висящем вопросе, о котором очередь ещё не говорит
    (`_question.announce`: `again` — после смены бота). Ответ — разделы, о которых выпущено."""
    return _question.announce(c.events, questions(c), again=again)


def question(c: "Cfg", section: str) -> Rec | None:
    """Что показать: раздел и чем отличается (без значений секретов)."""
    if section not in questions(c):
        return None
    if section == "link":
        return c.rekey.question()
    if section in ("keep", "keep_dev", "keep_same"):
        return c.p.svc.keep_question()
    if section == "admin":
        return _id1.difference(c, _decide.pending(c).get("admin"))
    value = _decide.pending(c).get(section) or {}
    if section == "mail":
        return {"section": "mail", "differs": mail_differs(c, value)}
    try:
        device = pubkey_or_empty(wgconf.parse(value.get("conf", "")).get("Interface", "PrivateKey"))
    except wgconf.WgConfError:
        device = ""
    return {"section": "uplink", "fp": c.uplink.fp(value), "device": device[:4]}


_MAIL_WORDS = {"box": "ящик", "servers": "серверы IMAP/SMTP"}


def mail_parts(c: "Cfg", value: Rec) -> list[str]:
    """Что именно отличается в почте: `box` (адрес или пароль) и/или `servers`
    (серверы IMAP/SMTP); значений в ответе нет."""
    acc = c.p.svc.email_account()
    out = []
    if acc is None:
        return ["box"]
    if (acc.login, acc.password) != (value.get("login"), value.get("password")):
        out.append("box")
    if (acc.imap_host, int(acc.imap_port), acc.smtp_host, int(acc.smtp_port)) != (
            value.get("imap_host"), int(value.get("imap_port") or 0), value.get("smtp_host"),
            int(value.get("smtp_port") or 0)):
        out.append("servers")
    return out or ["box"]


def mail_differs(c: "Cfg", value: Rec) -> list[str]:
    """«ящик» (адрес или пароль) и/или «серверы IMAP/SMTP» — что именно
    отличается; значений в ответе нет."""
    return [_MAIL_WORDS[p] for p in mail_parts(c, value)]
