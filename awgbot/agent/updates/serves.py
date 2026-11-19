"""serves.py — исполнения портов нижних модулей и свои исполнения «соседа в роли нет».

Порты нижних (поверхность — ровно протокол нижнего), строятся над `Api`, который отдала `updates/build.py`
(над чужим объектом — отказ сборки):
- `Releases` — `slots.Releases`: идёт ли ход набора (подключение шлюза и смена ключей ждут); в пути ли команда
  обновления какому-либо шлюзу, в том числе вне хода (довоз I1 линку ждёт); каким выпуском ставить
  шлюз командой подключения (версия агента шлюза в выпуске набора; `kit` — она же версия сервера: набор шлюзу
  годится из поставки сервера; `repo` — настройка репозитория выпусков `updates.repo`, откуда команда берёт
  установщик); `None` — выпуски не проверялись или шлюзов выпуск не трогает;
- `Rider` — `slots.Rider` семейства `upd`: сессия шлюза открылась — команда, которую он мог не получить, снова тем
  же номером (ответ — в эту же сессию), такт набора будится; слово `upd_ack` — итог команды записан, такт
  будится (решения, которым нужны другие шлюзы или сервер, исполняет он); снимок и закрытие сессии набору не нужны.

Свои порты «соседа нет» (роль без пары серверов: шлюз, сервер без второго): `NoHold` — пара не мешает никогда;
`NoRestarts` — паузу ставить некому.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final, Literal, Mapping, Sequence

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots.model import JoinRelease, SlotId, Version
from awgbot.agent.updates.api import Api
from awgbot.agent.updates.model import REPO, Held
from awgbot.agent.updates.ops import Updates
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot


def _own(api: Api) -> Updates:
    if not isinstance(api, Updates):
        raise AssemblyError("updates ports: executor of another assembly")
    return api


class Releases:
    def __init__(self, updates: Api) -> None:
        self._u = _own(updates)

    def running(self) -> bool:
        return self._u.running()

    def in_flight(self) -> bool:
        return self._u._in_flight()

    def for_join(self) -> JoinRelease | None:
        got = self._u._for_join()
        # репозиторий, откуда команда подключения берёт установщик, — настройка репозитория выпусков этого модуля
        return None if got is None else replace(got, repo=str(self._u._c.conf.get(REPO)))


class Rider:
    family: Final[Literal["upd", "quorum", "restore", "u42"]] = "upd"

    def __init__(self, updates: Api) -> None:
        self._u = _own(updates)

    def opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        return self._u._opened(slot, str(version))

    def word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        return self._u._word(slot, msg)

    def snapshot(self, slot: SlotId, snap: Snapshot) -> None:
        return None

    def closed(self, slot: SlotId) -> None:
        return None


class NoHold:
    def held(self) -> Held | None:
        return None


class NoRestarts:
    def ahead(self) -> None:
        return None

    def cancelled(self) -> None:
        return None


__all__ = ["NoHold", "NoRestarts", "Releases", "Rider"]
