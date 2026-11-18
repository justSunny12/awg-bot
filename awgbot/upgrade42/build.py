"""build.py — сборка частей пакета в роли агента; зовёт только блок `agent/roles.py::upgrade42()`.

Аргументы — по правилу сборки: основание, договоры нижних. Пакет выше всех модулей роли,
своих портов у него нет; стороны хоста нет (процессов и операций службы хоста агентская часть пакета не зовёт).

Что объявляет `Built` (имя `roles.UPGRADE42` = «upgrade42», `contract` = `api.Api`):
- сервер — такт `upgrade42.hod` (`Every(30)`, `run` возвращает ближайший срок хода; `jitter = 0`: слова по
  своему линку, не наружу; сдвиг ± 40 % у повтора `u42_wait` считает сам ход), долгая задача
  `upgrade42.speaker` (сессии прежней формы, взятые `ForeignHello.take`), шаг старта `upgrade42.open`
  (`after_listen = True`: журнал хода, событие отменённого приглашения, продолжение фазы), действия
  `upgrade42.back_told`, `upgrade42.erased_told` (`acks`), отметка `upgrade42.invite_told` (`once`);
- шлюз — такт `upgrade42.lease` (`Every(30)`: самоподтверждение, ответ сторожа на проверку снимка, перенос
  ответа в сессию), шаг старта `upgrade42.open` (журнал шлюза; `waiting` после загрузки — ничего не решает:
  срок держит сторож).
Таблиц базы и ключей состояния у пакета нет (журналы — файлы, `journal.py`), настроек нет.
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.channels.telegram.api import Api as TelegramApi
from awgbot.agent.gw.channel.api import Api as ChannelApi
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.slots.api import Api as SlotsApi
from awgbot.agent.updates.api import Api as UpdatesApi
from awgbot.upgrade42.api import Api
from awgbot.upgrade42.serves import ForeignHello, ForeignServer, ForeignUpdate, Part, Rider


@dataclass(frozen=True)
class ServerParts:
    built: Built[Api]
    hello: ForeignHello              # → `slots.ForeignHello`
    update: ForeignUpdate            # → `slots.ForeignUpdate`
    rider: Rider                     # → перечень `slots.Rider` (семейство `u42`)


@dataclass(frozen=True)
class GatewayParts:
    built: Built[Api]
    part: Part                       # → перечень `gw.channel.Part`, последней
    foreign: ForeignServer           # → `gw.channel.ForeignServer`


def server(base: Base, *, slots: SlotsApi, updates: UpdatesApi, telegram: TelegramApi) -> ServerParts:
    """Чтения и действия соседей, которые зовёт ход: `slots.list`, `slots.get`, `slots.channel`,
    `slots.channels`, `slots.channel_alive`, `slots.say` (слова `u42_*`); `updates.installed` (digest архива
    5.0.0 для `upd`, «сервер из выпуска»); `telegram.adapter` («жив»: бот назвал себя — `number > 0`; адаптер
    выключен — «жив» по шагу старта). Других вызовов нет."""
    ...


def gateway(base: Base, *, channel: ChannelApi) -> GatewayParts:
    """Шлюз: `channel.send` (слово `u42_state`), `channel.state` (сессия формы 5.x открыта и с какого момента — для
    самоподтверждения). Других вызовов нет."""
    ...


__all__ = ["GatewayParts", "ServerParts", "gateway", "server"]
