"""prints.py — канонический текст разделов и отпечатки документа: по ним сервер решает, что расходится и
уедет, а шлюз называет в снимке, что стоит.

Отпечаток раздела — sha256(«awgbot-cfg-v1» ‖ раздел ‖ канонический текст), первые 16 знаков; пустой текст
(раздела нет) — пустой отпечаток. Ящика нет (не задан или задан не до конца) — текст «none»: отпечаток не пуст, и
«ящика нет» сервера сходится со стоящим «ящика нет» шлюза. Простой хэш, не HMAC ключом канала: значения сервер
и так знает, а отпечаток не должен меняться при смене ключей линка. Отпечаток раздела `bot` — от его
канонического текста (`bot_text`): поставщик и токен.
"""
from __future__ import annotations

import hashlib
import json
from typing import Final, Mapping

from awgbot.agent.wire.gwchan.doc import (ENV_KEYS, MAIL_KEYS, SECTIONS, WATCH_KEYS, BotSec, EnvPut, MailNone,
                                          MailSec, Print, SectionName, UplinkConf, WatchPut)
from awgbot.agent.wire.gwchan.wgconf import WgConfError, canonical, drop_keys, norm, parse
from awgbot.agent.wire.ident import Entry, descriptor_print

PRINT_LEN: Final = 16
DOMAIN: Final = "awgbot-cfg-v1"


def section_print(section: str, text: str) -> Print:
    if not text:
        return ""
    return hashlib.sha256(f"{DOMAIN}\n{section}\n{text}".encode()).hexdigest()[:PRINT_LEN]


def doc_print(prints: Mapping[SectionName, Print]) -> Print:
    """Отпечаток документа — от «раздел=отпечаток» по `doc.SECTIONS` (поле `hash` слова `cfg`)."""
    text = "\n".join(f"{s}={prints.get(s, '') or ''}" for s in SECTIONS)
    return hashlib.sha256(f"{DOMAIN}\ndoc\n{text}".encode()).hexdigest()[:PRINT_LEN]


def env_text(env: EnvPut) -> str:
    """«ИМЯ=значение\\n» по `doc.ENV_KEYS`, значения нормализованы (`wgconf.norm`)."""
    return "".join(f"{k}={norm(env.get(k, ''))}\n" for k in ENV_KEYS)


def env_print(env: EnvPut) -> Print:
    return section_print("env", env_text(env))


MAIL_NONE_TEXT: Final = "none\n"


def mail_text(mail: MailSec | MailNone | None) -> str:
    """Ящик и серверы по `doc.MAIL_KEYS`; ящика нет (`None`, `MailNone`, неполный ящик) — `MAIL_NONE_TEXT`.
    Пароль — как есть, без нормализации пробелов: пароль, сменённый только пробелами, — другой пароль, и
    отпечаток обязан смениться."""
    if mail is None or isinstance(mail, MailNone):
        return MAIL_NONE_TEXT
    if not (norm(mail.login) and mail.password and norm(mail.imap_host) and norm(mail.smtp_host)):
        return MAIL_NONE_TEXT
    return "".join(f"{k}={mail.password if k == 'password' else norm(getattr(mail, k))}\n" for k in MAIL_KEYS)


def mail_print(mail: MailSec | MailNone | None) -> Print:
    return section_print("mail", mail_text(mail))


def watch_text(watch: WatchPut) -> str:
    """«ключ=значение JSON\n» по `doc.WATCH_KEYS` (тумблер — true/false, число — числом, строка — в кавычках:
    «1» и 1 различаются); ключа нет — пустое значение."""
    return "".join(f"{k}={json.dumps(watch[k], ensure_ascii=False) if k in watch else ''}\n" for k in WATCH_KEYS)


def watch_print(watch: WatchPut) -> Print:
    return section_print("watch", watch_text(watch))


def server_print(name: str) -> Print:
    return section_print("server", norm(name))


def bot_text(sec: BotSec) -> str:
    """«p=<поставщик>\ntoken=<токен>\n»."""
    return f"p={sec.p}\ntoken={sec.token}\n"


def bot_print(sec: BotSec) -> Print:
    """`section_print("bot", bot_text(sec))`."""
    return section_print("bot", bot_text(sec))


def admin_print(descriptor: tuple[Entry, ...]) -> Print:
    """Над номерами привязок (`wire/ident.descriptor_print`)."""
    return section_print("admin", descriptor_print(list(descriptor)))


def link_print(conf_text: str) -> Print:
    """Канонический текст без штампа и комментариев; не разбирается — пусто (на шлюзе — «стоит не наш»)."""
    if not str(conf_text or "").strip():
        return ""
    try:
        return section_print("link", canonical(parse(conf_text), "link"))
    except WgConfError:
        return ""


def uplink_print(up: UplinkConf) -> Print:
    try:
        canon = canonical(drop_keys(parse(up.conf), ("PostUp", "PostDown")), "uplink") if up.conf else ""
    except WgConfError:
        return ""
    if not canon:
        return ""
    # PostUp/PostDown политики дописывает скрипт обвязки на шлюзе: в отпечаток они не идут
    return section_print("uplink", f"{canon}pubkey={norm(up.pubkey)}\nprev_pubkey={norm(up.prev_pubkey)}\n")


def key_fp(*pubkeys: str) -> str:
    """Отпечаток пары ключей для сверки глазами: «ab12 cd34» (поле `fp` слова `link_next`, `KeyPrint` слотов)."""
    if not all(pubkeys):
        return ""
    h = hashlib.sha256("\n".join(pubkeys).encode()).hexdigest()[:8]
    return f"{h[:4]} {h[4:]}"
