"""ops.py — действия раздела «🛟 Резерв» над нынешними телами резерва.

Тела — методы пространства имён резерва (`ns`, объект сервисов прежнего слоя): действие зовёт тело
по имени в момент вызова, а то, что прежде делал вокруг вызова экран бота, делает здесь же:
- тумблер готовности: недостающие пакеты гостевой зоны — на установку в фоне, слово `st` второму
  серверу; «Шлюзы для резерва» из диалога эпизода — согласие пересчитать сразу;
- приглашение и принятие: живое сообщение запоминается, канал пары поднимается; код сопряжения и
  отмена — шаги канала пары (верный код, неверный, закрыто, срок); удаление пары — слово «gone»
  второму серверу до снятия и канал прочь после.

Канал пары живёт в цикле событий процесса бота, а действие исполняется в потоке исполнителя: шаги
канала — портом `pair_steps`, который канал ставит на пространство имён при подъёме (`PairSteps`).
Порта нет (канал ещё не поднимался, сборка без канала) — шагов нет, как прежде без канала: слово не
ушло, сессии нет.

Аварийный код отдаётся только актору-администратору (политика) и показывается один раз: действия
показа, смены и письма помечены секретом — ответ под ключом повтора не хранится. Отметку «код
показан» бот ставит отдельным действием, когда сообщение с кодом ушло.
"""
from __future__ import annotations

import logging
from typing import Any, Final, Protocol, cast

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve.acts.model import (FOREIGN, GONE, MAIL, NO_CODE, SAID, SAID_HTML, UNWRITABLE, AcceptInfo,
                                             Accepting, Cancelled, CodeMailed, CodeShown, DnsCheck, InviteMsg, Invited,
                                             PairCode, PairCodeResult, PairRole, ReadyPut, Toggles)
from awgbot.agent.reserve.model import NO_PAIR
from awgbot.agent.reserve.move.away import RETURN_KEY, return_mode
from awgbot.common import settings
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.services")

# Причина нового поколения ключа по кнопке — словами в отметке ключей (её показывает карточка) и в
# сообщении с новым кодом
RENEW_WHY: Final = "по кнопке «🔄 Сменить код»"
_RESULTS: Final = frozenset({"format", "wait", "gone", "expired", "wrong", "refused", "ok"})


class PairSteps(Protocol):
    """Шаги канала пары из потока исполнителя: каждый идёт в цикле канала, поток ждёт его итога (кроме
    `send` с `wait=False` и `wake`). Цикла нет или шаг не уложился в срок — шага нет."""

    def ensure(self) -> bool:
        """Поднять сторону канала по роли в паре или в сопряжении; `False` — не поднялся."""

    def send(self, kind: str, body: dict[str, Any] | None, *, wait: bool) -> bool:
        """Слово второй стороне; `wait=False` — поставить в цикл и не ждать (ответ — поставлено ли)."""

    def accepted(self) -> None: ...

    def wrong(self, left: int) -> None: ...

    def close(self, why: str, notify: bool) -> None: ...

    def wake(self) -> None: ...

    def shutdown(self) -> None: ...


def said(e: ServiceError) -> ApiError:
    """Отказ тела словами — кодом со словами в данных: размеченные HTML отдельно, у бота их показ свой."""
    return ApiError("failed", {"why": SAID_HTML if getattr(e, "html", False) else SAID, "detail": str(e)})


def _ref(v: Any) -> list[int]:
    return [int(x) for x in v] if isinstance(v, (list, tuple)) and len(v) == 2 else []


def invite_msg(st: Any) -> InviteMsg:
    """Запись приглашения (`rsv_invite`) — полями живого сообщения."""
    d = st if isinstance(st, dict) else {}
    return InviteMsg(id=str(d.get("id") or ""), state=str(d.get("state") or ""), expires=str(d.get("expires") or ""),
                     endpoints=[str(a) for a in d.get("endpoints") or []], sessions=int(d.get("sessions") or 0),
                     old_peer_version=str(d.get("old_peer_version") or ""),
                     old_peer_name=str(d.get("old_peer_name") or ""), msg=_ref(d.get("msg")))


