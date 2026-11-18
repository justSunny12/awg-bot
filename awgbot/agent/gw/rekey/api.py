"""api.py — договор gw.rekey и порт `JoinSide` (сессия сопряжения; исполняет `gw/join/serves.py`).

Модуль объявляет ядру (`gw/rekey/build.py` → `Built`): такт `gw.rekey.step` (`Every(TICK_S)`; когда перехода нет —
одно чтение состояния). Вопрос раздела `link` и ответ на него — порт `gw.ask.Asker` (`gw/rekey/serves.py`). Часть
канала (`gw/rekey/serves.py::Part`): входящие `link_next`, `link_go`, `link_cancel`; исходящие `link_ack` (причина —
`wire.gwchan.reasons.RekeyWhy`), `link_done`; фиксация — в `Part.opened` (первое подписанное слово сервера в новой
сессии). Выпускает `evt_gateway_link_keys_superseded`, `_withdrawn` (`cancelled`, `expired`), `_failed`,
`_switched` — с ключом обновляемого сообщения `q:link` (бот правит сообщение приглашения).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.rekey.model import Box, Rekey
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.proto.ops import act, read


class JoinSide(Protocol):
    """Сессия сопряжения. Порт: расшифрованный конфиг нужен приёму приглашения сразу. «Линк на постоянных ключах
    закреплён» порту не сообщается — такт `gw.join.finish` будится коммитом `gw.rekey`."""

    def open(self, box: Box) -> LinkConf | None:
        """Конфиг новых ключей из ящика под ключом сопряжения; не расшифровался или ключа нет — `None`."""


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Rekey | None:
        """Идущий переход ключей; не идёт — `None`. Мгновенная."""

    @read
    @internal
    def busy(self) -> bool:
        """Переход в переключении или поиске (`switched`, `back`): обновляться и подключаться заново сейчас нельзя.
        Зовут `gw.upd`, `gw.join`. Мгновенная."""

    @act(time="script")
    @internal
    def step(self) -> None:
        """Тело такта: срок переключения (нет ответа сервера `SWITCH_S` — назад на прежние), поиск рабочего конфига
        (линк мёртв — тем же признаком, что у монитора, двумя замерами подряд), срок запроса. Замок перехода занят —
        шаг пропускается. Итоги — событиями. Хост."""


_ALL: Final = frozenset({"state", "busy", "step"})
SERVED: Final = {"gateway": _ALL}
