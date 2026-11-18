"""nftjson.py — чтение таблиц nftables ответом `nft -j`: общее у частей модуля fw."""
from __future__ import annotations

import json
from typing import Any, Final, Sequence

from awgbot.core.os.host import Host
from awgbot.proto.errors import ApiError

ABSENT: Final = 1                       # код nft «таблицы, набора или цепочки нет» (и любой его отказ по существу)


def output_failed() -> ApiError:
    """Ответ nft не по форме: `failed{why: output, program: nft}` — «не узнать», а не «нет»."""
    return ApiError("failed", {"why": "output", "program": "nft"})


def listing(host: Host, args: Sequence[str], timeout: float) -> list[Any] | None:
    """`nft -j <args>`: объекты ответа списком; код 1 — таблицы, набора или цепочки нет (`None`).
    Ответ не JSON — `failed{why: output}`; прочие отказы программы — общей формой хоста."""
    done = host.run(["nft", "-j", *args], timeout=timeout, ok=(0, ABSENT))
    if done.code != 0:
        return None
    try:
        doc = json.loads(done.out or "{}")
    except ValueError:
        raise output_failed() from None
    items = doc.get("nftables") if isinstance(doc, dict) else None
    return items if isinstance(items, list) else []


def elem_str(el: Any) -> str:
    """Элемент набора из ответа nft → строка: адрес, «адрес/длина», имя, порт."""
    if isinstance(el, str):
        return el
    if isinstance(el, int) and not isinstance(el, bool):
        return str(el)
    if isinstance(el, dict):
        if isinstance(el.get("prefix"), dict):
            return f"{el['prefix'].get('addr')}/{el['prefix'].get('len')}"
        if "elem" in el:
            inner = el["elem"]
            return elem_str(inner.get("val") if isinstance(inner, dict) else inner)
        if "val" in el:
            return elem_str(el["val"])
    return ""


def sets_of(doc: list[Any]) -> list[dict[str, Any]]:
    """Наборы из ответа `nft -j list …`."""
    return [x["set"] for x in doc if isinstance(x, dict) and isinstance(x.get("set"), dict)]


__all__ = ["ABSENT", "output_failed", "listing", "elem_str", "sets_of"]