class Acts:
    """Действия раздела над пространством имён резерва `ns`."""

    def __init__(self, ns: Any) -> None:
        self.ns: Final = ns

    def _steps(self) -> PairSteps | None:
        return cast("PairSteps | None", getattr(self.ns, "pair_steps", None))

    def _ensure(self) -> None:
        steps = self._steps()
        if steps is None or not steps.ensure():
            log.warning("резерв: канал пары не поднят")

    @staticmethod
    def _put(key: str, value: object) -> None:
        try:
            settings.set_value(key, value)
        except settings.SettingsWriteError as e:
            raise ApiError("failed", {"why": UNWRITABLE, "detail": str(e)}) from None

    # ── тумблеры и рычаг ──────────────────────────────────────────────────────
    def toggles(self) -> Toggles:
        ns = self.ns
        paired = bool(ns.reserve_paired())
        rfv = dict(ns.reserve_rfpeer_view() or {}) if hasattr(ns, "reserve_rfpeer_view") else {}
        ep = rfv.get("peer_use") or {}
        dns_set = (str(ns.reserve_dns_provider()) != "manual") if hasattr(ns, "reserve_dns_provider") else False
        return Toggles(paired=paired, peer=str(ns.reserve_peer_name() or "") if paired else "",
                       ready=settings.get_bool("reserve.ready", False),
                       rf_mine=settings.get_bool("reserve.rf_via_mine", True), ret_immediate=return_mode() == "immediate",
                       rf_use=bool(rfv.get("use")), rf_peer_use=str(ep.get("since") or "") if ep else None,
                       dns_set=dns_set, unpair_why=str(ns.reserve_unpair_check() or ""))

    def ready_put(self, on: bool) -> ReadyPut:
        """Запись тумблера; включение — пакеты зоны в фоне (их строка — тумблеру); слово `st` второму
        серверу — в цикл канала, без ожидания: ответ человеку его не ждёт."""
        ns = self.ns
        self._put("reserve.ready", bool(on))
        tools = str(ns.reserve_tools_ensure() or "") if on else ""
        busy = "" if on else str(ns.reserve_busy() or "")
        steps = self._steps()
        if steps is not None:
            steps.send("st", ns.reserve_st_body(), wait=False)
        return ReadyPut(tools=tools, busy=busy)

    def rf_mine_put(self, on: bool, now: bool) -> None:
        self._put("reserve.rf_via_mine", bool(on))
        if now and not on and hasattr(self.ns, "reserve_rfpeer_offer_now"):
            self.ns.reserve_rfpeer_offer_now()            # согласие снято сразу: правило, файервол, st

    def return_put(self, immediate: bool) -> None:
        self._put(RETURN_KEY, "immediate" if immediate else "button")

    # ── аварийный код ─────────────────────────────────────────────────────────
    def _code(self, why: str = "") -> CodeShown:
        code = str(self.ns.reserve_code() or "")
        if not code:
            raise ApiError("failed", {"why": NO_CODE})
        email = bool(self.ns.email_configured()) if hasattr(self.ns, "email_configured") else False
        return CodeShown(code=code, email=email, why=why)

    def code_show(self) -> CodeShown:
        return self._code()

    def code_shown(self) -> None:
        self.ns.reserve_code_shown()

    def code_renew(self) -> CodeShown:
        ns = self.ns
        if not ns.reserve_paired():
            raise ApiError("failed", {"why": NO_PAIR})
        try:
            ns.reserve_new_generation(RENEW_WHY)
        except ServiceError as e:
            raise said(e) from None
        return self._code(RENEW_WHY)

    def code_mail(self) -> CodeMailed:
        ns = self.ns
        code = str(ns.reserve_code() or "")
        if not code:
            raise ApiError("failed", {"why": NO_CODE})
        errors: tuple[type[Exception], ...] = (ServiceError, *getattr(ns, "email_errors", ()))
        try:
            addr = str(ns.email_send_reserve_code(code) or "")
        except errors as e:
            raise ApiError("failed", {"why": MAIL, "detail": str(e)}) from None
        return CodeMailed(code=code, addr=addr)

    # ── «🌐 DNS-запись» ───────────────────────────────────────────────────────
    def dns_provider_next(self) -> None:
        """Следующий провайдер по кругу: «вручную», затем провайдеры с API."""
        from awgbot.agent.reserve.record.dns import PROVIDERS
        cur = str(self.ns.reserve_dns_provider())
        nxt = PROVIDERS[(PROVIDERS.index(cur) + 1) % len(PROVIDERS)] if cur in PROVIDERS else PROVIDERS[0]
        try:
            self.ns.reserve_dns_set_provider(nxt)
        except ServiceError as e:
            raise said(e) from None

    def dns_token_put(self, token: str) -> None:
        try:
            self.ns.reserve_dns_set_token(token)
        except ServiceError as e:
            raise said(e) from None

    def dns_check(self) -> DnsCheck:
        res = dict(self.ns.reserve_dns_check() or {})
        return DnsCheck(ok=bool(res.get("ok")), text=str(res.get("text") or ""))

    # ── приглашение ───────────────────────────────────────────────────────────
    def invite(self) -> Invited:
        try:
            res = self.ns.reserve_invite_issue()
        except ServiceError as e:
            raise said(e) from None
        return Invited(invite=invite_msg(res["state"]), token=str(res["token"]), stale=_ref(res.get("stale")))

    def invite_message_put(self, chat: int, message: int) -> None:
        """Живое сообщение приглашения (или подключения) запомнено — ход сопряжения правит его; затем
        канал пары: слушатель у пригласившего, клиент у принявшего (и сразу в путь)."""
        self.ns.reserve_invite_set_message(int(chat), int(message))
        self._ensure()
        steps = self._steps()
        if steps is not None:
            steps.wake()

    def pair_code(self, text: str) -> PairCode:
        res = dict(self.ns.reserve_pair_code(text) or {})
        word = str(res.get("result") or "")
        result = cast(PairCodeResult, word if word in _RESULTS else "gone")
        left = int(res.get("left") or 0)
        steps = self._steps()
        if steps is not None:
            if result == "expired":
                steps.close("expired", True)
            elif result == "wrong":
                steps.wrong(left)
            elif result == "refused":
                steps.close("code", False)
            elif result == "ok":
                steps.accepted()
        return PairCode(result=result, left=left, invite=None if result == "format" else invite_msg(res.get("st")))

    def invite_cancel(self, pid: str) -> Cancelled:
        """Отмена кнопкой: `pid` — номер приглашения под его сообщением (пусто — кнопка раздела, к
        идущему); не совпал с идущим — кнопка прежнего, идущее не трогается."""
        ns = self.ns
        st = dict(ns.reserve_invite() or {})
        if pid and str(st.get("id") or "") != pid:
            raise ApiError("failed", {"why": FOREIGN})
        if not st.get("id"):
            raise ApiError("failed", {"why": GONE})
        role: PairRole = "acceptor" if st.get("role") == "acceptor" else "inviter"
        if role == "inviter":
            steps = self._steps()
            if steps is not None:
                steps.close("cancel", False)
        else:
            try:
                ns.reserve_invite_cancel("cancel")
            except ServiceError as e:
                raise said(e) from None
            self._ensure()
        return Cancelled(role=role, invite=invite_msg(st))

    # ── принятие ──────────────────────────────────────────────────────────────
    def accept_check(self, token: str) -> AcceptInfo:
        ns = self.ns
        try:
            info = ns.reserve_accept_parse(token)
        except ServiceError as e:
            raise said(e) from None
        tok = info["tok"]
        return AcceptInfo(host=str(tok.host), port=int(tok.pair_port), version=str(tok.version),
                          warn=[str(w) for w in info.get("warn") or []], ask_version=bool(info.get("ask_version")),
                          has_gateway=bool(ns.reserve_has_gateway()))

    def accept_go(self, token: str, rf_via_mine: bool) -> Accepting:
        try:
            st = dict(self.ns.reserve_accept_go(token, bool(rf_via_mine)) or {})
        except ServiceError as e:
            raise said(e) from None
        return Accepting(host=str(st.get("host") or ""))

    # ── удаление пары ─────────────────────────────────────────────────────────
    def unpair(self) -> str:
        """Своя проверка — до слова второй стороне: пока диалог был открыт, мог начаться переезд — слово
        ушло бы, а снятие здесь не состоялось бы, и пара осталась бы половиной. Слово «gone» — с
        ожиданием (до отката линка), канал — прочь после снятия."""
        ns = self.ns
        why = str(ns.reserve_unpair_check() or "")
        if why:
            raise ApiError("failed", {"why": SAID, "detail": why})
        steps = self._steps()
        if steps is not None:
            steps.send("gone", None, wait=True)
        try:
            peer = dict(ns.reserve_unpair() or {})
        except ServiceError as e:
            raise said(e) from None
        if steps is not None:
            steps.shutdown()
        return str(peer.get("name") or "")


__all__ = ["Acts", "PairSteps", "RENEW_WHY", "invite_msg", "said"]
