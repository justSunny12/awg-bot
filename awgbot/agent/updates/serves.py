"""serves.py — исполнения портов нижних модулей.

Порты нижних (поверхность — ровно протокол нижнего), строятся над `Api`, который отдала `updates/build.py`
(над чужим объектом — отказ сборки):
- `Releases` — `slots.Releases`: идёт ли ход набора (подключение шлюза и смена ключей ждут); посреди ли своей
  команды какой-либо шлюз — шаг, догон, следование или сданный возврат, в том числе вне хода (довоз I1 линку ждёт;
  шлюз без сессии — не дольше `LOST_AFTER_S` от обрыва; после неудавшегося отката набора — до ответа шлюза или
  «🔁 Повторить»); каким выпуском ставить шлюз командой подключения (версия сервера; `kit` — выпуска этой версии
  в сохранённом списке нет (своя сборка или выпуск, удалённый с GitHub): набор шлюзу годится только из поставки
  сервера; `repo` — настройка репозитория выпусков `updates.repo`, откуда команда берёт установщик); `None` —
  выпуски не проверялись;
- `Rider` — `slots.Rider` семейства `upd`: сессия шлюза открылась — команда или сданный возврат, которые он мог не
  получить, и команда, принятая им, но без итога (ответ мог потеряться), — снова тем же номером, сданная фиксация —
  однажды (слово — в эту же сессию; шаг хода, который его больше не ведёт, не повторяется: пропадавшему — сброс без
  слова, не пропадавшего набор ждёт), такт набора будится; слово `upd_ack` — итог команды записан и сказан, такт будится
  (решения, которым нужны другие шлюзы или сервер, исполняет он); сессия закрылась посреди хода или команды шлюза — такт
  будится и отмечает обрыв (без сессии шлюз держит ход и очередь не дольше `LOST_AFTER_S`); снимок набору не нужен.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final, Literal, Mapping, Sequence

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots.model import JoinRelease, SlotId
from awgbot.agent.updates.api import Api
from awgbot.agent.updates.model import REPO
from awgbot.agent.updates.ops import Updates
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import Version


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
    family: Final[Literal["upd"]] = "upd"

    def __init__(self, updates: Api) -> None:
        self._u = _own(updates)

    def opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        return self._u._opened(slot, str(version))

    def word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        return self._u._word(slot, msg)

    def snapshot(self, slot: SlotId, snap: Snapshot) -> None:
        return None

    def closed(self, slot: SlotId) -> None:
        self._u._closed(slot)


__all__ = ["Releases", "Rider"]
