"""prints.py — канонический текст разделов и отпечатки документа: по ним сервер решает, что расходится и
уедет, а шлюз называет в снимке, что стоит.

Отпечаток раздела — sha256(«awgbot-cfg-v1» ‖ раздел ‖ канонический текст), первые 16 знаков; пустой текст
(заглушка: ящик не задан, раздела нет) — пустой отпечаток. Простой хэш, не HMAC ключом канала: значения сервер
и так знает, а отпечаток не должен меняться при смене ключей линка. Отпечаток раздела `bot` — от его
канонического текста (`bot_text`): поставщик и токен; «без бота» — тот же раздел с пустым поставщиком.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.wire.gwchan.doc import (BotSec, EnvPut, MailSec, Print, QuorumSection, ReserveSection,
                                          SectionName, UplinkConf)
from awgbot.agent.wire.ident import Entry

PRINT_LEN: Final = 16
DOMAIN: Final = "awgbot-cfg-v1"
NO_BOT_TEXT: Final = "p=\n"                      # «без бота»: section_print("bot", NO_BOT_TEXT)


def section_print(section: str, text: str) -> Print:
    ...


def doc_print(prints: Mapping[SectionName, Print]) -> Print:
    """Отпечаток документа — от «раздел=отпечаток» по `doc.SECTIONS` (поле `hash` слова `cfg`)."""
    ...


def env_text(env: EnvPut) -> str:
    """«ИМЯ=значение\\n» по `doc.ENV_KEYS`, значения нормализованы (`wgconf.norm`)."""
    ...


def env_print(env: EnvPut) -> Print:
    ...


def mail_text(mail: MailSec | None) -> str:
    """Ящик и серверы по `doc.MAIL_KEYS`; неполный ящик — заглушка, текст пуст."""
    ...


def mail_print(mail: MailSec | None) -> Print:
    ...


def server_print(name: str) -> Print:
    ...


def bot_text(sec: BotSec) -> str:
    """«p=<поставщик>\ntoken=<токен>\n»; без бота — `NO_BOT_TEXT`."""
    ...


def bot_print(sec: BotSec) -> Print:
    """`section_print("bot", bot_text(sec))`."""
    ...


def admin_print(descriptor: tuple[Entry, ...]) -> Print:
    """Над номерами привязок (`wire/ident.descriptor_print`)."""
    ...


def link_print(conf_text: str) -> Print:
    """Канонический текст без штампа и комментариев; не разбирается — пусто (на шлюзе — «стоит не наш»)."""
    ...


def uplink_print(up: UplinkConf) -> Print:
    ...


def reserve_print(sec: ReserveSection | None) -> Print:
    ...


def quorum_print(sec: QuorumSection | None) -> Print:
    ...


def key_fp(*pubkeys: str) -> str:
    """Отпечаток пары ключей для сверки глазами: «ab12 cd34» (поле `fp` слова `link_next`, `KeyPrint` слотов)."""
    ...
