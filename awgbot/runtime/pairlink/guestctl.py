"""
guestctl.py — локальный канал между основным ботом резерва и гостем (гостевой
режим): unix-сокет `/run/awg-bot/rsv/guest.sock`, слушает бот резерва, подключается гость (каталог сокета привязан в его песочницу на
чтение — не файл: сокет пересоздаётся на каждом старте бота резерва).

Строки JSON, без подписи: сокет локальный, root с группой гостя, 0660; кто вправе — `guestsock.py`.
Гость по нему узнаёт состояние основы глазами резерва (Т-РГ1, Т-РГ3, кнопка «↩️ Вернуть пользователей»), получает
команду «ставь вебхук» (факт записи) и «замолчи и сними реплику» (возврат),
отдаёт число устройств на связи, нажатие кнопки возврата и шифротексты
реплики. По сети гость с основой не говорит — всё через бот резерва.

Гость → резерв: hello{online, hook_foreign?}, online{n}, tg_taken{}, back_req{}, replica{blob},
blocks{addrs}, webhook{stalled, foreign, ours}, jro{e, at, rearm?, superseded?}, bye{}
(blocks — адреса заблокированных устройств по решениям гостя: резерв шлёт их основе, та
держит DROP своим оставшимся сессиям; hook_foreign — отметка «вебхук не здесь» в хранилище
гостя с прошлого запуска; jro — эпоху `e` после гостя взяла основа, он только читает, `e` 0 —
пишет: на каждый hello и по смене, повтор безвреден; `rearm: true` — это ответ на
`takeover{rearm}` (право записи взято по слову администратора резерва — бот резерва вернёт и
Telegram), `superseded` — сколько правок его хвоста заменены более поздними решениями основы).
Резерв → гость: state{name, since, reason, primary, return, self_host, tg_hold}, tg{go, foreign}
(ставить ли вебхук: пользователи у резерва и основа Telegram не забирала — на hello и по
смене; без `go` гость вебхук не ставит), take_tg{}, tg_retake{}, blocks{addrs}, stop{} (гость пишет
финальный снимок, шлёт replica и выходит). tg_hold — причина не ставить вебхук (пульт у основы:
Telegram её бота у неё); tg_retake — основа отдала Telegram (`pult_back`): прежний вебхук она
сняла — поставить снова (по слову `tg{go}`); то же после ответа гостя на `takeover{rearm}`, если
основа Telegram забирала, — и снова на каждый hello, пока гость не скажет `webhook{ours}`.

Журнал (jrn1, services/reserve/journal): гость → резерв — свои записи `jev`,
`jcnt` (уходят основе как есть), `jneed` (событий основы не хватает —
резерв досылает из хранилища), хвост `jtail` (С9) и ответ на хвост основы
`jtail_ok`, `released{line, epoch, last, unmoved?}` на возврат вместо реплики; в
hello/online — `jrn` (эпоха и номера). Резерв → гость — записи основы
(`jev`, `jcnt`), её ответы на записи гостя (`jack`, `jneed`, `jstale`,
`jcack`, `jtail_ok`), её хвост после аварии `jtail`, передача бота
`released{epoch, last}` и `takeover{}` (основа бота не передала — эпоха гостю);
`takeover{rearm: true}` — администратор резерва вернул право записи гостю, эпоху
после которого взяла основа (обычный `takeover` её не перекрывает).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import time

from awgbot.runtime.pairlink import guestsock
from awgbot.util.pairproto import JRN_KINDS

log = logging.getLogger(__name__)

MAX_LINE = 64 * 1024 * 1024 + 1024     # реплика шифротекстом в одной строке
SEND_TIMEOUT = 10                      # с — drain: сокет локальный, дольше — вторая сторона не читает
REARM_WAIT_S = 10                      # с — ответ гостя на возврат права записи (эпоха и перенос его хвоста)
_BACKOFF = (2, 5, 10, 20, 30)


async def _write_line(w: asyncio.StreamWriter, kind: str, body: dict | None, who: str) -> bool:
    """Строка в сокет с пределом на drain: вторая сторона не читает (зависла, песочница
    остановлена) — недописанное не ждём, сокет закрываем, сессия мертва; иначе такт,
    зовущий send, висел бы вместе с ней."""
    try:
        w.write(_dumps(kind, body))
        await asyncio.wait_for(w.drain(), SEND_TIMEOUT)
        return True
    except (ConnectionError, OSError, asyncio.TimeoutError) as e:
        log.info("%s: «%s» не ушло (%s) — сессия закрыта", who, kind, e)
        with contextlib.suppress(Exception):
            w.close()
        return False


def _dumps(kind: str, body: dict | None = None) -> bytes:
    return (json.dumps({"kind": kind, **(body or {})}, ensure_ascii=False) + "\n").encode()


def _loads(line: bytes) -> dict | None:
    try:
        msg = json.loads(line.decode())
    except (ValueError, UnicodeDecodeError):
        return None
    return msg if isinstance(msg, dict) and isinstance(msg.get("kind"), str) else None


# ── сторона бота резерва: слушатель ──────────────────────────────────────────

class GuestCtlServer:
    """Слушатель локального канала у основного бота резерва; одна сессия гостя."""

    def __init__(self, services, path: str = ""):
        from awgbot.infra import rsvzone
        self.services = services
        self.path = path or str(rsvzone.GUEST_SOCK)
        self._server: asyncio.AbstractServer | None = None
        self._writer: asyncio.StreamWriter | None = None
        self.online_count: int = 0
        self.replica: bytes | None = None          # последняя реплика от гостя (шифротекст)
        self.back_requested_at: float = 0.0
        self._state_sent: str = ""
        self._tg_sent: str = ""
        self._words: list[tuple] = []           # слова гостя для такта: (вид, тело)
        self._rearm_wait: asyncio.Future | None = None   # кнопка ждёт ответа гостя на `takeover{rearm}`
        self._granted = False                   # сокет открыт группе гостя (пользователь мог появиться позже сокета)

    def take_words(self) -> list[tuple]:
        words, self._words = self._words, []
        return words

    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def ensure(self) -> None:
        if self._server is not None:
            self._granted = self._granted or guestsock.grant(self.path)
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with contextlib.suppress(OSError):
            os.unlink(self.path)
        old = os.umask(0o177)                                 # файл сокета — 0600 с создания, не после chmod
        try:
            self._server = await asyncio.start_unix_server(self._serve, path=self.path, limit=MAX_LINE)
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)
        self._granted = guestsock.grant(self.path)
        log.info("локальный канал гостя: слушаю %s", self.path)

    async def stop(self) -> None:
        if self._writer is not None:
            with contextlib.suppress(Exception):
                self._writer.close()
            self._writer = None
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        with contextlib.suppress(OSError):
            os.unlink(self.path)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not guestsock.peer_is_guest(writer):              # сессию гостя чужое подключение не вытесняет
            writer.close()
            return
        if self._writer is not None and not self._writer.is_closing():
            with contextlib.suppress(Exception):
                self._writer.close()
        self._writer = writer
        self._state_sent = ""
        self._tg_sent = ""
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                msg = _loads(line)
                if msg is None:
                    continue
                await self._handle(msg)
        except (asyncio.IncompleteReadError, ConnectionError, ValueError, OSError) as e:
            log.debug("локальный канал гостя: сессия закрыта: %s", e)
        except Exception as e:                                # noqa: BLE001 — гость переподключится; причину — в журнал
            log.warning("локальный канал гостя: обработчик упал (%s) — сессия закрыта", e)
        finally:
            if self._writer is writer:
                self._writer = None
            with contextlib.suppress(Exception):
                writer.close()

    async def _handle(self, msg: dict) -> None:
        kind = msg["kind"]
        if kind in ("hello", "online"):
            self.online_count = int(msg.get("online", msg.get("n", 0)) or 0)
            if isinstance(msg.get("jrn"), dict):
                await asyncio.to_thread(self.services.reserve_guest_jrn_seen, msg["jrn"])
            if kind == "hello":
                if msg.get("hook_foreign"):
                    # отметка «вебхук не здесь» пережила рестарт гостя — та же правда, что слово надзора
                    from awgbot.runtime import rsvactions
                    await rsvactions.run(await asyncio.to_thread(self.services.reserve_guest_webhook_in, {"foreign": True}))
                await self.push_state(force=True)
                await self.push_tg(force=True)
                if hasattr(self.services, "reserve_guest_rearm_tg_pending") and \
                        await asyncio.to_thread(self.services.reserve_guest_rearm_tg_pending):
                    await self.send("tg_retake")              # Telegram вернула кнопка, а вебхук гость ещё не подтвердил
                await self.push_quorum(force=True)
                from awgbot.runtime import rsvactions      # передача бота, пришедшая, пока гостя не было на связи
                await rsvactions.run(await asyncio.to_thread(self.services.reserve_guest_hello_jrn))
        elif kind == "back_req":
            self.back_requested_at = time.time()
            self._words.append(("back_req", None))
        elif kind == "tg_taken":
            self._words.append(("tg_taken", None))
            await self.send("ack", {"of": "tg_taken"})      # гость повторяет слово, пока не подтверждено
        elif kind == "webhook":
            self._words.append(("webhook", {"stalled": bool(msg.get("stalled")), "since": str(msg.get("since") or ""),
                                            "error": str(msg.get("error") or ""), "foreign": bool(msg.get("foreign")),
                                            "ours": bool(msg.get("ours"))}))
        elif kind == "replica":
            try:
                self.replica = bytes.fromhex(str(msg.get("blob") or ""))
            except ValueError:
                self.replica = None
            if self.replica:
                self._words.append(("replica", self.replica))
        elif kind == "blocks":
            self._words.append(("blocks", [str(a) for a in (msg.get("addrs") or [])][:4096]))
        elif kind == "qcount":
            # кворум: счёт «да» лидера на клоне — для карточки и st второй стороне
            if hasattr(self.services, "reserve_quorum_qcount_in"):
                await asyncio.to_thread(self.services.reserve_quorum_qcount_in, msg)
        elif kind in JRN_KINDS:
            from awgbot.runtime import rsvactions
            await rsvactions.run(await asyncio.to_thread(self.services.reserve_guest_jrn_word, kind, msg))
        elif kind == "released":
            self._words.append(("released_jrn", {k: msg.get(k) for k in ("line", "epoch", "last", "unmoved")}))
        elif kind == "jro" and msg.get("rearm") is True and hasattr(self.services, "reserve_guest_rearm_done"):
            # ответ на `takeover{rearm}`: гость снова пишет — теперь Telegram (если основа его забирала):
            # сперва слово «ставь» (`tg{go, foreign}`), затем `tg_retake`; ждущей кнопке — итог
            sup = msg["superseded"] if type(msg.get("superseded")) is int and msg["superseded"] > 0 else 0
            for act in await asyncio.to_thread(self.services.reserve_guest_rearm_done, {"superseded": sup}):
                await self.push_tg()
                await self.send(act[1], act[2] if len(act) > 2 else None)
            fut = self._rearm_wait
            if fut is not None and not fut.done():
                fut.set_result({"superseded": sup})
        elif kind == "jro":
            # гость только читает (эпоху после него взяла основа) или снова пишет — факт для карточки
            if hasattr(self.services, "reserve_guest_ro_in"):
                await asyncio.to_thread(self.services.reserve_guest_ro_in, {"e": msg.get("e"), "at": msg.get("at")})
        elif kind == "bye":
            pass

    async def send(self, kind: str, body: dict | None = None) -> bool:
        w = self._writer
        if w is None or w.is_closing():
            return False
        return await _write_line(w, kind, body, "локальный канал гостя")

    async def rearm(self, body: dict, timeout: float = REARM_WAIT_S) -> dict | None:
        """`takeover{rearm}` гостю и его ответ «пишу» (`jro{e: 0, rearm}`, разобранный в `_handle`):
        `{superseded}` — сколько правок его хвоста заменены решениями основы; не ушло или ответа нет за
        `timeout` — None (ответ позже разберётся так же: право записи гость уже взял)."""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._rearm_wait = fut
        try:
            if not await self.send("takeover", body):
                return None
            return await asyncio.wait_for(asyncio.shield(fut), timeout)
        except asyncio.TimeoutError:
            log.info("локальный канал гостя: ответа на возврат права записи нет за %s с", timeout)
            return None
        finally:
            if self._rearm_wait is fut:
                self._rearm_wait = None

    async def push_quorum(self, force: bool = False) -> bool:
        """Кворум: состав линии основы — её боту у меня (ответчик на клоне); по смене."""
        if not hasattr(self.services, "reserve_quorum_for_guest"):
            return False
        try:
            body = await asyncio.to_thread(self.services.reserve_quorum_for_guest)
        except Exception as e:                               # noqa: BLE001
            log.warning("локальный канал гостя: состав кворума не собрался: %s", e)
            return False
        if body is None:
            return False
        packed = json.dumps(body, sort_keys=True)
        if not force and packed == getattr(self, "_quorum_sent", ""):
            return True
        if await self.send("quorum", body):
            self._quorum_sent = packed
            return True
        return False

    async def push_tg(self, force: bool = False) -> bool:
        """Слово «ставить ли вебхук» — гостю; по смене или force (hello). Решает бот резерва:
        пользователи у меня и основа Telegram не забирала (reserve_guest_tg_view)."""
        if not hasattr(self.services, "reserve_guest_tg_view"):
            return False
        try:
            view = await asyncio.to_thread(self.services.reserve_guest_tg_view)
        except Exception as e:                               # noqa: BLE001
            log.warning("локальный канал гостя: слово о Telegram не собралось: %s", e)
            return False
        packed = json.dumps(view, sort_keys=True)
        if not force and packed == self._tg_sent:
            return True
        if await self.send("tg", view):
            self._tg_sent = packed
            return True
        return False

    async def push_state(self, force: bool = False) -> bool:
        """Состояние основы глазами резерва — гостю; по смене или force."""
        try:
            view = await asyncio.to_thread(self.services.reserve_guest_state_view)
        except Exception as e:                               # noqa: BLE001
            log.warning("локальный канал гостя: состояние не собралось: %s", e)
            return False
        packed = json.dumps(view, sort_keys=True, ensure_ascii=False)
        if not force and packed == self._state_sent:
            return True
        if await self.send("state", view):
            self._state_sent = packed
            return True
        return False


# ── сторона гостя: клиент ────────────────────────────────────────────────────

class GuestCtlClient:
    """Клиент локального канала в госте: подключение с
    отступом, состояние — в сервисы, команды — события."""

    def __init__(self, services, path: str = ""):
        from awgbot.infra import rsvzone
        self.services = services
        self.path = path or str(rsvzone.GUEST_SOCK)
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self.take_tg = asyncio.Event()
        self.tg_go = False                                   # последнее слово резерва «ставь вебхук» в этой сессии
        self.tg_foreign_ack = False                          # …и он знает об отметке «вебхук не здесь»
        self.retake = asyncio.Event()                        # основа отдала Telegram (пульт) — вебхук снова
        self.tg_acked = asyncio.Event()                      # резерв подтвердил tg_taken
        self.stop_req = asyncio.Event()
        self.blocks: list[str] | None = None    # последние блокировки от основы (через резерв)
        self._ro_sent: dict | None = None        # последнее `jro` этой сессии (None — ещё не говорил)
        self._attempt = 0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._writer is not None:
            with contextlib.suppress(Exception):
                self._writer.close()
            self._writer = None

    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def _run(self) -> None:
        while True:
            try:
                if not guestsock.sock_ours(self.path):
                    raise ConnectionRefusedError("сокет локального канала не от root")
                reader, writer = await asyncio.open_unix_connection(self.path, limit=MAX_LINE)
            except (OSError, ConnectionError):
                delay = _BACKOFF[min(self._attempt, len(_BACKOFF) - 1)]
                self._attempt += 1
                await asyncio.sleep(delay + random.uniform(0, delay * 0.3))
                continue
            self._attempt = 0
            self._writer = writer
            self._ro_sent = None
            try:
                # число устройств — awg show в потоке, журнал — база: не в цикле событий
                hello = {"online": await asyncio.to_thread(self.services.guest_devices_online),
                         "jrn": await asyncio.to_thread(self._jrn_status)}
                if hasattr(self.services, "guest_hook_foreign") and self.services.guest_hook_foreign():
                    hello["hook_foreign"] = True              # отметка «вебхук не здесь» с прошлого запуска
                await self.send("hello", hello)
                await self._send_ro(force=True)               # «только читаю» — на каждый hello, и «пишу» тоже
                while True:
                    line = await reader.readline()
                    if not line:
                        break
                    msg = _loads(line)
                    if msg is not None:
                        await self._handle(msg)
            except (asyncio.IncompleteReadError, ConnectionError, ValueError, OSError) as e:
                log.debug("гость: локальный канал закрыт: %s", e)
            except Exception as e:                            # noqa: BLE001 — обработчик (замок базы…) канал не убивает
                log.warning("гость: локальный канал: обработчик упал (%s) — переподключаюсь", e)
            finally:
                self._writer = None
                self.tg_go = self.tg_foreign_ack = False     # слово прежней сессии — не в силе: новое придёт на hello
                with contextlib.suppress(Exception):
                    writer.close()
            await asyncio.sleep(2)

    async def _handle(self, msg: dict) -> None:
        kind = msg["kind"]
        if kind == "state":
            await asyncio.to_thread(self.services.guest_state_in, msg)
        elif kind == "ack":
            if str(msg.get("of") or "") == "tg_taken":
                self.tg_acked.set()
        elif kind == "take_tg":
            self.take_tg.set()
        elif kind == "tg":
            self.tg_go, self.tg_foreign_ack = bool(msg.get("go")), bool(msg.get("foreign"))
        elif kind == "tg_retake":
            # бот резерва сам снял запрет по пульту (pult_back основы) — не ждать следующего state
            await asyncio.to_thread(self.services.guest_tg_hold_clear)
            self.retake.set()
            self.take_tg.set()
        elif kind == "stop":
            self.stop_req.set()
        elif kind == "blocks":
            self.blocks = [str(a) for a in (msg.get("addrs") or [])][:4096]
            await asyncio.to_thread(self.services.guest_apply_blocks, self.blocks)
        elif kind == "quorum":
            # кворум: состав линии и порт ответчика на клоне — от бота резерва
            if hasattr(self.services, "reserve_quorum_guest_in"):
                await asyncio.to_thread(self.services.reserve_quorum_guest_in, msg)
        elif kind in JRN_KINDS or kind in ("released", "takeover"):
            for k, body in await asyncio.to_thread(self.services.guest_jrn_in, kind, msg):
                await self.send(k, body)

    async def send(self, kind: str, body: dict | None = None) -> bool:
        w = self._writer
        if w is None or w.is_closing():
            return False
        ok = await _write_line(w, kind, body, "гость: локальный канал")
        if ok and kind == "jro":
            # ответ на rearm тоже: по смене не повторять (его признаки — не часть факта)
            self._ro_sent = {k: v for k, v in (body or {}).items() if k in ("e", "at")}
        return ok

    async def send_online(self) -> bool:
        ok = await self.send("online", {"n": await asyncio.to_thread(self.services.guest_devices_online),
                                        "jrn": await asyncio.to_thread(self._jrn_status)})
        if ok:
            # уступка эпохи по пробе кворума ложится мимо локального канала — смена видна здесь, на такте
            await self._send_ro()
        return ok

    async def _send_ro(self, force: bool = False) -> bool:
        """`jro{e, at}` боту резерва: эпоху после меня взяла основа, и я не пишу (`e` 0 — пишу или
        уступки нет). На hello — всегда (факт у бота резерва мог устареть, пока гостя не было), на
        такте — по смене."""
        if not hasattr(self.services, "guest_jrn_ro"):
            return False
        try:
            ro = await asyncio.to_thread(self.services.guest_jrn_ro)
        except Exception as e:                                # noqa: BLE001 — замок базы: hello и такт канала — дальше
            log.info("гость: слово «только читаю» не собралось: %s", e)
            return False
        if not force and ro == self._ro_sent:
            return True
        return await self.send("jro", ro)

    def _jrn_status(self) -> dict:
        return self.services.guest_jrn_status()               # без журнала — пусто

    async def send_replica(self, blob: bytes) -> bool:
        return await self.send("replica", {"blob": blob.hex()})


_server: GuestCtlServer | None = None
_client: GuestCtlClient | None = None


def set_client(c: "GuestCtlClient | None") -> None:
    global _client
    _client = c


def client() -> "GuestCtlClient | None":
    return _client


async def ensure(services) -> GuestCtlServer | None:
    """Сторона бота резерва: слушатель, пока есть пара; снять — без пары."""
    global _server
    if not await asyncio.to_thread(services.reserve_paired):          # база — не в цикле событий
        if _server is not None:
            await _server.stop()
            _server = None
        return None
    if _server is None:
        _server = GuestCtlServer(services)
    try:
        await _server.ensure()
    except OSError as e:
        log.warning("локальный канал гостя: слушатель не поднялся: %s", e)
        return _server
    return _server


def server() -> GuestCtlServer | None:
    return _server


async def shutdown() -> None:
    global _server
    if _server is not None:
        await _server.stop()
        _server = None
