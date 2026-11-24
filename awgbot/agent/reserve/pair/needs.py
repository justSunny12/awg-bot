"""needs.py — что подпакет пары берёт у соседей (доли их договоров) и узкие протоколы там, где у владельца нужной
операции нет: администратор этого сервера и роль администратора второго, адаптер Telegram, собственный адрес и имя
сервера, шлюзы своей линии, пересборка таблицы файервола, линия своей базы, уборка состояния соседей при удалении
пары и линк приглашения со слов ядра."""
from __future__ import annotations

import builtins
import sqlite3
from typing import Protocol

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.firewall.model import Synced
from awgbot.agent.identity.model import Bindings, Participant
from awgbot.agent.peers.model import LinkLive as LinkSeen
from awgbot.agent.slots.model import Slot
from awgbot.agent.wire.pair.words import Gone, PairOk
from awgbot.proto.types import IfName


class Identity(Protocol):
    def admin(self) -> Participant | None:
        """Администратор этого сервера (`identity.admin`): его привязки Telegram — описатель второй стороне и признак
        «Telegram настроен»."""

    def peer_admin(self) -> Participant | None:
        """Носитель роли администратора второго сервера (`identity.peer_admin`); нет — `None`."""

    def peer_admin_put(self, bindings: Bindings) -> Participant | None:
        """Роль администратора второго сервера по слову пары (`identity.peer_admin_put`): зовётся в транзакции
        перехода (то же ядро, тот же поток — запись ложится с её фиксацией); пустой перечень — роль снята. Отказ —
        `ApiError` (`bound_elsewhere`, `bindings_full`): ничего не меняется."""


class Telegram(Protocol):
    def adapter(self) -> Adapter:
        """Адаптер Telegram установки (`channels.telegram.adapter`): включён ли и имя бота (поле `bot` в
        `pair_hello` и `pair_eph`)."""


class Configs(Protocol):
    def own_host(self) -> str:
        """Собственный адрес сервера (`configs.own_host`): строка приглашения, `self_host` конвертов сопряжения."""

    def server_name(self) -> str:
        """Имя сервера (`configs.server_name`): поле `name` в `pair_hello` и `pair_eph`."""


class Slots(Protocol):
    def list(self) -> builtins.list[Slot]:
        """Слоты (`slots.list`): есть ли шлюз своей линии (`Slot.usable`) — поле `gw` слов сопряжения и
        предупреждение `no_gateway`."""


class Firewall(Protocol):
    def sync(self) -> Synced:
        """Пересобрать таблицу файервола по разделам (`firewall.sync`): карантин линка пары — после фиксации
        приглашения, подключения, пары и после снятия линка. Отказ — исключение (у приглашения — откат)."""


class BaseLine(Protocol):
    def line(self) -> str:
        """Линия своей базы (журнал данных: отметка, по которой стороны пары различают события). Пригласивший кладёт
        её в `pair_ok`, принявший сверяет с ней линию пригласившего («одна база» — пары не будет), слово `st` второй
        стороны — с ней же (`evt_reservePair_same_base`). Не узнать — пусто (сверки нет). Операции у журнала нет:
        должна появиться чтением его договора."""


class Say(Protocol):
    def __call__(self, word: PairOk | Gone) -> bool:
        """Слово второй стороне мимо очереди действий автомата — по живой сессии, сейчас: тело `pair_ok` в сессию
        сопряжения (в его конверте ключи линка: итог перехода хранится до исполнения и нести их не может) и `gone`
        перед удалением пары (без ожидания ответа). Сессии нет — `False`, ничего не копится."""


class Unpaired(Protocol):
    def unpaired(self, cur: sqlite3.Cursor) -> None:
        """Пары больше нет: свои ключи `st_reserve` (кроме настройки DNS-записи `rsv_dns`) — прочь в транзакции
        удаления пары (`cur` — транзакция вызывающего на этом потоке); свои файлы — после её фиксации
        (`kernel.after_commit`). Исполняют подпакеты, чьё состояние о паре не снимает событие движка `unpair`:
        `package` (пакет второй стороны, отметки отправленного пакета, снимки слияния `reserve/out/base-*`),
        кворум, журнал, `move`. Отказ — исключение: удаление пары не фиксируется."""


class LinkLive(Protocol):
    def link_live(self, iface: IfName) -> LinkSeen:
        """Линк с одним пиром со слов ядра (`peers.link_live`): адрес, с которого ядро видит вторую сторону линка
        приглашения (`endpoint`), и её рукопожатие (`handshake`). Адрес без порта — в `Invitation.endpoints` («с
        каких адресов подключались») и запасным собственным адресом второго сервера, когда `pair_admin` своего не
        назвал. Пира нет — всё пусто."""


__all__ = ["BaseLine", "Configs", "Firewall", "Identity", "LinkLive", "Say", "Slots", "Telegram", "Unpaired"]
