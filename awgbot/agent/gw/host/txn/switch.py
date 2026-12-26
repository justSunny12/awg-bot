"""switch.py — постановка конфига линка как есть, линк сопряжения с карантином, полная обвязка после сопряжения.

Конфиг линка смены ключей (переход, возврат прежних) ставится как пришёл, под замком применения с ожиданием: юнит
обвязки и транзакции документа идут тем же скриптом, и посреди применения линк оказался бы на смеси двух
конфигов — постановка ждёт конца идущего применения этого процесса; обвязку у службы хоста держит чужой прогон —
`busy{applying}`, смена ключей повторит шаг. Шлюз в сопряжении (юнита обвязки ещё нет): подсеть пользователей и
соседи для проверки скрипта — из самого конфига (`envmap.join_env`).

Исход постановки, которого агенту не узнать (срок вызова вышел, вызов оборвался, служба хоста не ответила по
существу), — `retry{unknown}`, а не отказ: служба хоста — отдельный процесс, и конфиг мог встать. Скрипт снят по
сроку — тоже `retry{unknown}`, но по другой причине: служба хоста сняла его всей группой, что он успел, осталось на
хосте (конфиг мог лечь, линк — быть опущен), а отката внутри постановки нет — живое сверяет вызывающий. «Не встало,
прежний на месте» (`failed`) — только когда это известно: скрипт отказал и вернул прежний (`link_refused`) либо служба
хоста отказала до прогона скрипта (`link_not_run`: отвергла конфиг или скрипт не запускался) — вызывающему это
разные причины: линк на новом конфиге не поднялся против «служба хоста не взялась».

Отпечаток стоящего конфига линка в фактах такта постановка правит сама: встал отличающийся — новый, исход не узнан —
«не узнать» до следующего обхода; «не встало» — прежний.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host import lock as lk
from awgbot.agent.gw.host._host import Rig
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import APPLYING, INSTALL_WAIT_S, Applied
from awgbot.agent.gw.host.probe import Prober
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.gw.host.txn.envlink import EnvLink, known, ran_text, why_of
from awgbot.agent.gw.host.txn.linkback import conf_print, stamped
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import EnvPut, LinkConf
from awgbot.core.link.model import Conf, GwEnv
from awgbot.proto.types import Port, sys_text

log = logging.getLogger("awgbot.gateway")


class Switch:
    def __init__(self, *, rig: Rig, reasserter: Reasserter, prober: Prober, envlink: EnvLink, facts: Facts) -> None:
        self._rig: Final = rig
        self._facts: Final = facts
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
            got = self._switch(lines, extra)
            # под замком, как у прочих транзакций: ждавшая замок транзакция иначе успела бы записать свой отпечаток
            # раньше, и этот лёг бы поверх
            if got.state == "retry":                    # только `unknown`: конфиг мог встать
                self._facts.link_printed(None)
            elif got.state == "ok" and got.changed:
                self._facts.link_printed(conf_print(conf.conf))
            return got
        finally:
            self._rs.lock.release()

    def _switch(self, lines: Conf, extra: GwEnv | None) -> Applied:
        """Постановка под замком применения вызывающего."""
        try:
            ran = self._rig.gw_link_apply(lines, self._envlink.iface_nets(), extra)
        except HostRefused as e:
            if e.refusal.code == "busy":
                raise lk.busy(APPLYING) from None
            if later(e.refusal):
                raise
            if known(e.refusal):
                return Applied("failed", (), None, "link_not_run", why_of(e.refusal))
            log.warning("gateway: исход постановки конфига линка неизвестен: %s", e)
            return Applied("retry", (), None, "unknown", why_of(e.refusal))
        if ran.end == "timeout":
            log.warning("gateway: скрипт снят по сроку посреди постановки конфига линка, что успел — осталось: %s",
                        ran.text[-200:])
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
            ran = self._rig.gw_join(lines, channel_port)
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
            ran = self._rig.gw_join_finish(channel_port, extra, INSTALL_WAIT_S)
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
            return Applied("failed", (), None, "reassert", ran_text(ran))   # строку журнала пишет зовущий
        self._prober.forget()
        return Applied("ok", tuple(k for k in envmap.FIELD if k in env), None)


__all__ = ["Switch"]
