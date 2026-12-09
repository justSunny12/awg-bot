"""api.py — договор gw.cfg.

Своего расписания нет: `tick` зовёт такт монитора после своей транзакции (верхний — нижнего; порядок «после такта
монитора» прежний). Часть канала (`gw/cfg/serves.py::Part`): входящее `cfg` — проверить, применить, поставить
`cfg_ack` в очередь канала; поле `hello` нет. Вопросы разделов `uplink`, `admin`, `mail` — порт `gw.ask.Asker`
(`gw/cfg/serves.py`). Раздел `bot`: токен — `channels.telegram.probe` и `adapter_lay` (без ожидания
слова бота: мессенджер не ответил — раздел применён, итог скажет бот); агент не
перезапускается; `retry` у раздела нет; мессенджер отверг положенный токен — тот же отпечаток раздела отвечается
`bot_refused` без новой постановки. Раздел `admin`: смена аккаунтов администратора — только ответом человека
на самом шлюзе (вопрос `admin`: чат бота шлюза или `awg-bot ask` на шлюзе), молча — никогда (и когда привязок
Telegram у администратора ещё нет); принятый ответ — `identity.admin_put(привязки описателя)`: привязки Telegram
администратора заменяются все (их узнаёт бот шлюза), `cli:root` остаётся; привязка у другого участника —
`failed{bound_elsewhere}`, вопрос остаётся. Пока вопрос висит, раздел уходит серверу в `cfg_ack.wait` (по нему сервер
показывает «ждёт решения на шлюзе»).

Временные отказы. Транзакция env + link не встала по временной причине (юнит ещё применяет, обвязка занята, служба
хоста не ответила) — в ответе только этот отказ (`failed{env: busy | host}`) и `retry`, без события и без остальных
разделов; отказ по существу — `failed` по `env` и по `link` (если прислан) без `retry`; откат после него не вернул
прежнее (`gw.host.Applied.back`) — разделы, где на шлюзе осталось новое, ещё и в `cfg_ack.unreverted`, пояснение
итога — `env_unreverted` (вместо `env_failed`). Итог env + link, оставшийся за долгом перевыставления обвязки
(отказ перевыставления при пустом `changed` или `retry{still_applying}`), — памятка «ответ ждёт долга» в записи
документа: долг снят (`gw.host.owed()`) — такт досказывает серверу `cfg_ack{applied: [env] (+ link)}` и итог
событием (после отказа — пояснение `env_settled`); слово `cfg` с другим отпечатком памятку снимает первым действием.
Ключи признания аплинка при
занятой обвязке — `failed{uplink: busy}` с `retry`, вопроса нет. Аплинк, который документ ставит молча (первый
аплинк шлюза, подключённого командой, или аварийно), не встал — в том числе обвязка занята или откат отложен, —
раздел ждёт как вопрос: пояснение итога (`uplink_busy`, `uplink_refused`, `uplink_reverted`, `uplink_revert_failed`,
`uplink_revert_pending`), вопрос задаётся заново, серверу — `wait`. «Применить» человека не встало по существу —
вопрос снят, серверу — `failed` (прежний аплинк не вернулся — и `unreverted: [uplink]`), итог — отказом операции
(события нет); откат отложен — вопрос остаётся, серверу ничего, человеку — тот же отказ; обвязка занята — вопрос
остаётся, `busy{why: applying}`.

Модуль объявляет ядру (`gw/cfg/build.py` → `Built`): действие после доставки `gw.cfg.token_note_shown` (событие
`evt_gateway_bot_token_switched` показано новым ботом: отметка прочь и `gw.ask.announce(again=True)`). Выпускает
`evt_gateway_cfg_applied`, `evt_gateway_cfg_rejected`, `evt_gateway_bot_token_switched`,
`evt_gateway_uplink_apply_failed`, `evt_gateway_uplink_emergency_applied`, `evt_gateway_uplink_rolled_back`,
`evt_gateway_uplink_rollback_failed`. В `evt_gateway_cfg_applied.sections` — сменившиеся разделы по порядку документа,
а вместо раздела `env` — сменившиеся строки юнита обвязки строчными именами ключей (`client_subnet`, `admin_ips`,
`lan_mode`, `lan_subnets`, `resolver`, `peer_lan_nets`, `link_channel_port`).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.cfg.model import Asked, Document
from awgbot.agent.gw.host.model import Env, Plumbing
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.snapshot import CfgPrints
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def document(self) -> Document:
        """Последний применённый документ и состояние его разделов. Мгновенная."""

    @read
    @internal
    def prints(self, env: Env | None, plumbing: Plumbing) -> CfgPrints:
        """Поле `cfg` снимка: поколение и отпечатки разделов по стоящему, только из локального, без чтений службы
        хоста: строки юнита (раздел `env`) даёт вызывающий — `None`, если они не прочитаны; отпечатки конфигов линка и
        аплинка — из фактов последнего такта `gw.host`, прочитанных вызывающим для того же снимка (`plumbing`:
        `.link_print`, `.uplink_print`; одно чтение базы на сборку). Раздел, который не прочитался, не называется —
        «не знаю», а не «нет». Зовёт `gw.mon`. Мгновенная."""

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
        """После такта монитора: прерванную или отложенную транзакцию аплинка — назад (`gw.host.uplink_recover`),
        первым шагом; затем вопросы, потерявшие смысл после ручной правки, — снять (пока журнал отката аплинка стоит,
        `gw.host.uplink_pending()`, вопрос об аплинке со стоящим не сравнивается); вопрос об аплинке висит, а аплинк мёртв `UPLINK_DEAD_S` и
        присланный конфиг сервер назвал конфигом этого шлюза — применить аварийно (не чаще `EMERGENCY_GAP_S`), ответ
        серверу — в очередь. Окно «аплинк мёртв» (по `gw.host.uplink()` последнего такта) отсчитывается на каждом
        такте, и пока вопроса нет: документ, пришедший после `UPLINK_DEAD_S` наблюдаемой тишины, ставит конфиг этого
        шлюза аварийно сразу. Обвязка занята — молча, попытка — следующим тактом. Положенный токен бота принят
        (`channels.telegram.adapter()`: итога больше не ждёт, мессенджер не отказал) — событие о новом боте
        (`evt_gateway_bot_token_switched`), если раздел его обещал. Памятка «ответ ждёт долга» есть, а долг снят
        (`gw.host.owed()`; не узнан — ждать) — досказ серверу и итог событием; документ в это время применяется —
        следующим тактом. Итоги — событиями. Хост."""


_ALL: Final = frozenset({"document", "prints", "declined", "declined_put", "tick"})
SERVED: Final = {"gateway": _ALL}
