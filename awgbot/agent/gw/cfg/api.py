"""api.py — договор gw.cfg.

Своего расписания нет: `tick` зовёт такт монитора после своей транзакции (верхний — нижнего; порядок «после такта
монитора» прежний). Часть канала (`gw/cfg/serves.py::Part`): входящее `cfg` — проверить, применить, поставить
`cfg_ack` в очередь канала; поле `hello` нет. Вопросы разделов `uplink`, `admin`, `mail` — порт `gw.ask.Asker`
(`gw/cfg/serves.py`). Раздел `bot`: токен — `channels.telegram.probe` и `adapter_put`, «без бота» —
`adapter_off`; агент не перезапускается. Раздел `admin`: смена аккаунтов администратора — только ответом человека
на самом шлюзе (вопрос `admin`: чат бота шлюза или `awg-bot ask` на шлюзе), молча — никогда (и когда привязок
Telegram у администратора ещё нет); принятый ответ — `identity.admin_put(привязки описателя)`: привязки Telegram
администратора заменяются все (их узнаёт бот шлюза), `cli:root` остаётся; привязка у другого участника —
`failed{bound_elsewhere}`, вопрос остаётся. Пока вопрос висит, раздел уходит серверу в `cfg_ack.wait` (по нему сервер
показывает «ждёт решения на шлюзе»).

Модуль объявляет ядру (`gw/cfg/build.py` → `Built`): действие после доставки `gw.cfg.token_note_shown` (событие
`evt_gateway_bot_token_switched` показано новым ботом: отметка прочь и `gw.ask.announce(again=True)`). Выпускает
`evt_gateway_cfg_applied`, `evt_gateway_cfg_rejected`, `evt_gateway_bot_token_switched`,
`evt_gateway_uplink_apply_failed`, `evt_gateway_uplink_emergency_applied`, `evt_gateway_uplink_rolled_back`,
`evt_gateway_uplink_rollback_failed`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.cfg.model import Asked, Document
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.snapshot import CfgPrints
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def document(self) -> Document:
        """Последний применённый документ и состояние его разделов. Мгновенная."""

    @read(time="script")
    @internal
    def prints(self) -> CfgPrints:
        """Поле `cfg` снимка: поколение и отпечатки разделов по стоящему, только из локального. Зовёт `gw.mon`. Хост."""

    @read
    @internal
    def declined(self, section: Asked) -> Print:
        """Отпечаток серверного значения раздела, от которого человек отказался («оставить своё»); пусто — не
        отказывался. Зовёт `gw.keep`. Мгновенная."""

    @act
    @internal
    def declined_put(self, section: Asked, server_print: Print) -> None:
        """Записать памятку «оставить своё» (копия настроек вернула свою почту вместе с памяткой). Зовёт `gw.keep`."""

    @act(time="script")
    @internal
    def tick(self) -> None:
        """После такта монитора: вопросы, потерявшие смысл после ручной правки, — снять; прерванную транзакцию
        аплинка — назад (`gw.host.uplink_recover`); вопрос об аплинке висит, а аплинк мёртв `UPLINK_DEAD_S` и
        присланный конфиг сервер назвал конфигом этого шлюза — применить аварийно (не чаще `EMERGENCY_GAP_S`), ответ
        серверу — в очередь. Итоги — событиями. Хост."""


_ALL: Final = frozenset({"document", "prints", "declined", "declined_put", "tick"})
SERVED: Final = {"gateway": _ALL}
