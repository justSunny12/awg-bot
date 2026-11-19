"""watch.py — такт `gw.channel.watch` (будится коммитом `gw.host`): линк ожил — переподключиться, порт канала в юните
сменился — переподключиться на новый, конфига линка нет — погасить клиента.

Линк лёг и поднялся. Жёсткая перезагрузка сервера не шлёт FIN, а канал в простое сам ничего не отправляет и RST не
получит: сессия висела бы «открытой» днями. Линк, который лёг и поднялся, значит, что прежней сессии на той стороне
нет наверняка: открытая сессия рвётся (переподключение — обычной паузой), а пауза без сессии будится сразу и счёт
пауз — с начала. Ноль пакетов сверх того, что и так идёт.

Конфиг линка пропал. Есть ли он, такт узнаёт из несекретных фактов последнего обхода `gw.host`
(`plumbing().contract` и `link_print`: оба пусты — конфига нет, оба `None` — не прочитан); секретный конфиг ради
«есть ли он» не читается. Мгновение — это перезапись (документ с сервера, смена ключей): сессию не трогаем. Дольше
`LINK_GONE_S` — обвязку сняли: сессия закрыта, клиент не стучится в несуществующий линк. Конфиг вернулся (шлюз
подключили снова командой — без перезапуска агента) — клиент поднимается и подключается сразу, как только обход это
увидел. Конфиг не прочитан — «не узнать» не равно «нет»: счёт не начинается и не сбрасывается.

Порт канала сменился. Документ сервера поменял порт канала в юните обвязки (сервер какое-то время слушает оба):
открытая сессия на прежнем порту закрывается, новая попытка — сразу на новый (`reconnect`). Сверяется только сессия,
чей порт взят из юнита; сессия сопряжения идёт на порт из токена и юнитом не меряется. Юнит не прочитан — ничего.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.channel._ctx import Ctx
from awgbot.agent.gw.channel.model import LINK_GONE_S
from awgbot.agent.wire.gwchan.link import DEFAULT_PORT
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.channel")


class Watch:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def tick(self) -> Moment | None:
        later = self._conf()
        self._link()
        self._port()
        return later

    def _conf(self) -> Moment | None:
        ctx = self._ctx
        live = ctx.live
        try:
            plumbing = ctx.host.plumbing()
        except Exception as e:                            # noqa: BLE001 — не узнать ≠ нет
            log.debug("канал линка: обвязка не прочитана: %s", e)
            return None
        if plumbing.contract is None and plumbing.link_print is None:
            return None                                   # конфиг линка последний обход не прочитал — не узнать ≠ нет
        # несекретные факты того же чтения конфига: штамп или отпечаток есть — конфиг стоит (без штампа, но
        # разбирается — тоже стоит; со штампом, но не разбирается — тоже)
        present = bool(plumbing.contract) or bool(plumbing.link_print)
        if present:
            live.gone_since = None
            if live.retired:
                live.retired = False
                log.info("канал линка: конфиг линка снова на месте — клиент канала поднят")
                live.kick.set()
            return None
        if live.retired:
            return None
        now = ctx.monotonic()
        if live.gone_since is None:
            live.gone_since = now
            return ctx.clock.after(LINK_GONE_S + 1)
        gone = now - live.gone_since
        if gone < LINK_GONE_S:
            return ctx.clock.after(int(LINK_GONE_S - gone) + 1)
        live.retired = True
        log.info("канал линка: конфига линка нет %d мин — обвязку сняли, клиент канала гашу", int(gone // 60))
        sess = live.sess
        if sess is not None:
            sess.close()
        return None

    def _link(self) -> None:
        ctx = self._ctx
        live = ctx.live
        try:
            alive = bool(ctx.host.link().alive)
        except Exception as e:                            # noqa: BLE001 — не узнать: прежнее «был ли жив» остаётся
            log.debug("канал линка: линк не прочитан: %s", e)
            return
        was, live.link_ok = live.link_ok, alive
        if was is False and alive:
            sess = live.sess
            if sess is not None:
                log.info("канал линка: линк восстановился — переподключаюсь")
                sess.close()
            else:
                live.kick.set()

    def _port(self) -> None:
        ctx = self._ctx
        live = ctx.live
        sess = live.sess
        if sess is None or not live.port_env or live.port is None:
            return
        try:
            port = ctx.host.env().channel_port
        except Exception as e:                            # noqa: BLE001 — не узнать: сессию не трогаем
            log.debug("канал линка: порт канала из юнита не прочитан: %s", e)
            return
        want = int(port) if port else DEFAULT_PORT
        if want != live.port and live.sess is sess:
            log.info("канал линка: порт канала сменился (%s → %s) — переподключаюсь", live.port, want)
            live.redial()


__all__ = ["Watch"]
