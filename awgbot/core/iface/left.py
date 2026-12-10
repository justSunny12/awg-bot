"""left.py — что приём модели интерфейса сервера из файла не берёт: перечень для журнала и агента, без значений.

Файл после приёма собирается из модели целиком, и строки вне её из него уходят. Перечень называет их так, чтобы
не повторить ни одного значения (в строках бывают ключи и команды): имена ключей `[Interface]`, которых модель
не держит (`PostUp`, `Table`, `DNS`, незнакомые), имена ключей блоков `[Peer]` вне ключа, общего ключа и адресов
(`Endpoint`, `PersistentKeepalive`) — по порядку файла и без повторов, и число строк-комментариев всего файла. Свои строки модели — не выброшенное: закомментированный параметр протокола, который модель держит
закомментированным, и шапка собранного файла (`conf.HEAD_NOTE`). Имя сравнивается как записано: модель читает
ключи с точным регистром, и `listenport` она не берёт — он в перечне. Имя не по форме ключа (пробел, кусок
ключа WireGuard до его `=`) в перечень не идёт: значением оно быть может, именем — нет. Строки пиров — правило
`peer_put` (`store.of_text` считает отвергнутые пиры; их число вызывающий кладёт в `Lost.peers`).
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.core.iface import conf, store
from awgbot.core.iface.model import KEY_NAME, LEFT_KEYS
from awgbot.core.iface.prev import Lost

MODEL_KEYS: Final = frozenset({"PrivateKey", "Address", "ListenPort", "MTU", *conf.OBF_KEYS})
PEER_KEYS: Final = frozenset({"PublicKey", "PresharedKey", "AllowedIPs"})
_NAME: Final = re.compile(rf"[A-Za-z][A-Za-z0-9_]{{0,{KEY_NAME - 1}}}")


def left_of(text: str, model: store.Model, peers: int = 0) -> Lost:
    """Имена ключей `[Interface]` и `[Peer]` вне модели (каждых не больше `LEFT_KEYS`, первые по файлу) и число
    строк-комментариев, которых модель не держит. `model` — модель, принятая из этого же текста; `peers` — сколько
    пиров `of_text` не взял."""
    hidden = {o.key for o in model.opts if o.commented}
    note = {line.strip() for line in conf.HEAD_NOTE}
    keys: list[str] = []
    peer_keys: list[str] = []
    comments = 0
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line
            continue
        if line.startswith("#"):
            name = line.lstrip("# \t").split("=", 1)[0].strip()
            if section == "[Interface]" and "=" in line and name in hidden:
                hidden.discard(name)                 # первую такую строку модель и держит (`conf.param`)
            elif line not in note:
                comments += 1
            continue
        if "=" not in line:
            continue
        name = line.split("=", 1)[0].strip()
        found, known = {"[Interface]": (keys, MODEL_KEYS), "[Peer]": (peer_keys, PEER_KEYS)}.get(section, (None, ()))
        if found is not None and name not in known and _NAME.fullmatch(name) and name not in found \
                and len(found) < LEFT_KEYS:
            found.append(name)
    return Lost(keys=tuple(keys), comments=comments, peer_keys=tuple(peer_keys), peers=peers)


__all__ = ["MODEL_KEYS", "PEER_KEYS", "left_of"]
