"""api.py — договор gw.keep.

Модуль объявляет ядру (`gw/keep/build.py` → `Built`): такт `gw.keep.sync` (`OnDemand`, `wake=("health", "notify.mail",
"gw.cfg")` — правка настройки владельца, ящика или памятки уходит серверу без ожидания такта монитора; правка
SSH-доступа уходит серверу шагом `keep.tick` после такта монитора; тело — `tick`). Кроме того `tick` зовёт такт монитора после своей транзакции (счёт месяца линка и
перевыставление обвязки для SSH-доступа из копии — по нему, коммит `gw.host` такт не будит), а реакция
`gw.mon` на свои ключи с `keep` — тоже `tick` (монитор выше: разбудить его такт `wake` не может). Шаг старта
`gw.keep.base`: отметка первого запуска есть (`gw.join.first_start`), мерила чистоты установки нет — мерило по
стоящему блоку (`hello.keep_fresh` — блок тот, что при первом запуске; правка человека до первой сессии делает
установку не «чистой»). Вопросы
`keep_dev`, `keep_same` — порт `gw.ask.Asker` (`gw/keep/serves.py`); новая команда подключения снимает их
портом `gw.join.Past`. Часть канала (`gw/keep/serves.py::Part`):
исходящее `keep`, входящие `keep_ok`, `keep_none`, `keep_back`, поля `hello.keep_hash`, `keep_new`, `keep_fresh`.
Выпускает `evt_backup_gateway_settings_returned`, `evt_backup_gateway_settings_not_returned`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.keep.model import Kept
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Kept:
        """Состояние копии настроек. Мгновенная."""

    @act(time="script")
    @internal
    def tick(self) -> None:
        """Настройки разошлись с подтверждёнными (в том числе правкой мимо чата) или вырос счёт линка и прошло
        ≈ `TRAFFIC_EVERY_S` — блок серверу (только после ответа сервера на `hello` в этой сессии и не пока висит
        вопрос); файервол из копии ждал перевыставления обвязки — перевыставить (`gw.host.reassert("keep_fw")`). Хост."""


_ALL: Final = frozenset({"state", "tick"})
SERVED: Final = {"gateway": _ALL}
