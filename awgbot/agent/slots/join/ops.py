"""ops.py — сопряжение шлюза с сервером: команда подключения, сессия и код, фиксация, возврат.

Тела — функциями по частям (`_issue`, `_pairing`, `_accept`, `_quarantine`);
здесь — исполнитель с прежними именами для прежнего слоя (ответы — прежние
словари, отказы — `ServiceError` прежними словами) и операции договора слотов
(чтения записи, ожидания кода, команды и номера следующего слота; `join_issue`,
`join_message`, `join_code`, `join_cancel`) в его типах (`model.py` пакета).

Карантин держат три рубежа: строки нового слота нет в `gateways` до кода;
файервол сервера — по штампу «сопряжение» в конфиге линка; слушатель канала
разбирает в сессии сопряжения только её сообщения.

Отказ и закрытие идут вызывающему: шлюзу — `join_refused` по каналу, затем
возврат линка. Операции договора делают шаги сессии сопряжения сами — портом к
слушателю канала процесса (`Listener`): «код не совпал», секреты после верного
кода, отказ и возврат сразу, слушатель на адресе новой заявки; прежде их делал
экран после операции. Возврат не удался — запись «closing» доводит такт.
"""
from __future__ import annotations

import typing
from typing import Any, Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots._host import host_only
from awgbot.agent.slots.join import _accept, _issue, _pairing, _quarantine, _view
from awgbot.agent.slots.join._ports import (Conf, Devices, Fleet, Hooks, Host, Identity, Listener, PolicyError, Ports,
                                            Slots)
from awgbot.agent.slots.join.live import _LOCK, MAX_ATTEMPTS, new_id
from awgbot.agent.slots.join.model import Issued, JoinClosed, JoinRec, JoinVerdict, JoinWait, Reason
from awgbot.agent.slots.join.store import Rec, Store
from awgbot.agent.slots.model import JOINED, LINK, NO_SLOT, BotChoice, JoinId, JoinKind, SlotId
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Max, Moment

__all__ = ["Conf", "Devices", "Fleet", "Host", "Hooks", "Identity", "Join", "Listener", "PolicyError", "Ports",
           "Slots"]

# слова отказа возврата в ответе — в пределах поля договора
REASON_MAX: Final = next(m.n for m in typing.get_args(Reason)[1:] if isinstance(m, Max))


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def _refusal(e: ServiceError) -> ApiError:
    """Отказ тела — причиной договора; соседа без причины — отказ скрипта линка с его словами."""
    data: dict[str, object] = dict(getattr(e, "data", None) or {})
    return failed(str(getattr(e, "why", "") or LINK), **({"detail": str(e)} | data))


