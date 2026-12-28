"""Данные кнопок — те же строки, что у выпущенного бота.

Кнопки под сообщениями прежней сборки остаются в чатах после обновления: их данные
разбираются своим классом и упаковываются обратно байт в байт. Снимок строк —
`fixtures/callbacks-420.txt` (цели кнопок эталонов экранов тега, без классов резерва). Кнопки мастера назначения
шлюза (`gwm:`) своего класса не имеют: их нажатие — устаревшее (`gateways/test_join.py`).
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
from aiogram.filters.callback_data import CallbackData

from awgbot.bot import callbacks

FIXTURE = Path(__file__).parent / "fixtures" / "callbacks-420.txt"

# класс → (префикс, разделитель, поля по порядку) — схема выпущенного бота
SCHEMA: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "Menu": ("m", ":", ("action",)),
    "CancelCB": ("x", ":", ("kind", "ref")),
    "PresetCB": ("ps", ":", ("kind", "ref", "val")),
    "NoteCB": ("nt", ":", ("kind", "ref")),
    "ClientCB": ("c", ":", ("action", "client_id")),
    "DeviceCB": ("d", ":", ("action", "device_id")),
    "PeriodCB": ("p", ":", ("kind", "ctx", "ref", "keep")),
    "GraceCB": ("gc", ":", ("action", "ref")),
    "HideCB": ("hd", ":", ()),
    "UpdateCB": ("upd", ":", ("action", "tag")),
    "PauseCB": ("pz", ":", ("action", "ref", "days")),
    "BlockCB": ("bl", ":", ("target", "action", "ref", "kind", "days")),
    "ReassignCB": ("ra", ":", ("device_id", "client_id", "stage")),
    "HelpCB": ("h", ":", ("platform",)),
    "DelDeviceCB": ("dd", ":", ("device_id", "stage")),
    "GuideCB": ("g", ":", ("guide", "step", "dev", "kind")),
    "AdminSelfCB": ("as", ":", ("action",)),
    "FriendCB": ("fr", ":", ("action", "device_id")),
    "SetCB": ("set", ":", ("sec", "act", "key", "val")),
    "RoutingCB": ("rt", ":", ("action", "ref", "idx", "tag")),
    "BroadcastCB": ("bc", ":", ("action", "ref")),
    "GwJoinCB": ("gwj", ":", ("action", "slot", "jid")),
    "GwSlotCB": ("gws", ":", ("action", "slot", "val")),
    "PageCB": ("pg", "|", ("screen", "ref", "page", "back")),
    "ListCB": ("ls", ":", ("kind", "ref", "key", "new")),
}
# классы, которых в выпущенном боте не было: на его эталонах их кнопок нет
ADDED: dict[str, tuple[str, str, tuple[str, ...]]] = {"HideKeepCB": ("hdk", ":", ()),
                                                     "GoCB": ("go", ":", ("to",)),
                                                     "RemarksCB": ("rmk", ":", ("slot", "mark")),
                                                     "GwFormerCB": ("gwf", ":", ("action", "device", "slot", "sign"))}


def _classes() -> dict[str, type[CallbackData]]:
    return {name: cls for name, cls in vars(callbacks).items()
            if inspect.isclass(cls) and issubclass(cls, CallbackData) and cls is not CallbackData}


def _lines() -> list[str]:
    return [ln for ln in FIXTURE.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith(("#", "gw:", "gwm:"))]


def _by_prefix() -> dict[str, type[CallbackData]]:
    return {cls.__prefix__: cls for cls in _classes().values()}


def test_the_classes_are_those_of_the_release_without_the_reserve():
    assert set(_classes()) == set(SCHEMA) | set(ADDED)
    for name, cls in _classes().items():
        prefix, sep, fields = {**SCHEMA, **ADDED}[name]
        assert (cls.__prefix__, cls.__separator__, tuple(cls.model_fields)) == (prefix, sep, fields), name
    assert not {"rsv", "pa", "gwm"} & set(_by_prefix())


def test_prefixes_are_unique():
    prefixes = [cls.__prefix__ for cls in _classes().values()]
    assert len(prefixes) == len(set(prefixes))


def test_the_snapshot_is_not_empty_and_has_no_reserve_lines():
    lines = _lines()
    assert len(lines) > 650 and len(lines) == len(set(lines))
    assert not [ln for ln in lines if ln.startswith(("rsv:", "pa:"))]
    # каждый класс, чьи кнопки есть на эталонах, представлен в снимке
    seen = {re.split(r"[:|]", ln, maxsplit=1)[0] for ln in lines}
    assert seen == set(_by_prefix()) - {"ls"} - {prefix for prefix, *_ in ADDED.values()}


def test_every_button_of_the_release_parses_and_packs_back_byte_for_byte():
    table = _by_prefix()
    bad = []
    for line in _lines():
        cls = table[re.split(r"[:|]", line, maxsplit=1)[0]]
        packed = cls.unpack(line).pack()
        if packed != line:
            bad.append((line, packed))
    assert bad == []


@pytest.mark.parametrize("old", ["upd:menu", "upd:install", "upd:mute"])
def test_an_update_button_without_a_tag_parses_and_keeps_its_form(old):
    cb = callbacks.UpdateCB.unpack(old)
    assert (cb.action, cb.tag) == (old.split(":")[1], "")
    assert cb.pack() == old


def test_an_update_button_with_a_tag_keeps_the_tag():
    cb = callbacks.UpdateCB(action="go", tag="v5.0.0")
    assert cb.pack() == "upd:go:v5.0.0"
    assert callbacks.UpdateCB.unpack(cb.pack()) == cb


def test_the_page_button_carries_a_packed_button_behind_its_own_separator():
    back = callbacks.ClientCB(action="open", client_id=7).pack()
    cb = callbacks.PageCB(screen="devices", ref=7, page=2, back=back)
    assert cb.pack() == f"pg|devices|7|2|{back}"
    assert callbacks.PageCB.unpack(cb.pack()).back == back


@pytest.mark.parametrize("make", [
    lambda: callbacks.SetCB(sec="rt", key="a:b"),
    lambda: callbacks.PageCB(screen="a|b"),
    lambda: callbacks.RoutingCB(action="del", tag="x:y"),
])
def test_a_separator_inside_a_value_refuses_to_pack(make):
    with pytest.raises(ValueError):
        make().pack()


def test_data_longer_than_64_bytes_refuses_to_pack():
    fits = callbacks.SetCB(sec="s", act="do", key="k" * (64 - len("set:s:do::")))
    assert len(fits.pack().encode()) == 64
    with pytest.raises(ValueError):
        callbacks.SetCB(sec="s", act="do", key="k" * (65 - len("set:s:do::"))).pack()
    with pytest.raises(ValueError):
        callbacks.SetCB(sec="settings", val="é" * 30).pack()
