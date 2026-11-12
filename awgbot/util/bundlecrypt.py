"""
bundlecrypt.py — ключ из приватного ключа линка и распознавание прежнего файла.

derive_key выводит 32-байтовый ключ из ТЕКУЩЕГО приватного ключа линка
шлюза: его знают обе стороны (ВПС сгенерировал и хранит в конфиге шлюза,
шлюз — в своём awglink.conf), и он никогда не ездил через чат. На нём стоят
ключ канала (gwlink.channel_key) и подписи заявок (gwsign); строка
персонализации — прежняя, иначе ключи разошлись бы с уже выданными.

MAGIC — подпись шифрованного файла перевыпуска выпусков до 3.3.1: агент
узнаёт такой файл, пересланный из истории чата, и отказывает ему словами.

Примитив — libsodium (PyNaCl уже в зависимостях ради бэкапов): BLAKE2b как KDF.

derive_key переехал в ядро агента (`awgbot/agent/kernel/chankeys.py`: на нём же
стоят ключи каналов пары и гостевого канала, которые модулям агента нужны без
util); здесь — тот же объект под прежним именем.
"""
from __future__ import annotations

import re

from awgbot.agent.kernel.chankeys import derive_key
from awgbot.agent.kernel.chankeys import _PERSON  # noqa: F401

MAGIC = b"AWGGWB1\n"

__all__ = ["MAGIC", "derive_key", "read_privkey"]


def read_privkey(conf_text: str) -> str:
    """PrivateKey из текста awg-конфига (первое вхождение, [Interface])."""
    m = re.search(r"^\s*PrivateKey\s*=\s*(\S+)", conf_text, re.M)
    if not m:
        raise ValueError("в конфиге нет PrivateKey")
    return m.group(1)
