"""ops.py — смена ключей линка тем же устройством каналом и I1 живым линкам.

Ключи линка меняются тем же устройством, каналом: новые ключи обеих сторон, PSK
и обфускация; порт, адреса /30 и Endpoint — те же. Состояние слота
(`gwlink_rekey_<слот>`): staged — новые конфиги в .next, ушёл link_next; asked —
шлюз спросил человека; switched — ушёл link_go (committed — скрипт переключил
сервер); hello слота новым ключом — переход зафиксирован, состояние стёрто; срок
вышел — прежние ключи; declined — шлюз отказал (строка карточки сутки). Фиксирует
hello новым ключом: он сам доказывает, что шлюз на новых ключах и путь до агента
есть, — и фиксируется ДО первого слова сервера в этой сессии.

Шлюзовая сторона получает I1 интерфейса AWG сервера при любой смене ключей.
`auto` — смена без вопроса в чате бота шлюза (агенту с возможностью `rekey2`):
«i1» — переход живого линка на I1, «join» — согласие уже дано кодом
сопряжения. Сменой с `auto` администратор не управлял: итог без звука, отказы —
строкой карточки после трёх, а не уведомлением на каждый.

Тела — функциями по частям (`_state`, `_stage`, `_answers`, `_terms`, `_i1`);
здесь — исполнитель с прежними именами для прежнего слоя и операции договора
слотов `rekey_state`, `rekey` в его типах. Договорная смена сразу предлагает
ключи шлюзу на связи — портом к слушателю канала процесса (`channel_rekey`):
прежде это делал экран после стадии. Тело link_next читает файлы .next линка
и остаётся у прежнего пакета (порт `Hooks.gateway_rekey_next_body`).
"""
from __future__ import annotations

from typing import Any, Final, Optional

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.transit import Notification, ServiceError
from awgbot.agent.slots._host import host_only
from awgbot.agent.slots.acts.model import RekeyStarted
from awgbot.agent.slots.link._ports import Ports, Rec
from awgbot.agent.slots.link.live import Live
from awgbot.agent.slots.link.store import Store, slot_key
from awgbot.agent.slots.model import LINK, NO_SLOT, Rekey as RekeyState, RekeyStage, SlotId
from awgbot.agent.slots.rekey import _answers, _i1, _stage, _state, _terms
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

__all__ = ["Rekey"]

_STAGE: Final[dict[str, RekeyStage]] = {"staged": "staged", "asked": "asked", "switched": "going",
                                        "declined": "declined"}