class Join:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final[Emitter] = events if events is not None else LogEmitter()

    # ── запись и время ──────────────────────────────────────────────────────
    def get(self, slot_id: int) -> Rec:
        return self.store.get(slot_id)

    def save(self, slot_id: int, st: Rec | None) -> None:
        self.store.put(slot_id, st)

    def all(self) -> list[Rec]:
        return self.store.all(int(self.p.conf().gateways_max))

    def age(self, iso: str) -> float:
        """Секунд от момента хранения до «сейчас» по абсолютному времени; не разбирается — `ValueError`."""
        return self.clock.now().timestamp() - self.clock.parse(iso).timestamp()

    def expired(self, st: Rec) -> bool:
        try:
            return self.age(str(st.get("expires") or "")) >= 0
        except ValueError:
            return True

    # ── шаги, которые прежний слой подменяет на своём экземпляре ────────────
    def hook_all(self) -> list[Rec]:
        return self.p.hooks.all() if self.p.hooks is not None else self.all()

    def hook_next_slot(self) -> tuple[int, str, int, str]:
        return self.p.hooks.next_slot() if self.p.hooks is not None else self.next_slot()

    def hook_kit(self) -> bool:
        return self.p.hooks.kit() if self.p.hooks is not None else self.kit()

    def hook_new_id(self) -> str:
        return self.p.hooks.new_id() if self.p.hooks is not None else new_id()

    # ── команда ─────────────────────────────────────────────────────────────
    def issue(self, *, device_id: int | None = None, slot_id: int | None = None, same: bool = False,
              no_bot: bool = False) -> Rec:
        return _issue.issue(self, device_id=device_id, slot_id=slot_id, same=same, no_bot=no_bot)

    def peek_slot(self) -> int:
        return _issue.peek_slot(self)

    def next_slot(self) -> tuple[int, str, int, str]:
        return _issue.next_slot(self)

    def version(self) -> str:
        return _issue.version(self)

    def kit(self) -> bool:
        return _issue.kit(self)

    def command(self, token: str) -> str:
        return _issue.command(self, token)

    def command_for(self, st: Rec) -> str:
        return _issue.command_for(self, st)

    # ── сессия и код ────────────────────────────────────────────────────────
    def addresses(self) -> list[tuple[int, str]]:
        return _pairing.addresses(self)

    def for_addr(self, local_ip: str, peer_ip: str) -> Rec:
        return _pairing.for_addr(self, local_ip, peer_ip)

    def hello(self, slot_id: int, msg: Rec) -> Rec:
        return _pairing.hello(self, slot_id, msg)

    def session_closed(self, slot_id: int, sid: str) -> None:
        _pairing.session_closed(self, slot_id, sid)

    def code(self, slot_id: int, join_id: str, text: str) -> Rec:
        return _pairing.code(self, slot_id, join_id, text)

    def wait(self, slot_id: int, join_id: str) -> str:
        return _pairing.wait(self, slot_id, join_id)

    def set_message(self, slot_id: int, chat_id: int, message_id: int) -> None:
        _pairing.set_message(self, slot_id, chat_id, message_id)

    def cancel(self, slot_id: int, join_id: str = "") -> Rec:
        return _pairing.cancel(self, slot_id, join_id)

    def revert_told(self, slot_id: int, join_id: str) -> bool:
        return _pairing.revert_told(self, slot_id, join_id)

    def tick(self) -> list[Rec]:
        return _pairing.tick(self)

    # ── код верный, фиксация, возврат ───────────────────────────────────────
    def accept(self, slot_id: int) -> None:
        _accept.accept(self, slot_id)

    def next_body(self, slot_id: int) -> Rec | None:
        return _accept.next_body(self, slot_id)

    def ok_body(self, slot_id: int) -> Rec:
        return _accept.ok_body(self, slot_id)

    def linked(self, slot_id: int) -> None:
        _accept.linked(self, slot_id)

    def installed(self, slot_id: int, join_id: str = "") -> Rec:
        return _accept.installed(self, slot_id, join_id)

    def done_info(self, slot_id: int) -> tuple[str, str]:
        return _accept.done_info(self, slot_id)

    def revert(self, slot_id: int, why: str) -> str:
        return _accept.revert(self, slot_id, why)

    # ── кто в сопряжении ────────────────────────────────────────────────────
    def active(self) -> bool:
        return _quarantine.active(self)

    def slot_busy(self, slot_id: int) -> bool:
        return _quarantine.slot_busy(self, slot_id)

    def busy_slot(self) -> tuple[int, str] | None:
        return _quarantine.busy_slot(self)

    def replacing(self, slot_id: int | None) -> bool:
        return _quarantine.replacing(self, slot_id)

    def session_barred(self, slot_id: int) -> bool:
        return _quarantine.session_barred(self, slot_id)

    def new_cards(self) -> list[Rec]:
        return _quarantine.new_cards(self)

    def card(self, slot_id: int) -> Rec:
        return _quarantine.card(self, slot_id)

    # ── шаги слушателя канала ───────────────────────────────────────────────
    def close(self, slot_id: int, why: str) -> str:
        """Закрыть сопряжение сразу: шлюзу живой сессии — отказ, линк — назад, слушатели — заново (то же,
        что делал экран через слушатель; без слушателя — только возврат). "" — сделано, иначе слова
        отказа возврата: запись осталась «closing», такт повторит."""
        listener = self.p.listener
        if listener is not None:
            listener.refused(int(slot_id), why)
        err = self.revert(int(slot_id), why)
        if listener is not None:
            listener.rebind()
        return err

    def revert_said(self, slot_id: int, join_id: str, err: str) -> bool:
        return _pairing.revert_said(self, slot_id, join_id, err)

    # ── договор ─────────────────────────────────────────────────────────────
    def join(self, slot: SlotId) -> JoinRec | None:
        return _view.rec(self, self.get(slot))

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait:
        how = self.wait(slot, join)
        return "ask" if how == "ask" else "wait" if how == "wait" else "gone"

    def join_command(self, slot: SlotId, join: JoinId) -> str:
        st = self.get(slot)
        return self.command_for(st) if st.get("id") == join else ""

    def join_peek(self) -> SlotId:
        try:
            return int(self.peek_slot())
        except ServiceError as e:
            raise _refusal(e) from None

    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None,
                   bot: BotChoice) -> Issued:
        # токен бота шлюза при подключении записывает `join_bot_put` (токен слота до кода); здесь —
        # только выбор «без бота»
        host_only(self.p.conf().guest)                   # карантин, линк и файервол — хост основы
        if kind != "new" and slot is None:
            raise failed(NO_SLOT)
        try:
            got = self.issue(device_id=device, slot_id=None if kind == "new" else slot, same=kind == "same",
                             no_bot=bot.token is None and not bot.keep)
        except ServiceError as e:
            raise _refusal(e) from None
        st: dict[str, Any] = got["state"]
        if self.p.listener is not None:
            self.p.listener.ensure()                     # слушатель на адресе линка сопряжения — сразу
        rec = _view.rec(self, st)
        assert rec is not None                           # запись только что записана
        return Issued(slot=int(st["slot"]), join=str(st["id"]), command=str(got["command"]),
                      expires_at=Moment(str(st["expires"])), kit=bool(st.get("kit")), rec=rec,
                      stale=_view.msg_of(got.get("stale")))

    def join_message(self, slot: SlotId, chat: int, message: int) -> None:
        self.set_message(slot, chat, message)

    def join_code(self, slot: SlotId, join: JoinId, code: str) -> JoinVerdict:
        host_only(self.p.conf().guest)                   # верный код меняет ключи линка на хосте основы
        try:
            got = self.code(slot, join, code)
        except ServiceError as e:
            raise _refusal(e) from None
        st: Rec = got.get("st") or {}
        left = got["left"] if "left" in got else (MAX_ATTEMPTS - int(st.get("attempts") or 0) if st else 0)
        left = max(0, min(MAX_ATTEMPTS, int(left)))
        result = got["result"]
        rec = _view.rec(self, st)                        # строка слота — до возврата, как видел экран
        err = ""
        listener = self.p.listener
        if result == "wrong" and listener is not None:
            listener.wrong(int(slot), left)
        elif result == "ok" and listener is not None:
            listener.accepted(int(slot))                 # секреты и новые ключи — живой сессии сопряжения
        elif result in ("refused", "expired"):
            err = self.close(int(slot), "code" if result == "refused" else "expired")
            if err:
                self.revert_told(int(slot), str(st.get("id") or ""))   # сказано сообщением — такт не повторит
        return JoinVerdict(result=result, left=left, rec=rec, revert=err[:REASON_MAX])

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None:
        host_only(self.p.conf().guest)                   # отмена возвращает линк слота на хосте основы
        with _LOCK:
            st = self.cancel(slot, join)
            if not st:
                cur = self.get(slot)
                if cur.get("id") == join and cur.get("state") in ("accepted", "linked"):
                    raise failed(JOINED)
                return None
        err = self.close(int(slot), "cancel")            # интерфейс под токен — сразу, не по сроку
        if err:
            self.revert_told(int(slot), str(st.get("id") or ""))       # сказано сообщением — такт не повторит
        rec = _view.rec(self, st)
        assert rec is not None                           # помечена «closing» этим вызовом
        return JoinClosed(rec=rec, revert=err[:REASON_MAX])
