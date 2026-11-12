"""Случаи эталонов вызовов скриптов поставки (обвязка — tests/shkit.py): по модулю на
скрипт; каждый случай — ветка скрипта, которая зовёт внешнюю программу."""
from __future__ import annotations

from importlib import import_module

from tests.shkit import Case

MODULES = ("quorum", "host", "link", "pair", "gw", "rsvgw", "resolver", "admindns", "lan")


def all_cases() -> list[Case]:
    out: list[Case] = []
    for m in MODULES:
        out.extend(import_module(f"tests.shcases.{m}").CASES)
    return out
