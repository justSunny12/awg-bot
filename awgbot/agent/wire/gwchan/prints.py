"""prints.py — канонический текст разделов и отпечатки документа: по ним сервер решает, что расходится и
уедет, а шлюз называет в снимке, что стоит.

Отпечаток раздела — sha256(«awgbot-cfg-v1» ‖ раздел ‖ канонический текст), первые 16 знаков; пустой текст
(заглушка: ящик не задан, раздела нет) — пустой отпечаток. Простой хэш, не HMAC ключом канала: значения сервер
и так знает, а отпечаток не должен меняться при смене ключей линка. Отпечаток раздела `bot` — от его
канонического текста (`bot_text`): поставщик и токен; «без бота» — тот же раздел с пустым поставщиком.
"""
from __future__ import annotations

import hashlib
from typing import Final, Mapping

from awgbot.agent.wire.gwchan.doc import (ENV_KEYS, MAIL_KEYS, SECTIONS, BotSec, EnvPut, MailSec, Print,
                                          QuorumSection, ReserveSection, SectionName, UplinkConf)
from awgbot.agent.wire.gwchan.wgconf import WgConfError, canonical, drop_keys, norm, parse
from awgbot.agent.wire.ident import Entry, descriptor_print

PRINT_LEN: Final = 16
DOMAIN: Final = "awgbot-cfg-v1"
NO_BOT_TEXT: Final = "p=\n"                      # «без бота»: section_print("bot", NO_BOT_TEXT)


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


def mail_text(mail: MailSec | None) -> str:
    """Ящик и серверы по `doc.MAIL_KEYS`; неполный ящик — заглушка, текст пуст. Пароль — как есть, без
    нормализации пробелов: пароль, сменённый только пробелами, — другой пароль, и отпечаток обязан смениться."""
    if mail is None:
        return ""
    if not (norm(mail.login) and mail.password and norm(mail.imap_host) and norm(mail.smtp_host)):
        return ""
    return "".join(f"{k}={mail.password if k == 'password' else norm(getattr(mail, k))}\n" for k in MAIL_KEYS)


def mail_print(mail: MailSec | None) -> Print:
    return section_print("mail", mail_text(mail))


def server_print(name: str) -> Print:
    return section_print("server", norm(name))


def bot_text(sec: BotSec) -> str:
    """«p=<поставщик>\ntoken=<токен>\n»; без бота — `NO_BOT_TEXT`."""
    if not sec.p:
        return NO_BOT_TEXT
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


def reserve_print(sec: ReserveSection | None) -> Print:
    if sec is None:
        return ""
    try:
        canon = canonical(parse(sec.link.conf), "rsvlink") if sec.link.conf else ""
    except WgConfError:
        return ""
    text = (f"{canon}self={norm(sec.self)}\nstate={norm(sec.state)}\nmove={int(sec.move)}\n"
            f"chan={int(sec.chan)}\n"
            # адрес основы и имя записи — опора факта записи и текстов: их смена тянет документ
            f"peer_host={norm(sec.peer_host)}\nrecord={norm(sec.record)}\n"
            f"name={norm(sec.name)}\nslot={int(sec.slot)}\n"
            + ("tg=1\n" if sec.tg else "")
            + (f"peer_name={norm(sec.peer_name)}\n" if sec.peer_name else ""))
    return section_print("reserve", text)


def quorum_print(sec: QuorumSection | None) -> Print:
    if sec is None or not sec.l:
        return ""
    canon = []
    for key in ("h", "r"):
        text = sec.probes.get(key, "")
        try:
            canon.append(f"{key}:" + (canonical(parse(text), "rsvlink") if text else ""))
        except WgConfError:
            return ""
    p = sec.point
    timing = dict(sec.timing)
    # отпечаток многочлена (`point.qf`) в отпечаток раздела не входит: новый многочлен и так меняет точку `y`
    text = (f"l={norm(sec.l)}\ng={int(sec.g)}\nmembers={','.join(str(m) for m in sec.members)}\n"
            f"t={int(sec.t)}\nport={int(sec.port)}\n" + "\n".join(canon)
            + f"\npoint={int(p.x)}:{norm(p.y)}:{int(p.q_gen)}\ne={int(sec.e)}\n"
            # цифры лидера: их смена — новый документ голосующим
            + ("timing=" + ",".join(f"{k}:{timing[k]}" for k in sorted(timing)) + "\n" if timing else ""))
    return section_print("quorum", text)


def key_fp(*pubkeys: str) -> str:
    """Отпечаток пары ключей для сверки глазами: «ab12 cd34» (поле `fp` слова `link_next`, `KeyPrint` слотов)."""
    if not all(pubkeys):
        return ""
    h = hashlib.sha256("\n".join(pubkeys).encode()).hexdigest()[:8]
    return f"{h[:4]} {h[4:]}"
