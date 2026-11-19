"""envlink.py — транзакция env + link: строки юнита обвязки и конфиг линка одним шагом, проба, откат.

Подсети соседей и подсеть пользователей живут и в юните, и в `AllowedIPs` конфига линка: применять их порознь
значит снова получить «зелёная сверка при неработающем доступе». Поэтому env и link — одна транзакция: юнит,
конфиг линка, проба рукопожатия (только после перезапуска линка), перевыставление; отказ на любом шаге — юнит
прежними строками, прежний конфиг линка, перевыставление.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Callable, Final, Literal, TypeVar

from awgbot.agent.gw.host import lock as lk
from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import (ACTIVATING, APPLYING, LINK_PROBE_S, UNIT_WAIT_S, Applied, ApplyHow, ApplyWhy,
                                        Reasserted)
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import Store
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefusal, HostRefused, later
from awgbot.agent.wire.gwchan import prints, wgconf
from awgbot.agent.wire.gwchan.doc import LINK_CONTRACT, EnvKey, EnvPut, LinkConf
from awgbot.core.link.model import Conf, GwEnv, GwEnvPut
from awgbot.core.model import Ran
from awgbot.proto.types import Net4, sys_text

log = logging.getLogger("awgbot.gateway")
H = TypeVar("H")

FRESH_S: Final = 60                    # рукопожатие моложе — линк жив
PROBE_POLL_S: Final = 3                # опрос рукопожатия в пробе
SETTLE_BEFORE_S: Final = 120           # юнит в `activating` до начала транзакции ждём столько, дальше — «занято»

Changed = tuple[EnvKey | Literal["link"], ...]


def stamped(conf: Conf) -> Conf:
    """Конфиг со штампом контракта линка: второй рубеж скрипта принимает только его (прежний мог стоять без)."""
    return conf if conf.stamp else dataclasses.replace(conf, stamp=LINK_CONTRACT)


def why_of(r: HostRefusal) -> str:
    return sys_text(f"{r.op}: {r.code} {r.why} {r.detail}".strip())


class EnvLink:
    def __init__(self, *, host: Host, store: Store, reasserter: Reasserter, prober: Prober, clock: Clock,
                 monotonic: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._host: Final = host
        self._clock: Final = clock
        self._store: Final = store
        self._rs: Final = reasserter
        self._prober: Final = prober
        self._monotonic: Final = monotonic
        self._sleep: Final = sleep

    # ── общее ───────────────────────────────────────────────────────────────
    def iface_nets(self) -> tuple[Net4, ...]:
        """Подсети интерфейса шлюза по умолчанию — с ними `AllowedIPs` линка пересекаться не вправе; тот же список
        уходит второму рубежу (скрипту). Не прочитать — правило без этой части."""
        try:
            dev = self._host.default_route().dev
            return tuple(self._host.link_routes(str(dev)))[:16] if dev else ()
        except HostRefused:
            return ()

    def probe_link(self, link_if: str, since: float) -> bool:
        """После перезапуска линка — до `LINK_PROBE_S` ждём свежее рукопожатие не раньше перезапуска (`since` —
        момент по часам стены перед постановкой): рукопожатие прежнего конфига — не довод, что новый поднялся."""
        deadline = self._monotonic() + LINK_PROBE_S
        while True:
            hs, age = reads.handshake(self._host, link_if, self._clock, FRESH_S)
            if hs == "fresh" and age is not None and self._clock.now().timestamp() - int(age) >= int(since):
                return True
            if self._monotonic() >= deadline:
                return False
            self._sleep(PROBE_POLL_S)

    def tidy(self) -> None:
        """Прежний конфиг линка (внутри ключ линка и PSK) после фиксации или отката не нужен."""
        self._store.link_prev_drop()

    def rollback(self, before: GwEnvPut | None, prev: Conf | None, nets: tuple[Net4, ...], *,
                 reassert: bool = True) -> None:
        """Откат: сначала юнит прежними строками (второй рубеж сверяет прежний конфиг линка с окружением юнита —
        оно обязано быть прежним), затем прежний конфиг линка, затем перевыставление. Каждый шаг — сам по себе:
        отказ первого (служба хоста занята) не должен оставить линк на новом, не поднявшемся конфиге."""
        if before is not None and before.changed:
            try:
                self._host.gw_env_put(before.prev, before.dropped)
            except HostRefused as e:
                log.warning("gateway: откат конфигурации: строки юнита не возвращены: %s", e)
        if prev is not None:
            try:
                got = self._host.gw_link_apply(prev, nets, None)
                if got.end != "ok":
                    log.warning("gateway: прежний конфиг линка не вернулся: %s %s", got.why, got.text[-200:])
            except HostRefused as e:
                log.warning("gateway: откат конфигурации: прежний конфиг линка не возвращён: %s", e)
        if reassert and ((before is not None and before.changed) or prev is not None):
            back = self._rs.run()
            if back.state != "done":
                log.warning("gateway: откат конфигурации: обвязка не перевыставлена: %s %s", back.state, back.why)
        self.tidy()

    # ── транзакция ──────────────────────────────────────────────────────────
    def apply(self, put: EnvPut, link: LinkConf | None) -> Applied:
        """Строки юнита и (если прислан и отличается) конфиг линка одной транзакцией — см. шапку. Замок применения —
        без ожидания: идёт применение (другой документ, транзакция аплинка, перевыставление) — `busy{applying}`."""
        keys = envmap.changes(put, self._unit_now())
        link_new = link is not None and bool(link.conf.strip()) and self._link_differs(link.conf)
        tail: tuple[Literal["link"], ...] = ("link",) if link_new else ()
        changed: Changed = keys + tail
        if not changed:
            return Applied("ok", (), "unchanged")
        if not self._rs.lock.acquire(blocking=False):
            raise lk.busy(APPLYING)                         # идёт применение — ничего не тронуто, документ придёт снова
        try:
            return self._apply_locked(put, link, keys, link_new, changed)
        finally:
            self._rs.lock.release()

    def _unit_now(self) -> GwEnv:
        """Строки юнита для сравнения. Служба хоста не ответила — отказ операции общей формы: ничего не тронуто.
        Юнит не прочитан по существу (`failed`: файл не читается) — «строк нет»: изменилось всё, пишутся все ключи
        (иначе повреждённый юнит не починить никогда); юнита нет или строки не по форме — служба хоста уже
        отдаёт их незаданными."""
        try:
            return self._host.gw_env()
        except HostRefused as e:
            if e.refusal.code != "failed":
                raise
            log.warning("gateway: строки юнита обвязки не прочитаны (%s) — пишу все", e)
            return GwEnv()

    def _apply_locked(self, put: EnvPut, link: LinkConf | None, keys: tuple[EnvKey, ...], link_new: bool,
                      changed: Changed) -> Applied:
        host = self._host
        if self._rs.settled(SETTLE_BEFORE_S) == "activating":
            raise lk.busy(ACTIVATING)
        before: GwEnvPut | None = None
        if keys:
            try:
                patch, drop = envmap.patch_of(put, keys)
                before = host.gw_env_put(patch, drop)
            except ValueError as e:
                return _failed(changed, None, "unit_write", str(e))
            except HostRefused as e:
                if e.refusal.code == "busy":
                    raise lk.busy(APPLYING) from None       # замок обвязки занят — документ придёт снова
                if later(e.refusal):
                    raise
                return _failed(changed, None, "unit_write", why_of(e.refusal))
        how: ApplyHow = "unchanged"
        nets = self.iface_nets()
        prev: Conf | None = None
        if link_new and link is not None:
            try:
                prev = host.gw_link_get("link")
                if prev is not None:
                    prev = stamped(prev)
                    self._store.link_prev_put(wgconf.from_lines(prev))
                conf = stamped(wgconf.to_lines(link.conf, "link"))
            except (HostRefused, wgconf.WgConfError) as e:
                self.rollback(before, None, nets)
                return _failed(changed, None, "link_write", _text(e))
            since = self._clock.now().timestamp()
            try:
                ran = host.gw_link_apply(conf, nets, None)
            except HostRefused as e:
                if e.refusal.code == "busy":
                    # прогон линка не начат (обвязку держит чужой прогон или транзакция аплинка): возвращать линк
                    # и перевыставлять незачем — только строки юнита, если они уже записаны (прежний текст байт в
                    # байт — обвязка стоит по нему же); документ придёт снова
                    self.rollback(before, None, nets, reassert=False)
                    if before is not None and before.changed:
                        return Applied("retry", changed, None, "busy", why_of(e.refusal))
                    raise lk.busy(APPLYING) from None       # юнит не трогали — ничего не тронуто
                self.rollback(before, prev, nets)
                return _failed(changed, None, "link_refused", why_of(e.refusal))
            if ran.end != "ok" or ran.how is None:
                log.warning("gateway: конфиг линка с сервера не применился: %s %s", ran.why, ran.text[-300:])
                self.rollback(before, prev, nets)
                return _failed(changed, None, "link_refused", ran_text(ran))
            how = ran.how
            # проба — сразу после перезапуска линка, до ожидания юнита: конфиг линка — не юнит, и его откат —
            # не «перезапуск поверх идущего задания»
            if how == "restarted" and not self.probe_link(reads.link_if(reads.env(host)), since):
                log.warning("gateway: линк на новом конфиге не поднялся за %s с — откатываю", LINK_PROBE_S)
                self.rollback(before, prev, nets)
                return _failed(changed, how, "no_handshake", "")
        self._rs.mark()
        got = self._rs.run()
        if got.state == "timeout":
            log.warning("gateway: конфигурация с сервера применяется дольше обычного: %s", got.detail)
            state = self._rs.settled(UNIT_WAIT_S)
            if state == "activating":
                return Applied("retry", changed, how, "still_applying")
            got = Reasserted("done") if state == "active" else got
        if got.state == "done":
            self._prober.forget()
            self.tidy()
            return Applied("ok", changed, how)
        log.warning("gateway: конфигурация с сервера не применилась (%s %s) — откатываю", got.why, got.detail)
        self.rollback(before, prev, nets)
        return _failed(changed, how, "reassert", got.detail or got.why)

    def _link_differs(self, text: str) -> bool:
        try:
            now = self._host.gw_link_get("link")
        except HostRefused:
            return True                                     # не прочитан — сравнивать не с чем: ставим
        return prints.link_print(text) != prints.link_print(wgconf.from_lines(now) if now is not None else "")


def _text(e: Exception) -> str:
    if isinstance(e, HostRefused):
        return why_of(e.refusal)
    return sys_text(str(e))


def ran_text(ran: Ran[H]) -> str:
    """Код причины и хвост вывода исполнителя — текстом системы (решений по нему нет)."""
    return sys_text(f"{ran.why or ran.end} {ran.text}".strip())


def _failed(changed: Changed, how: ApplyHow | None, why: ApplyWhy, detail: str) -> Applied:
    return Applied("failed", changed, how, why, sys_text(detail))


__all__ = ["EnvLink", "FRESH_S", "SETTLE_BEFORE_S", "ran_text", "stamped", "why_of"]
