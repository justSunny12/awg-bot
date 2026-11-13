"""ops.py — договор резерва (`api.Api`) над прежними телами резерва.

Тела резерва — функции модулей пакета; прежний слой собирает их в методы своего
объекта сервисов, и этот объект — пространство имён резерва (`ns`). Исполнитель
зовёт тело на нём по имени в момент вызова: подмены на экземпляре (тесты,
отказы гостевого экземпляра) доходят, как доходили до прежних вызывающих.

Резерва может не быть. На шлюзе и у сборки над одной базой (снимок копии) тел
резерва на объекте нет: прежний вызывающий спрашивал `hasattr` и получал «ничего» —
договор отвечает тем же по смыслу: «можно», `None`, пустые разделы, `False`, а
действие ничего не делает. На сервере без пары и у гостевого экземпляра отвечают
сами тела — как отвечали прежде.

Действия раздела «🛟 Резерв» для бота исполняет `acts.ops.Acts` над тем же
пространством имён (здесь — по одной строке на операцию), виды экранов — `_screens`.

Прежним вызывающим своего процесса, которым нужен прежний вид, — методы ниже
договора: отказ тела с его словами и классом вместе с кодом (`away_refused`),
разделы документа шлюза словарём по строке слота и взгляд шлюза полем снимка как
есть (`section`, `quorum`, `snapshot_in`). Почему не договором — у каждого.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Final, Literal, cast, get_args

from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve import _main, _moves, _screens
from awgbot.agent.reserve.acts.model import (AcceptInfo, Accepting, Cancelled, CodeMailed, CodeShown, DnsCheck,
                                             Invited, PairCode, ReadyPut, Toggles)
from awgbot.agent.reserve.acts.ops import Acts
from awgbot.agent.reserve.guest import view as guest_view
from awgbot.agent.reserve.guest.model import GuestState
from awgbot.agent.reserve.model import (NO_SLOT, AfterVersion, AwayVerdict, GatewayChange, GwSections, GwView,
                                        MainStatus, NoBackupWhy, ProbeVerdict, Refusal, Spare, SpareKind)
from awgbot.agent.reserve.move.model import (C9Screen, Delivery, EvictAsk, ForceAsk, GuestCard, MoveAsk, MoveLive,
                                             RearmAsk, Rearmed, ReturnAsk)
from awgbot.agent.reserve.views.model import Card, CodePrompt, DnsScreen, Emergency, Pairing, PeerAdmin, Section
from awgbot.agent.reserve.rfpeer import slot as rfpeer_slot
from awgbot.agent.reserve.zone import rfzone
from awgbot.agent.slots.model import SlotId
from awgbot.common import idwire
from awgbot.proto.errors import ApiError

# Тело смены поколения ключа после смены шлюза пишет причину словами в отметку ключей
# (её показывает карточка пары): код договора — в те же слова, что писали места вызова.
GATEWAY_CHANGE_WORDS: Final[dict[GatewayChange, str]] = {
    "removed": "после снятия шлюза",
    "replaced": "после замены устройства шлюза",
}
_NO_BACKUP: Final = frozenset(get_args(NoBackupWhy))
# причина без своих слов у тела («второй сервер пока не ответил») — та же, что у ожидания ответа
_NO_BACKUP_OTHER: Final[NoBackupWhy] = "wait"


@dataclass(frozen=True)
class _Virtual:
    """Виртуальный слот резерва для зонда наружу: тело зонда читает у слота номер,
    интерфейс и бит метки (`1 << номер`, как у строки слота)."""
    id: int
    link_if: str

    @property
    def mark(self) -> int:
        return 1 << self.id


class _Said(Exception):
    """Отказ базы его текстом: тело опознаёт отказ эпохи по началу текста ошибки."""


def _section(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False)


Exec = _moves.Exec


class Reserve:
    """Исполнитель договора резерва над пространством имён `ns` (объект сервисов
    прежнего слоя). `clock` — часы строки статуса: срок пересылки хвоста сверяется
    с «сейчас» сборки. `executor` — исполнитель кортежей действий тел и локальный канал
    к гостевому экземпляру в процессе бота (действия переезда, возврата, пульта); не
    назван — сборка без бота, действий кнопок у неё нет."""

    def __init__(self, ns: Any, *, clock: Clock, executor: Exec | None = None) -> None:
        self.ns: Final = ns
        self.clock: Final = clock
        self.executor: Final = executor
        self.acts: Final = Acts(ns)

    def _has(self, name: str) -> bool:
        return hasattr(self.ns, name)

    # ── можно ли трогать хост ─────────────────────────────────────────────────
    def away_guard(self) -> AwayVerdict:
        verdict, _error = self.away_refused()
        if verdict.why is None and self._has("reserve_paired") and self.ns.reserve_paired():
            return AwayVerdict(why=None, peer=str(self.ns.reserve_peer_name() or ""))
        return verdict

    def refusal(self, error: str) -> Refusal | None:
        if not self._has("reserve_refusal"):
            return None
        if self.ns.reserve_refusal(_Said(error)) is None:
            return None
        return Refusal(why="away", peer=str(self.ns.reserve_peer_name() or ""))

    def hosting(self) -> bool:
        return bool(self.ns.reserve_hosting()) if self._has("reserve_hosting") else False

    def pair_alive(self) -> bool:
        if not self._has("_peer_alive"):
            return False
        return bool(self.ns._peer_alive(self.ns.reserve_peer_state()))

    # ── вход в бот ────────────────────────────────────────────────────────────
    def fenced(self) -> bool:
        return bool(self.ns.reserve_quorum_fenced()) if self._has("reserve_quorum_fenced") else False

    def pult(self) -> bool:
        return bool(self.ns.reserve_pult_on()) if self._has("reserve_pult_on") else False

    # ── обновление ────────────────────────────────────────────────────────────
    def after_version(self, version: str, floor: str) -> AfterVersion | None:
        if not self._has("reserve_after_version"):
            return None
        shift = self.ns.reserve_after_version(version, floor) or {}
        if not shift:
            return None
        return AfterVersion(out=bool(shift.get("out")), inn=bool(shift.get("in")), line=bool(shift.get("line")),
                            back=bool(shift.get("back")), peer=str(shift.get("name") or ""),
                            version=str(shift.get("version") or ""), floor=str(shift.get("floor") or ""),
                            peer_version=str(shift.get("peer_version") or ""),
                            peer_floor=str(shift.get("peer_floor") or ""))

    def quorum_pause(self, seconds: int | None) -> None:
        """Без срока и со сроком — тело паузы, `0` — тело её снятия: прежние
        вызывающие звали их по отдельности, и каждое подменяют на экземпляре."""
        if seconds == 0:
            if self._has("reserve_quorum_pause_cancel_sync"):
                self.ns.reserve_quorum_pause_cancel_sync()
            return
        if not self._has("reserve_quorum_pause_sync"):
            return
        if seconds is None:
            self.ns.reserve_quorum_pause_sync()
        else:
            self.ns.reserve_quorum_pause_sync(int(seconds))

    # ── статус ────────────────────────────────────────────────────────────────
    def main_status(self) -> MainStatus | None:
        if not self._has("reserve_main_status"):
            return None
        return _main.main_status(self.ns, self.clock)

    def guest_state(self) -> GuestState:
        """Состояние от бота резерва — тело `guest_state` (память процесса гостевого экземпляра); у
        сборки без тел резерва — пустой вид, как пустой словарь у прежнего вызывающего."""
        if not self._has("guest_state"):
            return guest_view.EMPTY
        return guest_view.state(self.ns.guest_state())

    # ── шлюзы ─────────────────────────────────────────────────────────────────
    def gw_sections(self, slot: SlotId) -> GwSections:
        ns = self.ns
        if not (self._has("gwcfg_reserve") or self._has("gwcfg_quorum")):
            return GwSections(reserve=None, quorum=None)
        gw = ns.db.gateway(int(slot))
        if gw is None:
            raise ApiError("failed", {"why": NO_SLOT})
        return GwSections(reserve=_section(ns.gwcfg_reserve(gw)) if self._has("gwcfg_reserve") else None,
                          quorum=_section(ns.gwcfg_quorum(gw)) if self._has("gwcfg_quorum") else None)

    def gw_snapshot_in(self, slot: SlotId, view: GwView) -> None:
        quo: dict[str, Any] = {"w": view.view, "since": view.since, "g": int(view.generation), "e": int(view.epoch),
                               "q": int(view.polynomial)}
        if view.print:
            quo["qf"] = view.print
        if view.given_polynomial:
            quo["pg"] = {"q": int(view.given_polynomial), "at": view.given_at}
            if view.given_print:
                quo["pg"]["qf"] = view.given_print
        self.snapshot_in(int(slot), quo)

    def after_gateway_change(self, why: GatewayChange) -> None:
        if self._has("_reserve_after_gateway_change"):
            self.ns._reserve_after_gateway_change(GATEWAY_CHANGE_WORDS[why])

    # ── запасной слот ─────────────────────────────────────────────────────────
    def spare(self, slot: SlotId, active: bool) -> Spare:
        """Вид слота — по предикатам тел (`rt_is_spare`, `rt_is_peer_slot`). Запасной
        слот меряется зондом тела; причина «нет запасного доступа через второй сервер» —
        только у обычного: у запасного доступ уже есть (слот через второй сервер) или
        говорить не о чем (у гостевого экземпляра шлюзов второго сервера не бывает), а
        зонд запасного идёт из пула замеров, где читать базу незачем."""
        ns = self.ns
        if not self._has("_spare_verdict"):
            return Spare(kind="none", verdict=None, no_backup=None)
        here = self._virtual(int(slot))
        kind: SpareKind = ("peer" if ns.rt_is_peer_slot(here) else "guest" if ns.rt_is_spare(here) else "none")
        if kind != "none":
            return Spare(kind=kind, verdict=cast(ProbeVerdict, ns._spare_verdict(here, bool(active))), no_backup=None)
        code = str(ns.reserve_rf_no_backup_code() or "") if self._has("reserve_rf_no_backup_code") else ""
        if not code:
            return Spare(kind="none", verdict=None, no_backup=None)
        return Spare(kind="none", verdict=None,
                     no_backup=cast(NoBackupWhy, code) if code in _NO_BACKUP else _NO_BACKUP_OTHER)

    @staticmethod
    def _virtual(slot: int) -> _Virtual:
        # интерфейсы виртуальных слотов — имена тел в момент вызова (имя линка пары ставит сборка прежнего пути)
        if slot == rfzone.RF_SPARE_ID:
            return _Virtual(id=slot, link_if=str(rfzone.RF_SPARE_IF))
        if slot == rfpeer_slot.RF_PEER_ID:
            return _Virtual(id=slot, link_if=str(rfpeer_slot.RF_PEER_IF or ""))
        return _Virtual(id=slot, link_if="")

    # ── экраны раздела «🛟 Резерв» и роли администратора второго сервера ──────
    # Сборщики экранов — тела сервера (и гостевого экземпляра); у сборки над одной базой (снимок
    # копии) бота нет, и экраны у неё не спрашивают.
    def unpaired(self) -> Section:
        return _screens.unpaired(self.ns)

    def card(self) -> Card | None:
        return _screens.card(self.ns)

    def dns(self) -> DnsScreen:
        return _screens.dns(self.ns)

    def emergency(self) -> Emergency:
        return _screens.emergency(self.ns)

    def pairing(self) -> Pairing:
        return _screens.pairing(self.ns)

    def peer_admin(self) -> PeerAdmin:
        return _screens.peer_admin(self.ns)

    def code_prompt(self) -> CodePrompt:
        return _screens.code_prompt(self.ns)

    def self_admin(self) -> bool:
        return bool(self.ns.reserve_self_peer_admin())

    def peer_admin_opened(self) -> None:
        """Аккаунт того, кто действует, — аккаунт чата (поставщик привязок описателя администратора):
        тело запоминает его, только если он среди привязок роли; иной актор — ничего."""
        provider, _, subject = str(call_actor() or "").partition(":")
        if provider == idwire.PROVIDER and subject.isdigit():
            self.ns.reserve_peer_admin_opened(int(subject))

    # ── действия раздела «🛟 Резерв» (acts) ───────────────────────────────────
    def toggles(self) -> Toggles:
        return self.acts.toggles()

    def ready_put(self, on: bool) -> ReadyPut:
        return self.acts.ready_put(on)

    def rf_mine_put(self, on: bool, now: bool = False) -> None:
        self.acts.rf_mine_put(on, now)

    def return_put(self, immediate: bool) -> None:
        self.acts.return_put(immediate)

    def code_show(self) -> CodeShown:
        return self.acts.code_show()

    def code_shown(self) -> None:
        self.acts.code_shown()

    def code_renew(self) -> CodeShown:
        return self.acts.code_renew()

    def code_mail(self) -> CodeMailed:
        return self.acts.code_mail()

    def dns_provider_next(self) -> None:
        self.acts.dns_provider_next()

    def dns_token_put(self, token: str) -> None:
        self.acts.dns_token_put(token)

    def dns_check(self) -> DnsCheck:
        return self.acts.dns_check()

    def invite(self) -> Invited:
        return self.acts.invite()

    def invite_message_put(self, chat: int, message: int) -> None:
        self.acts.invite_message_put(chat, message)

    def pair_code(self, text: str) -> PairCode:
        return self.acts.pair_code(text)

    def invite_cancel(self, pid: str = "") -> Cancelled:
        return self.acts.invite_cancel(pid)

    def accept_check(self, token: str) -> AcceptInfo:
        return self.acts.accept_check(token)

    def accept_go(self, token: str, rf_via_mine: bool) -> Accepting:
        return self.acts.accept_go(token, rf_via_mine)

    def unpair(self) -> str:
        return self.acts.unpair()

    # ── ход переезда, возврат, пульт, ожидание правок, гостевой экземпляр ────
    def move_ask(self) -> MoveAsk:
        return _moves.move_ask(self.ns)

    def move(self, chat: int, message: int) -> MoveLive:
        return _moves.move(self.ns, chat, message)

    def return_ask(self) -> ReturnAsk:
        return _moves.return_ask(self.ns)

    def return_start(self) -> None:
        _moves.return_start(self.ns, self.executor)

    def force_ask(self) -> ForceAsk:
        return _moves.force_ask(self.ns)

    def force(self, seen: Delivery | None) -> None:
        _moves.force(self.ns, self.executor, seen)

    def evict_ask(self) -> EvictAsk:
        return _moves.evict_ask(self.ns)

    def evict(self) -> None:
        _moves.evict(self.ns, self.executor)

    def pult_give(self) -> None:
        _moves.pult_give(self.ns, self.executor)

    def c9_wait(self) -> C9Screen:
        return _moves.c9_wait(self.ns)

    def c9_drop(self) -> bool:
        return _moves.c9_drop(self.ns, self.executor)

    def rearm_ask(self) -> RearmAsk:
        return _moves.rearm_ask(self.ns)

    def rearm(self) -> Rearmed:
        return _moves.rearm(self.ns, self.executor)

    def guest_card(self) -> GuestCard:
        return _moves.guest_card(self.ns)

    def guest_back(self) -> None:
        _moves.guest_back(self.executor)

    # ── прежним вызывающим своего процесса ────────────────────────────────────
    def away_refused(self) -> tuple[AwayVerdict, ServiceError | None]:
        """Код отказа и сам отказ тела как есть. Прежние вызывающие показывают его
        слова и смотрят на его класс (отказ с разметкой), а подмена тела на экземпляре
        приносит свои слова — договорный код их не несёт. Порядок прежний: тело
        отказа, затем — чей отказ (мои пользователи у второго сервера или его у меня)
        и имя второго сервера; без отказа — ни того, ни другого."""
        ns = self.ns
        if not self._has("reserve_refuse_if_away"):
            return AwayVerdict(why=None, peer=""), None
        try:
            ns.reserve_refuse_if_away()
        except ServiceError as e:
            why: Literal["away", "hosting"] = "away" if ns.reserve_away() else "hosting"
            return AwayVerdict(why=why, peer=str(ns.reserve_peer_name() or "")), e
        return AwayVerdict(why=None, peer=""), None

    def section(self, gw: Any) -> dict[str, Any] | None:
        """Раздел `reserve` документа по строке слота, словарём, отказ тела — как есть.
        Документ собирает разделы по одному и отказ одного другому не мешает; ответ
        договора (оба раздела разом, по номеру) звал бы оба тела на каждый раздел, а
        тело этого раздела может спросить адрес второго сервера у резолвера."""
        if not self._has("gwcfg_reserve"):
            return None
        got: dict[str, Any] | None = self.ns.gwcfg_reserve(gw)
        return got

    def quorum(self, gw: Any) -> dict[str, Any] | None:
        """Раздел `quorum` — так же, как `section`."""
        if not self._has("gwcfg_quorum"):
            return None
        got: dict[str, Any] | None = self.ns.gwcfg_quorum(gw)
        return got

    def snapshot_in(self, slot: int, quo: Any) -> None:
        """Поле `quo` снимка шлюза как есть. Взгляда в нём может не быть (пустое слово:
        голосующий шлюза ещё не решил) при отданной точке ключа — её отметку тело
        берёт и тогда; взгляд договора (`GwView.view`) пустым не бывает."""
        if self._has("reserve_quorum_snapshot_in"):
            self.ns.reserve_quorum_snapshot_in(slot, quo)
