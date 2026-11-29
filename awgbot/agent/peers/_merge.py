"""_merge.py — шаги слияния восстанавливаемой копии у интерфейсов сервера.

Та же линия: основа — живая, конфиги интерфейсов живые (роздано устройствам) — шагов нет.

Другая линия, фаза `main`: строки `main` (новый основной с финала переезда до перезапуска службы) уходят
— и копии, и живой базы: основной интерфейс этого хоста называет живая настройка `app.awg.interface`
(она факт этого хоста), и конфиг, и пиры строятся от этого имени; эти строки снял бы и первый шаг старта.

Другая линия, фаза `last`: конфиг основного интерфейса — конфиг основного интерфейса копии (имя — из
её настроек, `app.awg.interface` файла копии) под живым именем: секция `[Interface]` как есть (ключ,
адрес и параметры, которые знают устройства копии), пиры — записи результата на основном интерфейсе
(без интерфейса, под живым именем или под именем основного копии — записи копии несут её имя) ключами из `devices.secret`, ровно по правилу модели службы хоста (ключ, общий ключ, один
адрес `/32`). Интерфейс окна переезда (строка `moving` основы — копии) — так же из конфига копии под
его именем, пиры — записи на нём. Фаза последняя, чтобы таблица устройств была итоговой: не вставшие
записи копии, записи на местах текущих слотов, которые перенос не занял (их снимает шаг слотов), и
пиры, которых сервер не заводил, в файл не идут — пиром становится ровно то, что есть в базе
результата. Конфига копии нет — файл остаётся живым; не UTF-8 — отказ слияния.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.devices import api as devices_api
from awgbot.agent.kernel.conf import Conf, place, value_in
from awgbot.agent.kernel.merging import MergeError, Merging
from awgbot.agent.peers.model import AWG_INTERFACE
from awgbot.agent.peers.store import Store

PEER: Final = "[Peer]"


def header(text: str) -> str:
    """Конфиг до первого блока пира — секция `[Interface]` как записана."""
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip() == PEER), len(lines))
    return "\n".join(lines[:first]).rstrip()


def conf(text: str, devices: devices_api.Api, on: frozenset[str]) -> str:
    """Конфиг из заголовка `text` и пиров записей на интерфейсах `on` (основному — и записи без
    интерфейса: они стоят на основном)."""
    blocks: list[str] = []
    for w in sorted(devices.wire(), key=lambda x: int(x.device)):
        if str(w.iface) not in on:
            continue
        s = devices.secret(w.device)
        lines = [PEER, f"PublicKey = {s.public_key}"]
        if s.preshared_key:
            lines.append(f"PresharedKey = {s.preshared_key}")
        lines.append(f"AllowedIPs = {s.address}/32")
        blocks.append("\n".join(lines))
    head = header(text)
    return head + "\n" if not blocks else head + "\n\n" + "\n\n".join(blocks) + "\n"


def mains(store: Store, m: Merging) -> None:
    if m.same:
        return
    with store.tx():
        store.mains_drop()


def _text(name: str, raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise MergeError(f"конфиг {name} копии не в UTF-8") from None


def _copy_main(m: Merging) -> str:
    """Основной интерфейс копии — по её файлу настроек; файл копии не разбирается — отказ слияния."""
    try:
        return str(value_in(m.copy.get(place(AWG_INTERFACE)[0]), AWG_INTERFACE))
    except ValueError as e:
        raise MergeError(str(e)) from None


def config(devices: devices_api.Api, settings: Conf, store: Store, m: Merging) -> None:
    if m.same:
        return
    live = str(settings.get(AWG_INTERFACE))
    copy_main = _copy_main(m)
    source = f"awg/{copy_main}.conf"
    raw = m.copy.get(source)
    if raw is not None:
        on = frozenset({live, "", copy_main})
        m.put(f"awg/{live}.conf", conf(_text(source, raw), devices, on).encode("utf-8"))
    for row in store.rows():
        name = f"awg/{row.name}.conf"
        # окно с именем живого основного — уже его конфиг: основной важнее
        if row.role != "moving" or row.name == live or name not in m.copy:
            continue
        m.put(name, conf(_text(name, m.copy[name]), devices, frozenset({row.name})).encode("utf-8"))


__all__ = ["conf", "config", "header", "mains"]
