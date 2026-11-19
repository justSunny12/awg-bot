"""api.py — договор gw.rekey и порт `JoinSide` (сессия сопряжения; исполняет `gw/join/serves.py`).

Модуль объявляет ядру (`gw/rekey/build.py` → `Built`): такт `gw.rekey.step` (`Every(TICK_S)`; когда перехода нет —
одно чтение состояния). Вопрос раздела `link` и ответ на него — порт `gw.ask.Asker` (`gw/rekey/serves.py`). Часть
канала (`gw/rekey/serves.py::Part`): входящие `link_next`, `link_go`, `link_cancel`; исходящие `link_ack` (причина —
`wire.gwchan.reasons.RekeyWhy`), `link_done`; фиксация — в `Part.opened` (первое подписанное слово сервера в новой
сессии). Конфиг перехода встал — `gw.channel.reconnect()`: сессия на прежних ключах закрывается, новая — сразу.
Очередь ответов прошлому серверу модуль не трогает: её снимает новая команда подключения (`gw.join.begin`).
Выпускает `evt_gateway_link_keys_superseded`, `_withdrawn` (`cancelled`, `expired`), `_failed`, `_switched` — с ключом
обновляемого сообщения `q:link` (бот правит сообщение приглашения).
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
        """Идущий переход ключей; не идёт — `None`. Переход после кода сопряжения, закреплённый на новых ключах, —
        фаза `fixed` (момент фиксации — `since`): по ней `gw.join` ставит полную обвязку. Мгновенная."""

    @read
    @internal
    def busy(self) -> bool:
        """Переход готов к переключению, в переключении или в поиске (`ready`, `switched`, `back`): обновляться
        сейчас нельзя — `link_go` может прийти посреди установки. Зовут `gw.upd` (ждёт, затем отказ `busy`),
        `gw.join` (строка журнала: новое подключение смену прошлого вытесняет). Мгновенная."""

    @act(time="script")
    @internal
    def step(self) -> None:
        """Тело такта: срок переключения (нет ответа сервера `SWITCH_S` — назад на прежние), поиск рабочего конфига
        (рукопожатие линка живьём — `gw.host.link_peer()` — не чаще `DEAD_STEP_S`; линк мёртв по `LinkPeer.alive`
        — порогом `gw.host`, тем же, что у монитора, — двумя замерами подряд; «не узнать» — замера нет), сроки
        вопроса (`ASKED_KEEP_S`), метки отказа (`DECLINED_KEEP_S`) и записи закреплённого перехода
        (`FIXED_KEEP_S`). Замок перехода занят — шаг пропускается. Итоги — событиями. Хост."""


_ALL: Final = frozenset({"state", "busy", "step"})
SERVED: Final = {"gateway": _ALL}
