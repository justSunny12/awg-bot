"""_merge.py — шаг слияния восстанавливаемой копии у файлов настроек части агента.

Правило значения — у его объявления (`Setting.restore`), а не перечнем здесь: новый ключ без правила едет
из копии, как решение человека. Файл копии — основа (комментарии и порядок целы); поверх — живые
значения ключей `current` на любой линии и `line` на той же; живого ключа нет — нет и в итоге (действует
умолчание). Файла нет в копии — остаётся живой. Живой файл или файл копии не разбирается — отказ слияния: факты
этого хоста (интерфейс, порт, подсеть) пропали бы из итога, а файл копии поднял бы агента на умолчаниях. Пишет только раскладку результата (`Merging.put`); живой каталог частей — только чтением.
"""
from __future__ import annotations

import io
from typing import Any, Mapping, Sequence

from awgbot.agent.kernel.conf import Table, place
from awgbot.agent.kernel.merging import MergeError, Merging
from awgbot.agent.settings.model import Setting

AGENT_PART = "agent/"
_MISS = object()


def _set(doc: Any, inner: str, value: object) -> None:
    *head, last = inner.split(".")
    cur = doc
    for seg in head:
        if seg not in cur or not isinstance(cur[seg], dict):
            if value is _MISS:
                return
            cur[seg] = {}
        cur = cur[seg]
    if value is _MISS:
        cur.pop(last, None)
    else:
        cur[last] = value


def merged(raw: bytes, decls: Sequence[Setting[object]], live: Mapping[str, object], *, same: bool) -> bytes:
    """Файл копии `raw` с живыми значениями `live` (ключ → значение) поверх по правилам `decls`."""
    from ruamel.yaml import YAML                         # ленивый импорт: нужен только слиянию
    ruamel = YAML()
    ruamel.preserve_quotes = True
    try:
        doc = ruamel.load(raw.decode("utf-8")) or {}
    except Exception as e:                               # noqa: BLE001 — иерархия ошибок ruamel
        raise MergeError(f"файл настроек копии не разбирается: {type(e).__name__}") from None
    if not isinstance(doc, dict):
        raise MergeError("файл настроек копии — не словарь")
    for d in decls:
        if d.restore == "current" or (d.restore == "line" and same):
            _set(doc, place(d)[1], live.get(d.key, _MISS))
    out = io.StringIO()
    ruamel.dump(doc, out)
    return out.getvalue().encode("utf-8")


def step(decls: Mapping[str, Setting[object]], table: Table, m: Merging) -> None:
    files: dict[str, list[Setting[object]]] = {}
    for d in decls.values():
        name = place(d)[0]
        if name.startswith(AGENT_PART):
            files.setdefault(name, []).append(d)
    live = table.files()                                 # один разбор живого каталога на шаг
    broken = table.broken()
    for name, mine in sorted(files.items()):
        raw = m.copy.get(name)
        if raw is not None:
            if name in broken:
                raise MergeError(f"живой файл настроек {name} не разбирается — почини его и повтори")
            m.put(name, merged(raw, mine, live.get(name) or {}, same=m.same))


__all__ = ["merged", "step"]