class Rekey:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports
        self.events: Final = events                   # итоги и отказы перехода — событиями очереди
        self.live: Final = ports.live if ports.live is not None else Live()

    @property
    def boot_done(self) -> bool:
        """Возврат на старте сделан (раз за процесс)."""
        return self.live.boot_done

    @boot_done.setter
    def boot_done(self, done: bool) -> None:
        self.live.boot_done = done

    @property
    def i1_failed_at(self) -> float | None:
        """Когда I1 интерфейса не прочитался (память процесса, монотонные часы)."""
        return self.live.i1_failed_at

    @i1_failed_at.setter
    def i1_failed_at(self, at: float | None) -> None:
        self.live.i1_failed_at = at

    @staticmethod
    def slot_key(name: str, slot: int | str) -> str:
        return slot_key(name, slot)

    # ── состояние ───────────────────────────────────────────────────────────
    def state(self, slot_id: int) -> Rec:
        return _state.state(self, slot_id)

    def save(self, slot_id: int, st: Rec) -> None:
        _state.save(self, slot_id, st)

    def active(self, slot_id: int) -> bool:
        return _state.active(self, slot_id)

    def cancel_queue(self, slot_id: int, rid: str) -> None:
        _state.cancel_queue(self, slot_id, rid)

    def cancel_peek(self, slot_id: int) -> str:
        return _state.cancel_peek(self, slot_id)

    def cancel_take(self, slot_id: int) -> str:
        return _state.cancel_take(self, slot_id)

    def cancel_done(self, slot_id: int, rid: str) -> None:
        _state.cancel_done(self, slot_id, rid)

    def restarted(self, slot_id: int) -> None:
        _state.restarted(self, slot_id)

    def env(self, gw: Any, i1: str = "") -> Rec:
        return _state.env(self, gw, i1)

    def run(self, gw: Any, mode: str, i1: str = "") -> Optional[str]:
        return _state.run(self, gw, mode, i1)

    def backup_event(self, slot_id: int, kind: str) -> None:
        _state.backup_event(self, slot_id, kind)

    # ── начало ──────────────────────────────────────────────────────────────
    def stage(self, slot_id: int, auto: str = "") -> Rec:
        return _stage.stage(self, slot_id, auto)

    def i1_for(self, gw: Any, auto: str) -> str:
        return _stage.i1_for(self, gw, auto)

    def stage_now(self, slot_id: int, auto: str = "") -> Rec:
        return _stage.stage_now(self, slot_id, auto)

    # ── ответы шлюза ────────────────────────────────────────────────────────
    def ack_in(self, slot_id: int, body: Rec) -> tuple[str, list[Notification]]:
        return _answers.ack_in(self, slot_id, body)

    def go(self, slot_id: int) -> None:
        _answers.go(self, slot_id)

    def commit(self, slot_id: int) -> tuple[bool, list[Notification]]:
        return _answers.commit(self, slot_id)

    def hello(self, slot_id: int, session_key: bytes | None = None) -> Rec:
        return _answers.hello(self, slot_id, session_key)

    @staticmethod
    def done_in(slot_id: int, body: Rec) -> None:
        _answers.done_in(slot_id, body)

    # ── сроки и старт ───────────────────────────────────────────────────────
    def tick(self) -> tuple[list[tuple[int, str]], list[Notification]]:
        return _terms.tick(self)

    def startup(self) -> list[Notification]:
        return _terms.startup(self)

    def slots(self) -> list[tuple[int, str]]:
        return _terms.slots(self)

    def abort(self, gw: Any) -> None:
        _terms.abort(self, gw)

    # ── I1 живым линкам ─────────────────────────────────────────────────────
    def client_i1(self, cached: bool = False) -> tuple[bool, str]:
        return _i1.client_i1(self, cached)

    def plan(self, slot_id: int) -> Rec:
        return _i1.plan(self, slot_id)

    def plan_save(self, slot_id: int, p: Rec) -> None:
        _i1.plan_save(self, slot_id, p)

    def i1_blocked(self) -> bool:
        return _i1.blocked(self)

    def i1_failed(self, gw: Any, p: Rec, why: str) -> None:
        _i1.failed(self, gw, p, why)

    def i1_tick(self) -> tuple[list[int], list[Notification]]:
        return _i1.tick(self)

    def i1_is_active(self, gw: Any) -> bool:
        return _i1.is_active(self, gw)

    def i1_none_note(self, want: str, bare: bool) -> list[Notification]:
        return _i1.none_note(self, want, bare)

    def i1_line(self, slot_id: int) -> Optional[str]:
        return _i1.line(self, slot_id)

    # ── договор ─────────────────────────────────────────────────────────────
    def rekey_state(self, slot: SlotId) -> RekeyState:
        if self.p.rows.gateway(int(slot)) is None:
            raise ApiError("failed", {"why": NO_SLOT})
        st = self.state(int(slot))
        stage = _STAGE.get(str(st.get("state") or ""), "")
        since = st.get("go_at") if stage == "going" else st.get("at")
        return RekeyState(stage=stage, since=Moment(str(since)) if stage and since else None)

    def rekey(self, slot: SlotId) -> RekeyStarted:
        host_only(self.p.setup.guest())                  # новые ключи выпускает скрипт линка на хосте основы
        if self.p.rows.gateway(int(slot)) is None:
            raise ApiError("failed", {"why": NO_SLOT})
        try:
            self.p.h.gateway_rekey_stage(int(slot), auto="")
        except ServiceError as e:
            data: dict[str, object] = dict(getattr(e, "data", None) or {})
            raise ApiError("failed", {"why": str(getattr(e, "why", "") or LINK), "detail": str(e), **data}) from None
        # предложение — шлюзу на связи сейчас; не на связи (или не принял) — ключи записаны и ждут
        # подключения: слушатель отдаёт link_next первой доставкой новой сессии
        sent = bool(self.p.nb.channel_rekey(int(slot)))
        return RekeyStarted(rekey=self.rekey_state(slot), sent=sent)
