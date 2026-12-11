"""watch.py — такт `gw.channel.watch` (будится коммитом `gw.host` и своим моментом): сервер долго молчит — проба,
порт канала в юните сменился — переподключиться на новый, конфига линка нет — погасить клиента. Коммит «данные»
`gw.host` даёт, только когда сменились штамп или отпечаток конфига линка либо порт канала в юните — ровно то, что
такт читает; такт монитора без таких перемен его не будит, а проба жизни сервера тянется своим моментом. Первый
запуск — на старте процесса (расписание `OnStart`): память такта у нового процесса пуста, а выжимка `gw.host` в
базе пережила перезапуск, и коммита о ней не будет.

Проба жизни сервера. Жёсткий отказ сервера (питание, сброс ВМ) не шлёт FIN, а канал в простое сам ничего не
отправляет и RST не получит: сессия висела бы «открытой», а сервер, поднявшись, ждал бы шлюз, который считает себя на
связи. Сервер молчит в открытой обычной сессии дольше порога (`PROBE_QUIET_S` со сдвигом ±40 %) — шлюз шлёт `ping`;
ответом считается любое слово сервера (отметку ставит цикл чтения после проверки конверта). Слово было — проба снята,
порог тянется заново; за `PONG_S` ни слова — сессия закрыта, переподключение — первой паузой лестницы. Сессию
сопряжения проба не меряет (сервер разбирает в ней только слова сопряжения), передачу копии — тоже: сервер молчит,
пока собирает части, и проба порвала бы передачу. Такт возвращает момент следующего шага пробы — от такта монитора,
который его будит, проба не зависит. Чаще не пробуем: роль пробы аварийная, а ровный частый ритм — маячок на линке.

Конфиг линка пропал. Есть ли он, такт узнаёт из выжимки последнего обхода `gw.host` (`conf_seen()`: штамп
`contract` и отпечаток `link_print`; оба пусты — конфига нет, оба `None` — не прочитан); секретный конфиг ради
«есть ли он» не читается. Мгновение — это перезапись (документ с сервера, смена ключей): сессию не трогаем. Дольше
`LINK_GONE_S` — обвязку сняли: сессия закрыта, клиент не стучится в несуществующий линк. Конфиг вернулся (шлюз
подключили снова командой — без перезапуска агента) — клиент поднимается и подключается сразу, как только обход это
увидел. Конфиг не прочитан — «не узнать» не равно «нет»: счёт не начинается и не сбрасывается.

Порт канала сменился. Документ сервера поменял порт канала в юните обвязки (сервер какое-то время слушает оба):
открытая сессия на прежнем порту закрывается, новая попытка — сразу на новый (`reconnect`). Сверяется только сессия,
чей порт взят из юнита; сессия сопряжения идёт на порт из токена и юнитом не меряется. Юнит не прочитан — ничего.
Юнит живьём такт читает не каждым запуском, а только когда порт канала в выжимке обхода не тот, что при прошлом
живом чтении, или сессия стоит не на порту, который то чтение дало (и на первом взгляде процесса): проба будит такт
своим моментом, и чтение службы хоста на каждом её шаге было бы впустую. Порт сессии сверяется потому, что клиент
выбирает его сам при каждой попытке: юнит не прочитался — сессия на порту по умолчанию, и ближайший такт её
возвращает. Ограничение: юнит сменился и вернулся между обходами (выжимка всё время та же), а такт успел прочитать
юнит, пока сессия стояла на новом порту, — память совпадает с сессией, и такт её больше не читает: сессия остаётся
на том порту, пока сервер его слушает (срок прежнего порта у сервера). Самой выжимке как порту не верим: документ
сервера меняет юнит, не трогая её, и клиент,
переподключившийся сам на новый порт, по старой выжимке получил бы лишний обрыв. Юнит не прочитался — память
взгляда не обновляется: следующий такт прочитает снова.
"""
from __future__ import annotations

import logging
import math
from typing import Final

from awgbot.agent.gw.channel._ctx import Ctx
from awgbot.agent.gw.channel.client import SHIFT
from awgbot.agent.gw.channel.model import LINK_GONE_S, PONG_S, PROBE_QUIET_S
from awgbot.agent.gw.host.model import ConfSeen
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.link import DEFAULT_PORT
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.channel")


