"""Образцы модуля settings: ключей нет в файлах — каждое место показа ставит своё умолчание."""
from __future__ import annotations

from awgbot.agent.settings import model as m


def _get(keys):
    return [m.Value(key=k, kind="absent", text="") for k in keys]


def _set(key, value):
    return m.Value(key=key, kind="str", text=value)


SAMPLES = {
    "get": _get,
    "set": _set,
}
