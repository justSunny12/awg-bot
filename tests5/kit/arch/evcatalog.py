"""Каталог событий `awgbot/proto/events.toml` текстом — без загрузчика продукта: поля событий по
вариантам, тип без пометок, поле причины по имени; подложенный каталог для проб сторожей."""
from __future__ import annotations

import functools
import tomllib
from typing import Mapping

from .paths import PKG

EVENTS = PKG / "proto" / "events.toml"
SYSTEM_TEXT_TYPE = "os_text"                            # тип поля «текст ошибки системы»: в каталоге его пока нет
CODE_TYPE = "reason_code"

Catalog = Mapping[str, Mapping[str, Mapping[str, str]]]  # событие → вариант ("" — общие поля) → поле → тип

_REASON_NAMES = frozenset({"reason", "error", "why", "cause", "detail", "err", "failure"})
_REASON_ENDS = ("_reason", "_error", "_why", "_cause", "_detail")


def catalog_of(text: str) -> Catalog:
    """Поля событий из текста каталога."""
    out: dict[str, dict[str, Mapping[str, str]]] = {}
    for kind, body in tomllib.loads(text).items():
        if not isinstance(body, dict):
            continue
        out[kind] = {"": dict(body.get("fields", {}))}
        for variant, over in (body.get("variant") or {}).items():
            if isinstance(over, dict) and over.get("fields"):
                out[kind][variant] = dict(over["fields"])
    return out


@functools.lru_cache(maxsize=1)
def product_catalog() -> Catalog:
    return catalog_of(EVENTS.read_text(encoding="utf-8"))


def base_type(kind: str) -> str:
    """Тип без `?` и без `list<…>`."""
    kind = kind.removesuffix("?")
    return kind[5:-1] if kind.startswith("list<") and kind.endswith(">") else kind


def names_a_reason(name: str) -> bool:
    return name in _REASON_NAMES or name.endswith(_REASON_ENDS)


def catalog_fields(catalog: Catalog) -> list[tuple[str, str, str]]:
    """(событие[.вариант], поле, тип) каждого поля каталога."""
    return [(f"{kind}.{variant}" if variant else kind, name, typ)
            for kind, variants in catalog.items() for variant, fields in variants.items()
            for name, typ in fields.items()]


# подложенный каталог: причина строкой и кодом, разметка, текст ошибки системы
SAMPLE = """
[evt_gateway_apply_failed]
variants = ["refused", "crashed"]
[evt_gateway_apply_failed.fields]
slot = "slot"
reason = "str"
back_why = "str?"
note = "str"
[evt_gateway_apply_failed.variant.crashed]
fields = { error = "list<str>", cause = "reason_code" }

[evt_gateway_apply_done]
[evt_gateway_apply_done.fields]
reason = "reason_code?"
skipped = "list<reason_code>"
rows = "list<marked>"
label = "marked?"

[evt_gateway_script_failed]
[evt_gateway_script_failed.fields]
reason = "reason_code"
detail = "%s"
tail = "%s?"
""" % (SYSTEM_TEXT_TYPE, SYSTEM_TEXT_TYPE)