class Watch:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def tick(self) -> Moment | None:
        seen = self._seen()
        conf = self._conf(seen)
        self._port(seen)
        probe = self._probe()
        due = [s for s in (conf, probe) if s is not None]
        return self._ctx.clock.after(min(due)) if due else None

    def _seen(self) -> ConfSeen | None:
        """Выжимка последнего обхода `gw.host`; не прочиталась — `None` (не узнать ≠ нет)."""
        try:
            return self._ctx.host.conf_seen()
        except Exception as e:                            # noqa: BLE001 — не узнать ≠ нет
            log.debug("канал линка: выжимка обхода не прочитана: %s", e)
            return None

    def _conf(self, seen: ConfSeen | None) -> int | None:
        ctx = self._ctx
        live = ctx.live
        if seen is None or (seen.contract is None and seen.link_print is None):
            return None                                   # конфиг линка последний обход не прочитал — не узнать ≠ нет
        # несекретные факты того же чтения конфига: штамп или отпечаток есть — конфиг стоит (без штампа, но
        # разбирается — тоже стоит; со штампом, но не разбирается — тоже)
        present = bool(seen.contract) or bool(seen.link_print)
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
            return LINK_GONE_S + 1
        gone = now - live.gone_since
        if gone < LINK_GONE_S:
            return int(LINK_GONE_S - gone) + 1
        live.retired = True
        log.info("канал линка: конфига линка нет %d мин — обвязку сняли, клиент канала гашу", int(gone // 60))
        sess = live.sess
        if sess is not None:
            sess.close()
        return None

    def _port(self, seen: ConfSeen | None) -> None:
        ctx = self._ctx
        live = ctx.live
        sess = live.sess
        if sess is None or not live.port_env or live.port is None:
            return
        # выжимка не прочиталась — юнит читается, как при смене: «не узнать» не значит «то же»
        look = None if seen is None else (seen.port_read, seen.channel_port)
        if look is not None and live.seen_port == (look, live.port):
            return                                        # выжимка та же и сессия на порту того чтения
        try:
            port = ctx.host.env().channel_port
        except Exception as e:                            # noqa: BLE001 — не узнать: сессию не трогаем
            log.debug("канал линка: порт канала из юнита не прочитан: %s", e)
            return
        want = int(port) if port else DEFAULT_PORT
        if look is not None:
            live.seen_port = (look, want)
        if want != live.port and live.sess is sess:
            log.info("канал линка: порт канала сменился (%s → %s) — переподключаюсь", live.port, want)
            live.redial()

    def _probe(self) -> int | None:
        """Шаг пробы жизни сервера (см. шапку); ответ — через сколько секунд следующий шаг (`None` — пробы нет)."""
        ctx = self._ctx
        live = ctx.live
        with live.lock:
            sess = live.sess
            if sess is None or not sess.alive or sess.joining or live.relay is not None or live.heard is None:
                live.pinged = None                        # проба не ждёт ответа там, где её не шлют
                return None
            now = ctx.monotonic()
            if live.pinged is not None and live.heard >= live.pinged:
                live.pinged, live.quiet = None, None      # сервер сказал слово — проба снята, порог тянется заново
            expired = False
            if live.pinged is not None:
                left = live.pinged + PONG_S - now
                if left > 0:
                    return _secs(left)
                live.pinged, expired = None, True
            else:
                if live.quiet is None:
                    live.quiet = PROBE_QUIET_S * ctx.jitter(1 - SHIFT, 1 + SHIFT)
                silent = now - live.heard
                if silent < live.quiet:
                    return _secs(live.quiet - silent)
                live.pinged = now
        if expired:
            log.info("канал линка: сервер не ответил на пробу — переподключаюсь")
            sess.close()
            return None
        if not sess.put("ping", kinds.build("ping", {})):
            return None                                   # сессия кончилась между проверкой и постановкой
        return PONG_S


def _secs(left: float) -> int:
    """Секунды до следующего шага: не раньше срока (такт, пришедший раньше, только посчитает остаток заново)."""
    return max(1, math.ceil(left))


__all__ = ["Watch"]
