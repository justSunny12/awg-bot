"""_merge.py — шаги слияния восстанавливаемой копии у интерфейсов сервера.

Та же линия: основа — живая, конфиги интерфейсов живые (роздано устройствам) — шагов нет.

Другая линия, фаза `main`: строки `main` (новый основной с финала переезда, пока настройки его не догнали)
уходят — и копии, и живой базы: основной интерфейс этого хоста называет живая настройка `app.awg.interface`
(она факт этого хоста), и конфиг, и пиры строятся от этого имени. Строку `main` копии фаза читает до снятия
и отдаёт фазе `last`: она и есть основной интерфейс копии.

Другая линия, фаза `last`: конфиг основного интерфейса — конфиг основного интерфейса копии под живым
именем. Основной копии — её строка `main`, а нет строки — настройка `app.awg.interface` файла копии:
копия, снятая между транзакцией финала переезда и записью настроек, по настройке взяла бы конфиг прежнего.
Секция `[Interface]` — как есть (ключ, адрес и параметры, которые знают устройства копии), пиры — записи
результата на основном интерфейсе (`_on_main`: `Wire.main` — запись хранится на основном; копия без строки
`main` — и записи с именем её основного по настройке) ключами из `devices.secret`, ровно по правилу модели службы хоста (ключ, общий ключ, один
адрес `/32`). Интерфейс окна переезда (строка `moving` основы — копии) — так же из конфига копии под
его именем, пиры — записи на нём. Фаза последняя, чтобы таблица устройств была итоговой: не вставшие
записи копии, записи на местах текущих слотов, которые перенос не занял (их снимает шаг слотов), и
пиры, которых сервер не заводил, в файл не идут — пиром становится ровно то, что есть в базе
результата. Конфига копии нет — файл остаётся живым; не UTF-8 — отказ слияния.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Wire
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


def conf(text: str, devices: devices_api.Api, on: Callable[[Wire], bool]) -> str:
    """Конфиг из заголовка `text` и пиров записей, которые выбирает `on`."""
    blocks: list[str] = []
    for w in sorted(devices.wire(), key=lambda x: int(x.device)):
        if not on(w):
            continue
        s = devices.secret(w.device)
        lines = [PEER, f"PublicKey = {s.public_key}"]
        if s.preshared_key:
            lines.append(f"PresharedKey = {s.preshared_key}")
        lines.append(f"AllowedIPs = {s.address}/32")
        blocks.append("\n".join(lines))
    head = header(text)
    return head + "\n" if not blocks else head + "\n\n" + "\n\n".join(blocks) + "\n"


def mains(store: Store, m: Merging) -> str | None:
    """Строки `main` прочь; ответ — имя из строки `main` копии (`None` — строки нет или та же линия)."""
    if m.same:
        return None
    with store.tx():
        row = next((r.name for r in store.rows() if r.role == "main"), None)
        store.mains_drop()
    return row


def _text(name: str, raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise MergeError(f"конфиг {name} копии не в UTF-8") from None


def _copy_main(m: Merging, row: str | None) -> str:
    """Основной интерфейс копии — по её строке `main`, а нет её — по файлу настроек копии; файл копии не
    разбирается — отказ слияния."""
    if row:
        return row
    try:
        return str(value_in(m.copy.get(place(AWG_INTERFACE)[0]), AWG_INTERFACE))
    except ValueError as e:
        raise MergeError(str(e)) from None


def _on_main(m: Merging, live: str, main_row: str | None) -> Callable[[Wire], bool]:
    """Записи копии, стоящие на её основном. Копия со строкой `main` (5.0, снята между транзакцией финала и
    записью настроек) — только записи основного (`Wire.main`): имя прежнего основного копии может совпасть с
    живым, и по имени записи, оставшиеся на прежнем, стали бы пирами живого основного. Без строки — записи
    основного и записи с именем основного копии по её настройке или с живым именем (вид баз 4.2.x; окно копии с
    именем живого основного — уже его конфиг)."""
    if main_row:
        return lambda w: w.main
    names = frozenset({live, _copy_main(m, None)})
    return lambda w: w.main or str(w.iface) in names


def config(devices: devices_api.Api, settings: Conf, store: Store, m: Merging, main_row: str | None = None) -> None:
    if m.same:
        return
    live = str(settings.get(AWG_INTERFACE))
    copy_main = _copy_main(m, main_row)
    source = f"awg/{copy_main}.conf"
    raw = m.copy.get(source)
    if raw is not None:
        m.put(f"awg/{live}.conf", conf(_text(source, raw), devices, _on_main(m, live, main_row)).encode("utf-8"))
    for row in store.rows():
        name = f"awg/{row.name}.conf"
        # окно с именем живого основного — уже его конфиг: основной важнее
        if row.role != "moving" or row.name == live or name not in m.copy:
            continue
        window = row.name
        m.put(name, conf(_text(name, m.copy[name]), devices,
                         lambda w: not w.main and str(w.iface) == window).encode("utf-8"))


class Steps:
    """Шаги слияния модуля: фаза `main` запоминает основной копии по её строке для фазы `last`."""

    def __init__(self, *, devices: devices_api.Api, settings: Conf, store: Store) -> None:
        self._devices: Final = devices
        self._settings: Final = settings
        self._store: Final = store
        self._row: str | None = None

    def main(self, m: Merging) -> None:
        self._row = mains(self._store, m)

    def last(self, m: Merging) -> None:
        config(self._devices, self._settings, self._store, m, self._row)


__all__ = ["Steps", "conf", "config", "header", "mains"]
