"""api.py — договор gw.upd.

Ответ `done` — только после снятия сторожа обновления (`updates.install().guard` ложно; не снялся за окно сторожа —
ответа нет, итог скажет процесс после отката или следующее открытие сессии); та же команда повторно —
текущий ответ; другая команда посреди — `refused{why: busy}`; условия цели — `updates.gate(target)`: условий
«нужен сервер новее» и «нужен шлюз новее» в 5.x нет, версию сервера `gate` не берёт — сверяются линия цели и «не
старше» (команда приходит только в открытой сессии, а её открывает только сервер своей линии). Цель другой линии — `refused{why: line}`; цель старше установленного выпуска — `refused{why:
older}`: обновление идёт только вперёд, назад шлюз возвращается только по слову сервера (`upd_revert` →
`updates.revert(to)`: удержание, прежнее или снимок 5.x — выбирает установщик). Переход ключей линка готов к переключению, в переключении или в поиске
(`gw.rekey.busy()`), установщик занят, идут задания службы хоста или занятость не прочитана — ждём (опрос
`BUSY_POLL_S`), не дольше `BUSY_WAIT_S` от первого «занято» до установки; затем отказ по опросу, на котором срок
вышел: смена ключей — `refused{why: rekey}`, установщик или задания — `refused{why: busy}`, не прочитана —
`failed{why: host}` с кодом и текстом отказа. Служба хоста не ответила на установку (исход не узнан) — ответа нет,
пока факт не узнан: установщик пошёл — итог скажет новый процесс, не пошёл — `failed{why: not_applied}`. Цель несёт другое поколение AmneziaWG —
`refused{why: generation}`: `n` — поколение выпуска, в `Upd` — оба поколения.
Установленная версия (поле `version` ответа, прежняя версия команды, сверка цели) — `updates.installed().version`.

Своих тактов нет: ожидания внутри команды («занят» — опрос `BUSY_POLL_S` до `BUSY_WAIT_S`; пауза перед
установкой `START_DELAY_S`) ведёт долгая задача `gw.upd.run`. Часть канала (`gw/upd/serves.py::Part`): входящие `upd`,
`upd_commit`, `upd_revert`; ответ `upd_ack` — в очередь канала; новый процесс доводит команду в `Part.opened` (метка
отката — `updates.rolled_take()`). Выпускает `evt_gateway_update_failed` (варианты `fleet`, `retry`, `final`),
`evt_gateway_reverted`. `evt_gateway_updated` выпускает шаг старта `updates` в сборке шлюза.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, rule
from awgbot.agent.gw.upd.model import Upd
from awgbot.proto.ops import read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Upd:
        """Команда обновления с сервера: идёт (цель) или не удалась (цель, прежняя версия, причина). Нет команды —
        `idle`. Мгновенная."""


_ALL: Final = frozenset({"state"})
SERVED: Final = {"gateway": _ALL}
