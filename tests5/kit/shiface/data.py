"""Данные сверки (`tests5/fixtures/sh_iface.toml`) и значения, которые данные называют
ссылкой `модуль:имя` на код продукта."""
from __future__ import annotations

import importlib
import tomllib
import typing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "tests5" / "fixtures" / "sh_iface.toml"


def load() -> dict[str, typing.Any]:
    with DATA.open("rb") as f:
        return tomllib.load(f)


def literal_of(ref: str) -> set[str]:
    """`модуль:Имя` (псевдоним `Literal`) или `модуль:Класс.метод:параметр`
    (его аннотация) → значения."""
    parts = ref.split(":")
    mod = importlib.import_module(parts[0])
    obj: typing.Any = mod
    for attr in parts[1].split("."):
        obj = getattr(obj, attr)
    if len(parts) == 3:
        obj = typing.get_type_hints(obj)[parts[2]]
    args = typing.get_args(obj)
    assert args and all(isinstance(a, str) for a in args), ref
    return set(args)


def names_of(ref: str) -> set[str]:
    """`модуль:ИМЯ` — перечень ключей (кортеж, множество, словарь) → имена."""
    mod_name, attr = ref.split(":")
    got = getattr(importlib.import_module(mod_name), attr)
    return {str(k) for k in got}
