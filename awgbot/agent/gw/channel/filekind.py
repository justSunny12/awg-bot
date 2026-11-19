"""filekind.py — какой файл прислали в чат бота шлюза: по имени и по началу.

Конфигурацию шлюз получает только документом по каналу, своих резервных копий у шлюза нет. Поэтому из файлов чата
серверу уходит только резервная копия сервера AWG (вторая точка входа восстановления; вопрос — в чате бота сервера);
резервная копия шлюза прежних версий и файл конфигурации шлюза (первого применения или шифрованный перевыпуск
прежних выпусков — по имени или по началу) — отказ своим кодом (в файле ключи: бот убирает его из чата); прочее —
«не наш файл» (бот молчит). Крупнее предела Bot API — «большой», если по имени это резервная копия сервера, иначе
«не наш».

Узнавание резервной копии — как в 4.2.0: по имени (`awg-bot-backup-main…`, `awg-bot-backup-gw…`/`awg-bot-gw…`,
`awg-bot-backup…` с расширением архива) либо по содержимому: заголовок шифрованной копии или метка в открытом
архиве (`state/backup-meta.json`, роль шлюза — копия шлюза).
"""
from __future__ import annotations

import io
import json
import tarfile
from typing import Final

SUFFIXES: Final = (".tgz", ".tgz.enc", ".tar.gz", ".tar.gz.enc")
COPY_MAGIC: Final = b"AWGBK1"                    # шифрованная резервная копия awg-bot
BUNDLE_MAGIC: Final = b"AWGGWB1\n"               # шифрованный файл перевыпуска шлюза прежних выпусков
BUNDLE_NAME: Final = "awg-gw-bundle"
META: Final = "state/backup-meta.json"
HEAD: Final = 4096


def by_name(name: str) -> str:
    """Чья резервная копия по имени: «main», «gw», «any» (роль внутри) или пусто — не копия."""
    n = (name or "").lower()
    if not n.endswith(SUFFIXES):
        return ""
    if n.startswith("awg-bot-backup-main"):
        return "main"
    if n.startswith(("awg-bot-backup-gw", "awg-bot-gw")):
        return "gw"
    if n.startswith("awg-bot-backup"):
        return "any"
    return ""


def bundle_by_name(name: str) -> bool:
    n = (name or "").lower()
    return n.startswith(BUNDLE_NAME) and n.endswith(".sh")


def by_content(named: str, blob: bytes) -> str:
    """Чья резервная копия по содержимому (имя — запасом): «main», «gw», «any» или пусто."""
    if blob.startswith(COPY_MAGIC):
        return named or "any"
    if blob[:2] == b"\x1f\x8b" or blob[257:262] == b"ustar":
        role = _label_role(blob)
        if role is not None:
            return "gw" if role == "gw" else "main"
    return named


def bundle_by_content(blob: bytes) -> bool:
    head = blob[:HEAD]
    return head.startswith(BUNDLE_MAGIC) or (head.startswith(b"#!/bin/sh") and BUNDLE_NAME.encode() in head)


def _label_role(blob: bytes) -> str | None:
    """Роль из метки открытого архива; не архив или метки нет — `None`."""
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as tar:
            f = tar.extractfile(META)
            meta = json.loads(f.read().decode()) if f else None
    except Exception:                                     # noqa: BLE001 — не архив, не JSON
        return None
    return str(meta.get("role") or "") if isinstance(meta, dict) else None


__all__ = ["BUNDLE_MAGIC", "COPY_MAGIC", "HEAD", "META", "SUFFIXES", "bundle_by_content", "bundle_by_name",
           "by_content", "by_name"]
