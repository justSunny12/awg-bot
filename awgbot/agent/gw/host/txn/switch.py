"""switch.py — постановка конфига линка как есть, линк сопряжения с карантином, полная обвязка после сопряжения.

Конфиг линка смены ключей (переход, возврат прежних) ставится как пришёл, под замком применения с ожиданием: юнит
обвязки и транзакции документа идут тем же скриптом, и посреди применения линк оказался бы на смеси двух
конфигов — постановка ждёт конца идущего применения этого процесса; обвязку у службы хоста держит чужой прогон —
`busy{applying}`, смена ключей повторит шаг. Шлюз в сопряжении (юнита обвязки ещё нет): подсеть пользователей и
соседи для проверки скрипта — из самого конфига (`envmap.join_env`).

Исход постановки, которого агенту не узнать (срок вызова вышел, вызов оборвался, служба хоста не ответила по
существу, скрипт снят по сроку), — `retry{unknown}`, а не отказ: служба хоста — отдельный процесс, и конфиг мог
встать; «отказал и вернул прежний» (`failed`) — только когда это известно: скрипт отказал или служба хоста
отвергла конфиг до прогона.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host import lock as lk
from awgbot.agent.gw.host._host import Host
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import APPLYING, INSTALL_WAIT_S, Applied
from awgbot.agent.gw.host.probe import Prober
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.gw.host.txn.envlink import EnvLink, ran_text, stamped, why_of
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import EnvPut, LinkConf
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Port, sys_text

log = logging.getLogger("awgbot.gateway")

# отказы службы хоста, при которых скрипт не запускался: конфиг не встал, прежний на месте
_NOT_RUN: Final = frozenset({"invalid", "denied", "limit", "stale"})


def _known(r: HostRefusal) -> bool:
    """Исход постановки известен — конфиг не встал: служба хоста отвергла его до прогона скрипта (форма, белый
    список, права, предел) или каталога скриптов нет. Прочее (срок, обрыв, внутренний отказ, `failed`) — исход
    неизвестен."""
    return r.code in _NOT_RUN or (r.code == "unavailable" and r.why == "scripts")


class Switch:
    def __init__(self, *, host: Host, reasserter: Reasserter, prober: Prober, envlink: EnvLink) -> None:
        self._host: Final = host
        self._rs: Final = reasserter
        self._prober: Final = prober
        self._envlink: Final = envlink

    def link_switch(self, conf: LinkConf, joining: bool = False) -> Applied:
        try:
            lines = stamped(wgconf.to_lines(conf.conf, "link"))
        except wgconf.WgConfError as e:
            return Applied("failed", (), None, "link_write", sys_text(f"{e.why} {e.where}"))
        extra = envmap.join_env(conf.conf) if joining else None
        self._rs.lock.acquire()                         # идёт применение — смена конфига линка ждёт его конца
        try:
            ran = self._host.gw_link_apply(lines, self._envlink.iface_nets(), extra)
        except HostRefused as e:
            if e.refusal.code == "busy":
                raise lk.busy(APPLYING) from None
            if later(e.refusal):
                raise
            if _known(e.refusal):
                return Applied("failed", (), None, "link_refused", why_of(e.refusal))
            log.warning("gateway: исход постановки конфига линка неизвестен: %s", e)
            return Applied("retry", (), None, "unknown", why_of(e.refusal))
        finally:
            self._rs.lock.release()
        if ran.end == "timeout":
            log.warning("gateway: скрипт снят по сроку посреди постановки конфига линка: %s", ran.text[-200:])
            return Applied("retry", (), None, "unknown", ran_text(ran))
        if ran.end != "ok" or ran.how is None:
            log.warning("gateway: конфиг линка не встал: %s %s", ran.why, ran.text[-200:])
            return Applied("failed", (), None, "link_refused", ran_text(ran))
        return Applied("ok", ("link",) if ran.how != "unchanged" else (), ran.how)

    def quarantine_put(self, conf: LinkConf, channel_port: Port | None) -> Applied:
        """Линк на ключах токена с карантинной таблицей: строки сопряжения нет у сервера — с линка пускают только
        канал."""
        try:
            lines = stamped(wgconf.to_lines(conf.conf, "link"))
        except wgconf.WgConfError as e:
            return Applied("failed", (), None, "link_write", sys_text(f"{e.why} {e.where}"))
        if not self._rs.lock.acquire(blocking=False):
            raise lk.busy(APPLYING)
        try:
            ran = self._host.gw_join(lines, channel_port)
        except HostRefused as e:
            if e.refusal.code == "busy":
                raise lk.busy(APPLYING) from None
            if later(e.refusal):
                raise
            return Applied("failed", (), None, "link_refused", why_of(e.refusal))
        finally:
            self._rs.lock.release()
        if ran.end != "ok":
            log.warning("gateway: линк сопряжения не поднялся: %s %s", ran.why, ran.text[-200:])
            return Applied("failed", (), None, "link_refused", ran_text(ran))
        return Applied("ok", ("link",), "restarted")

    def install(self, channel_port: Port | None, env: EnvPut) -> Applied:
        """Полная обвязка после сопряжения заданием службы хоста (на свежем хосте ставит пакеты — минуты): итог
        ждём до `INSTALL_WAIT_S`. Срок вышел — задание доработает само: `retry`."""
        try:
            extra = envmap.env_of(env)
        except ValueError as e:
            return Applied("failed", (), None, "unit_write", sys_text(str(e)))
        if not self._rs.lock.acquire(blocking=False):
            raise lk.busy(APPLYING)
        try:
            ran = self._host.gw_join_finish(channel_port, extra, INSTALL_WAIT_S)
        except HostRefused as e:
            if e.refusal.code == "busy":
                raise lk.busy(APPLYING) from None
            if e.refusal.code == "timeout":
                return Applied("retry", (), None, "still_applying")
            if later(e.refusal):
                raise
            return Applied("failed", (), None, "reassert", why_of(e.refusal))
        finally:
            self._rs.lock.release()
        if ran.end == "timeout":
            return Applied("retry", (), None, "still_applying")
        if ran.end != "ok":
            log.warning("gateway: обвязка после сопряжения не встала: %s %s", ran.why, ran.text[-200:])
            return Applied("failed", (), None, "reassert", ran_text(ran))
        self._prober.forget()
        return Applied("ok", tuple(k for k in envmap.FIELD if k in env), None)


__all__ = ["Switch"]
