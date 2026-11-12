"""_ask.py — очередь вопросов человеку: что висит, что открыть первым, что снято ручной правкой.

Одно живое меню — один вопрос: остальные ждут в очереди (аплинк, почта, копия
настроек шлюза — в этом порядке); решил одно — открывается следующее. Срока у
вопроса нет.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _decide
from awgbot.agent.kernel.keys import pubkey_or_empty
from awgbot.common import wgconf

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg


def questions(c: "Cfg") -> list[str]:
    """Разделы с висящими вопросами по порядку очереди; вопросы, потерявшие
    смысл после ручной правки, по дороге снимаются."""
    _decide.drop_stale_questions(c)
    wait = _decide.wait(c)
    keep = c.p.svc.keep_section()
    return c.rekey.pending_section() + [keep if s == "keep" else s for s in _decide.QUESTION_SECTIONS
                                        if s in wait or (s == "keep" and keep)]


def question(c: "Cfg", section: str) -> Rec | None:
    """Что показать: раздел и чем отличается (без значений секретов)."""
    if section not in questions(c):
        return None
    if section == "link":
        return c.rekey.question()
    if section in ("keep", "keep_dev", "keep_same"):
        return c.p.svc.keep_question()
    value = _decide.pending(c).get(section) or {}
    if section == "mail":
        return {"section": "mail", "differs": mail_differs(c, value)}
    try:
        device = pubkey_or_empty(wgconf.parse(value.get("conf", "")).get("Interface", "PrivateKey"))
    except wgconf.WgConfError:
        device = ""
    return {"section": "uplink", "fp": c.uplink.fp(value), "device": device[:4]}


def mail_differs(c: "Cfg", value: Rec) -> list[str]:
    """«ящик» (адрес или пароль) и/или «серверы IMAP/SMTP» — что именно
    отличается; значений в ответе нет."""
    acc = c.p.svc.email_account()
    out = []
    if acc is None:
        return ["ящик"]
    if (acc.login, acc.password) != (value.get("login"), value.get("password")):
        out.append("ящик")
    if (acc.imap_host, int(acc.imap_port), acc.smtp_host, int(acc.smtp_port)) != (
            value.get("imap_host"), int(value.get("imap_port") or 0), value.get("smtp_host"),
            int(value.get("smtp_port") or 0)):
        out.append("серверы IMAP/SMTP")
    return out or ["ящик"]
