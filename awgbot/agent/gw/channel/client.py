"""client.py — долгая задача `gw.channel.session`: цикл подключения, приветствие, первое слово сервера, сессия.

Цикл. Соединение открывает только шлюз — на адрес сервера в /30 своего линка, на порт канала. Свой адрес линка — из
`[Interface] Address` установленного конфига линка (его и так читают ради ключа: после команды подключения или
подключения к другому серверу попытка сразу идёт по новому адресу, не дожидаясь такта монитора); в конфиге адреса
нет — из фактов последнего такта (`gw.host.link().addr`). Порт канала: часть с портом сессии (сопряжение — порт из
токена: юнит обвязки ещё прежний), иначе — порт из юнита обвязки (`gw.host.env().channel_port`; не прочитан или не
назван — порт по умолчанию). Ключ подписи — из закрытого ключа
установленного конфига линка (`gw.host.link_conf()`): заново на каждое подключение — смена ключей линка могла
привезти новый, а процесс тот же. Нет конфига, адреса или ключа — попытка не идёт, пауза растёт. Паузы — 5, 15, 45 с
(дальше — 45 с) со сдвигом ±40 % (ровный ритм попыток был бы маячком в туннеле); счёт с начала — после открытой
сессии (сервер своей линии ответил) и после побудки (`kick`: конфиг линка вернулся — такт `gw.channel.watch`;
подключения снова разрешены). Сессию закрыли ради новой (`reconnect`: линк встал на новые ключи,
порт канала в юните сменился) — следующая попытка сразу, без паузы. Клиент погашен (конфига линка нет дольше срока)
или подключения остановлены (`hold`) — попыток нет, цикл ждёт побудки или остановки.

Первое слово. `hello` — выпуск и линия шлюза (`proto/release.py`), нонс шлюза и поля частей (`Part.hello`); ответ
сервера ждётся не дольше `envelope.FIRST_LINE_S` по монотонным часам сборки. Подписанное слово любой формы —
`updates.alive(reason="channel")`. Дальше по постоянной части (`kinds.first`):
- форма 5.x, своя линия, `role` — обычная сессия; `join_eph` в ответ на `hello` с полями сопряжения — сессия
  сопряжения;
- форма 5.x, другая линия (`need_release` либо чужая линия в первом слове) — сессия закрыта, факт — `State.need`;
- отказ сопряжения `join_refused` — слово части-владельцу, сессия закрыта;
- не форма 5.x — первое слово не по форме: сессия закрыта, как при любом таком слове, `need` пуст.

Порядок обычной сессии: `role` записан → слова, которые обязаны дойти (по порядку постановки) → снимок целиком
(последний, что отдал монитор) → `Part.opened(server)` частей по порядку сборки (часть может тут же отправить своё
первое слово) → чтение. Сессия сопряжения: слово `join_eph` — части-владельцу → чтение; ни `role`, ни очереди, ни
снимка, ни `opened`; отправить в ней можно только слова фазы сопряжения (`link_ack`) и итог перехода ключей
(`link_done`) — прочее сервер счёл бы нарушением и порвал сессию вместе с кодом на экране шлюза.

Конец сессии: прочитанное дообрабатывается (остановка процесса — нет; соединение закрыл сервер — своя сторона
закрыта до дообработки, и поставленное в ней ждёт следующей сессии), поставленное к отправке уходит, затем сессия
снята (`State.online` ложь), ожидание ответа на копию — «связь оборвалась», `Part.closed()` у всех частей (после
обычной сессии и после сессии сопряжения).

Остановка (`halt`) ставит `live.stopping` навсегда: её зовёт только сторож признака остановки процесса, а этот признак
не снимается — ядро перезапускает вышедшую задачу с тем же признаком, только пока он не поднят. Второй жизни цикла
после остановки в процессе нет; переподключение, смена порта и остановка подключений идут `reconnect` и `hold`,
мимо `halt`, и `stopping` не трогают.
"""
from __future__ import annotations

import logging
import threading
from typing import Final

from awgbot.agent.gw.channel import parts as parts_mod
from awgbot.agent.gw.channel import server as server_mod
from awgbot.agent.gw.channel._ctx import WATCH_JOB, Ctx
from awgbot.agent.gw.channel.inbound import Inbound
from awgbot.agent.gw.channel.model import SESSION_PAUSES_S
from awgbot.agent.gw.channel.session import LINE_LIMIT, SEND_S
from awgbot.agent.gw.channel.transport import Conn, TooLong
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds, wgconf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.link import DEFAULT_PORT
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.gw.channel")

