"""_ports_join.py — протоколы части сопряжения (`join/**`): что основа и канал зовут у неё (`JoinPart`) и сессии
сопряжения для канала (`Pairing`). Правила те же, что у `_ports.py`.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.agent.access.model import DeviceId
from awgbot.agent.slots._ports import Out, Words
from awgbot.agent.slots.model import (Candidate, Code, Issued, Join, JoinClosed, JoinId, JoinKind, JoinPeek,
                                      JoinVerdict, JoinWait, SlotId)
from awgbot.agent.wire.gwchan.kinds import Json, Message
from awgbot.proto.types import Addr4, IfName, Net4


class Pairing(Protocol):
    """Сессии сопряжения для канала (часть сопряжения → канал): на каких линках заявок слушать, ключ канала заявки, слова сессии.
    Слова заявке после действия человека (код принят, отказ) часть сопряжения шлёт `ctx.parts.channel.send` —
    канал ведёт их в живую сессию сопряжения слота (вид фазы сопряжения при живой сессии сопряжения — в неё; вид
    обеих фаз без неё — в обычную сессию; вид только фазы сопряжения без неё — никуда, как в 4.2.0: отказ, код и
    секреты заявки обычной сессии не идут). `join_refused` — последнее слово сессии сопряжения: после него канал её закрывает. Сессию
    сопряжения канал открывает, когда подпись первого слова сошлась ключом `key` и в `hello` есть поле `join`;
    ключом слота — это обычная сессия, даже с полями сопряжения (линк уже на постоянных ключах). Первое ответное
    слово сессии — вид с полем `nonce` (`join_eph` либо `join_refused`): нонс сервера кладёт канал. Дальше часть
    получает слова шлюза фазы сопряжения (`link_ack`); `link_done` канал гасит сам, прочее — разрыв."""

    def listen(self) -> list[tuple[SlotId, Net4]]:
        """Заявки, в которых сессия сопряжения возможна, и /30 их линков (сервер слушает свой адрес линка); срок
        заявки здесь не сверяется — приветствию после срока отвечает `opened`."""
        ...

    def barred(self, slot: SlotId, link_if: IfName) -> bool:
        """Обычная сессия слота запрещена: слот в сопряжении (заявка открыта или закрывается; код верный, а сторона
        сервера ещё не на постоянных ключах; записи нет, а на линке штамп сопряжения). Не узнать — запрещена."""
        ...

    def key(self, slot: SlotId) -> tuple[IfName, bytes] | None:
        """Линк заявки и ключ канала сессии сопряжения (из ключей токена); заявки нет — `None`."""
        ...

    def opened(self, slot: SlotId, hello: Message, peer: Addr4) -> Sequence[Out]:
        """Первое слово шлюза формы 5.x линии сервера с полями сопряжения; `peer` — адрес шлюза."""
        ...

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]: ...

    def closed(self, slot: SlotId) -> None: ...

    def refused(self, slot: SlotId, version: str, need: str) -> None:
        """В сессию сопряжения пришёл шлюз другой линии (`version` — его выпуск): вариант `refused_release` события
        хода подключения на каждое такое приветствие; заявка ждёт до срока. `need` — выпуск сервера, а если линия
        шлюза новее — она сама. Канал уже ответил шлюзу `need_release` и закрыл сессию."""
        ...


class JoinPart(Protocol):
    """Сопряжение (`join/**`): подключение шлюза командой, замена устройства, карантин до кода."""

    def joins(self) -> list[Join]: ...

    def join(self, slot: SlotId) -> Join | None: ...

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait: ...

    def join_command(self, slot: SlotId, join: JoinId) -> str | None: ...

    def join_peek(self) -> JoinPeek: ...

    def candidates(self, slot: SlotId | None = None) -> list[Candidate]: ...

    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None,
                   carry_keep: bool | None = None) -> Issued: ...

    def join_code(self, slot: SlotId, join: JoinId, code: Code) -> JoinVerdict: ...

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None: ...

    def bot_hold(self, slot: SlotId, me: Json) -> None:
        """Токен бота шлюза записан к заявке номера (`join_bot_put`, в транзакции и под замком вызывающего):
        отметка — номер и момент — и память о боте токена (`me`: вид `gw_bot_me_N`; `None` — не известно)."""
        ...

    def bot_held(self, slot: SlotId) -> bool:
        """Секрет заявки номера держит сопряжение: заявка номера до кода либо отметка `bot_hold` не старше срока
        заявки. Иначе — хвост (`_tails`), если он не ждёт переноса (`BotPart.carry_due`)."""
        ...

    def bot_unhold(self, slot: SlotId) -> bool:
        """Введён токен слота (`bot_put`, в транзакции и под замком вызывающего): у заявки номера, код по которой не
        принят, и у отметки без заявки — отметка ввода и память о боте прочь (последний ввод побеждает). Ответ —
        секрет заявки больше ничего не значит; код принят — `False`."""
        ...

    def forget(self, slot: SlotId) -> None:
        """Слот снят: живая сессия сопряжения слота — прочь (запись заявки снимает основа ключами слота)."""
        ...

    def linked(self, slot: SlotId) -> None:
        """Смена ключей после верного кода зафиксирована (`hello` новым ключом в обычной сессии; зовёт часть смены
        ключей вне замка переходов): карантин снят, отложенные конфиги замены прочь, таблица слота, файервол и
        документы — сейчас. Заявки в стадии «код принят» нет — ничего."""
        ...

    def tick(self) -> None:
        """Шаг такта `slots.terms`: сроки заявок, повтор возврата линка."""
        ...

    def pairing(self) -> Pairing: ...

    def words(self) -> Words:
        """Слова сопряжения в обычной сессии слота: конец сопряжения (`join_done`, `installed`)."""
        ...

__all__ = ["JoinPart", "Pairing"]