SHIFT: Final = 0.4                      # сдвиг паузы переподключения: ±40 % (0,6–1,4 ступени)
CONNECT_S: Final = envelope.CONNECT_S
FIRST_LINE_S: Final = envelope.FIRST_LINE_S
# отпечатки применённого, которые словарь требует в каждом `hello`: часть, которая их не назвала (её нет в сборке
# или ей нечего сказать), — «ничего не применено» (пусто), как всегда слал прежний шлюз; сервер тогда шлёт своё
HELLO_EMPTY: Final = ("lists_hash", "svc_hash", "own_hash")


class Client:
    def __init__(self, ctx: Ctx, inbound: Inbound) -> None:
        self._ctx: Final = ctx
        self._in: Final = inbound
        self._conn: Conn | None = None                  # соединение до открытия сессии (его закрывает остановка)
        self._armed: threading.Event | None = None

    # ── долгая задача ────────────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        self._arm(stop)
        # память сторожа («конфига линка нет с», «клиент погашен») у нового процесса пуста, а коммит `gw.host`, который
        # его будит, бывает только при смене прочитанного: конфиг, пропавший до перезапуска, иначе не заметили бы
        self._ctx.timer.wake(WATCH_JOB)
        live = self._ctx.live
        attempt = 0
        while not stop.is_set():
            if live.idle():
                live.kick.clear()
                if stop.is_set() or not live.idle():
                    continue
                live.kick.wait()          # погашен или остановлен: ждать возврата конфига, разрешения или остановки
                attempt = 0
                continue
            with live.lock:
                live.again = False                        # просьба до этой попытки ею и исполнена
            if self._once():
                attempt = 0
            if stop.is_set():
                break
            with live.lock:
                again, live.again = live.again, False
            if again:
                attempt = 0                               # сессию закрыли ради новой (`reconnect`) — без паузы
                continue
            delay = SESSION_PAUSES_S[min(attempt, len(SESSION_PAUSES_S) - 1)] * self._ctx.jitter(1 - SHIFT, 1 + SHIFT)
            attempt += 1
            live.kick.clear()
            if stop.is_set():
                break
            if self._ctx.wait(live.kick, delay):
                attempt = 0                               # разбудили — подключаться сразу, шаг с нуля

    def _arm(self, stop: threading.Event) -> None:
        """Остановка процесса будит паузу и закрывает сессию сразу (поток-сторож на сам признак остановки)."""
        if self._armed is stop:
            return
        self._armed = stop

        def guard() -> None:
            stop.wait()
            self.halt()

        threading.Thread(target=guard, name="gw-channel-stop", daemon=True).start()

    def halt(self) -> None:
        live = self._ctx.live
        live.stopping = True
        live.kick.set()
        conn = self._conn
        if conn is not None:
            conn.close()
        sess = live.sess
        if sess is not None:
            sess.inbox.abandon()
            sess.abandon()
            sess.close()

    # ── одна попытка ─────────────────────────────────────────────────────────
    def _once(self) -> bool:
        """Попытка подключения; `True` — сервер своей линии ответил и сессия была открыта."""
        target = self._target()
        if target is None:
            return False
        addr, port, key = target
        table = parts_mod.table(self._ctx.parts.get())
        try:
            conn = self._ctx.transport.connect(addr, port, CONNECT_S)
        except OSError as e:
            log.info("канал линка: нет связи с сервером %s:%s (%s)", addr, port, e)
            return False
        self._conn = conn
        try:
            if self._ctx.live.stopping or self._ctx.live.idle():
                return False
            return self._hello(conn, key, table)
        finally:
            self._conn = None
            conn.close()

    def _target(self) -> tuple[str, int, bytes] | None:
        h = self._ctx.host
        try:
            conf = h.link_conf()
        except Exception as e:                            # noqa: BLE001 — служба хоста не ответила: попытка позже
            log.info("канал линка: конфиг линка не прочитан: %s", e)
            return None
        if conf is None:
            log.debug("канал линка: конфига линка нет — не подключаюсь")
            return None
        try:
            parsed = wgconf.parse(conf.conf)
            key = envelope.channel_key(parsed.get("Interface", "PrivateKey"))
        except (ValueError, wgconf.WgConfError) as e:
            log.warning("канал линка: ключ линка не прочитан: %s", e)
            return None
        # адрес — из того же стоящего конфига: факты такта монитора отстают на минуты, а после команды подключения
        # (или подключения к другому серверу) в них ещё прежний адрес или никакого
        addr = server_mod.conf_server_addr(parsed.get("Interface", "Address"))
        if not addr:
            try:
                addr = server_mod.server_addr(h.link().addr)
            except Exception as e:                        # noqa: BLE001
                log.info("канал линка: адрес линка не прочитан: %s", e)
                return None
        if not addr:
            log.info("канал линка: адрес сервера в линке не определён")
            return None
        return addr, self._port(), key

    def _port(self) -> int:
        """Порт попытки (см. шапку); запоминается вместе с тем, откуда он: такт `watch` переподключает сессию, чей
        порт из юнита обвязки, когда в юните он уже другой."""
        live = self._ctx.live
        for part in self._ctx.parts.get():
            own = part.port()
            if own is not None:
                live.port, live.port_env = int(own), False
                return int(own)
        try:
            port = self._ctx.host.env().channel_port
        except Exception as e:                            # noqa: BLE001 — юнит не прочитан: порт по умолчанию
            log.info("канал линка: порт канала из юнита не прочитан (%s) — порт по умолчанию", e)
            live.port, live.port_env = DEFAULT_PORT, True    # прочитается позже другим — такт переподключит
            return DEFAULT_PORT
        got = int(port) if port else DEFAULT_PORT
        live.port, live.port_env = got, True
        return got

    def _hello(self, conn: Conn, key: bytes, table: parts_mod.Table) -> bool:
        ctx = self._ctx
        cn = envelope.new_nonce()
        body: dict[str, Json] = {"proto": envelope.PROTO, "agent": own_release.VERSION, "line": own_release.LINE,
                                 "nonce": envelope.nonce_b64(cn),
                                 **{k: "" for k in HELLO_EMPTY}}
        try:
            for part in table.parts:
                body.update({str(k): v for k, v in part.hello().items()})
            built = kinds.build("hello", body)
        except kinds.WordError as e:
            log.warning("канал линка: приветствие не собрано: поле %s (%s)", e.field, e.why)
            return False
        except Exception as e:                            # noqa: BLE001 — часть не отдала поля: попытка позже
            log.warning("канал линка: приветствие не собрано: %s", e)
            return False
        joining = "join" in built
        line = envelope.pack(key, "hello", built, now=ctx.now(), seq=1, pad=kinds.WORDS["hello"].pad)
        if not conn.write(line, SEND_S):
            log.info("канал линка: приветствие не ушло")
            return False
        ctx.live.account(tx=len(line))
        first = self._first_line(conn)
        if not first:
            if first is None:
                log.info("канал линка: сервер не ответил на приветствие за %s с", FIRST_LINE_S)
            return False
        ctx.live.account(rx=len(first))
        try:
            raw = envelope.unpack(key, first, nonce=cn)
        except envelope.EnvelopeError as e:
            log.info("канал линка: первое слово сервера не принято: %s", e.code)
            return False
        self._alive()
        return self._in.first(conn, key, cn, raw, joining, table)

    def _first_line(self, conn: Conn) -> bytes | None:
        """Первая строка сервера; `None` — за `FIRST_LINE_S` по монотонным часам сборки её нет (ожидание
        транспорта может вернуться раньше срока — срок сверяется заново); `b""` — конец или длиннее предела."""
        deadline = self._ctx.monotonic() + FIRST_LINE_S
        while True:
            if self._ctx.live.stopping:
                return b""
            left = deadline - self._ctx.monotonic()
            if left <= 0:
                return None
            try:
                got = conn.readline(LINE_LIMIT, left)
            except TooLong:
                log.warning("канал линка: первая строка сервера сверх предела")
                return b""
            if got is not None:
                return got

    def _alive(self) -> None:
        """Подписанное слово сервера — линк и ключ канала живы: отметка жизни нового процесса после обновления."""
        try:
            self._ctx.updates.alive(reason="channel")
        except Exception as e:                            # noqa: BLE001 — отметка жизни сессию не меняет
            log.warning("канал линка: отметка жизни не поставлена: %s", e)


__all__ = ["CONNECT_S", "Client", "FIRST_LINE_S", "SHIFT"]
