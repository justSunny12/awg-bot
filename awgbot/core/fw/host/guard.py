"""guard.py — таблица файервола хоста `inet awg_bot_guard`: принятая и пробная.

**Принятая таблица** — та, что должна стоять: она в ядре и в файле, который
система грузит при старте. Команда с той же таблицей хост не трогает, если
таблица в ядре и файл на месте; с другой — проверка (`nft -c`), файл, ядро;
ядро не приняло — прежний файл возвращён, отказ. Таблицу, которую снесли
(служба nftables не загрузила файл, `nft flush ruleset`), файл которой правили
или чей набор устройств администратора разошёлся с принятым, возвращает
одна и та же сверка — на старте службы хоста, на команде с той же таблицей и тактом;
старт и команда такта не ждут: без таблицы у пользователей VPN нет маскарада,
а вход снаружи без фильтра. Каждая команда постановки заново закрепляет
загрузку при старте системы: строку `include` в общем конфиге nftables могли
снять, службу — выключить; возврат принятой сверкой (старт, такт) закрепляет её
только при первой постановке, когда файла загрузки ещё не было. Образ принятой хранит и саму спецификацию: её отдаёт
чтение принятой (`host_accepted`).

**Пробная таблица** — ставится только в ядро и только на срок: файл загрузки
её не видит, срок не продлевается. Срок вышел — ядро возвращается к
принятой. Так включают фильтр входа, не рискуя запереть себя: пока тот, кто
пробует, не принял решение, ничего долговечного не изменилось. Кончается
проба одним из пяти путей, и итог у всех один — в ядре принятая:

  срок             служба хоста сама, по таймеру (и тактом — если таймер не сработал);
                   принятая не встала — такт повторяет до успеха, а чтение
                   состояния до тех пор отвечает «срок вышел, в ядре ещё
                   пробная» (`try_over`), а не «пробы нет»; новая проба поверх
                   такой сначала возвращает принятую и срок прежней не наследует
  снятие           команда `try_end`
  другая принятая  команда `put` с новой таблицей: она встаёт в ядро и в файл,
                   пробовать больше нечего — ответ говорит, что проба снята
  перезапуск       остановка службы хоста возвращает ядру принятую сама; оборвался
                   процесс — на диске осталась отметка «шла проба», и по ней
                   принятую возвращает старт
  смена мимо нас   таблицу в ядре сменила не служба хоста (перезапуск службы nftables,
                   `nft flush ruleset`): пробная таблица несёт цепочку-метку,
                   метки нет — пробы нет: чтение состояния сразу отвечает «проба
                   не идёт», принятую ядру возвращает такт

Что пробовать, сколько ждать и кто вправе подтвердить — не здесь: служба хоста
держит срок, решения принимает тот, кто командует. Срок пробы идёт в масштабе
сроков процесса (`scale`): чтение состояния отвечает остатком в секундах договора.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Final

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.fw.host import render as table
from awgbot.core.fw.host.kernel import TRIAL_CHAIN, HostTable, has_chain, trial_text
from awgbot.core.fw.host.parts import SpecError
from awgbot.core.fw.model import TABLE_TEXT, TRY_MAX, TRY_MIN, Counted, HostPut, HostSpec, HostState, Relay, SetLive
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.proto.codec import decode, encode
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "fw.host"
EXPIRE_WAIT_S: Final = timeouts.LOCAL_APPLY * 2            # таймер срока пробы ждёт идущую команду столько
STOP_WAIT_S: Final = timeouts.LOCAL_APPLY / 2              # остановка службы хоста ждёт идущую команду столько


@dataclass
class _Trial:
    until: float                                      # срок по часам процесса
    text: str
    timer: threading.Timer | None = None


def image_of(spec: HostSpec) -> tuple[str, dict[str, Any]]:
    """Текст таблицы и образ принятой: текст, набор устройств администратора (его сверяет
    такт) и сама спецификация. Не по форме — `invalid` с полем."""
    try:
        text = table.render(spec)
    except SpecError as e:
        log.warning("файервол хоста: %s", e)
        raise invalid(f"spec.{e.field}", e.why) from None
    return text, {"text": text, "tunnel_admin4": sorted(spec.tunnel_admin4), "spec": encode(HostSpec, spec)}


class Guard:
    def __init__(self, host: Host, desired: Desired, *, mark: str | None, image_path: str,
                 clock: Callable[[], float] = time.monotonic, scale: float = 1.0, timers: bool = True,
                 kernel: HostTable | None = None) -> None:
        """`mark` — путь хоста отметки «шла проба» (`None` — без отметки: сборка без каталога
        состояния); `image_path` — путь образа принятой (для отказа чтения); `scale` — множитель
        сроков процесса: срок пробы идёт в нём; `timers` — заводить ли таймер срока (без него
        срок проверяет только такт)."""
        self._host: Final = host
        self._desired: Final = desired
        self._mark: Final = mark
        self._image_path: Final = image_path
        self._clock: Final = clock
        self._scale: Final = scale
        self._timers: Final = timers
        self._k: Final = kernel if kernel is not None else HostTable(host)
        # постановка — до 50 с: ожиданию остаётся 8 с класса «применение»; такт замок не ждёт
        self._lock: Final = Gate("fw", 8.0, again=True)
        self._trial: _Trial | None = None

    # ── команды ──────────────────────────────────────────────────────────────
    def put(self, spec: HostSpec) -> HostPut:
        text, body = image_of(spec)
        with self._lock:
            held = self._desired.get(RESOURCE)
            if held is not None and _text(held.body) == text:
                done = self._again(text, held.body)
                if held.body != body:
                    # таблица та же, спецификация названа иначе (порядок, имена без адресов): хост не
                    # трогается, а чтение принятой отвечает тем, что поставил этот вызов
                    self._desired.put(RESOURCE, body, held.gen + 1, lambda _held: None)
                return done
            tried = self._trial is not None
            self._desired.put(RESOURCE, body, (held.gen if held is not None else 0) + 1,
                              lambda _held: self._k.accept(text))
            self._forget()                               # в ядре новая принятая — пробовать больше нечего
            return HostPut(True, tried)

    def try_(self, spec: HostSpec, seconds: int) -> None:
        if not TRY_MIN <= seconds <= TRY_MAX:
            raise invalid("seconds", "range")
        text, _body = image_of(spec)
        with self._lock:
            if self._desired.get(RESOURCE) is None:
                raise invalid("spec", "no_accepted")     # возвращаться было бы не к чему
            if self._trial is not None and not self._k.marked():
                self._forget()                           # прежнюю пробу сорвали мимо службы хоста: эта — новая, со своим сроком
            elif self._trial is not None and self._clock() >= self._trial.until:
                # срок прежней вышел, а принятая в ядро не вернулась: сначала она (не встала — отказ, прежняя
                # числится дальше), и только потом новая — со своим сроком: прежний вышел ещё до её начала
                self._back("срок пробы вышел")
            elif self._trial is None:
                self._orphan()                           # прежнюю оборвал перезапуск, а принятая не встала, — так же
            self._k.check(trial_text(text))
            if self._trial is None and self._mark is not None:
                self._host.write(self._mark, b"1\n", mode=0o600)   # до ядра: упади процесс после — старт вернёт принятую
            try:
                self._k.load(trial_text(text))
            except ApiError:
                if self._trial is None and self._mark is not None:
                    self._host.remove(self._mark)        # проба не началась — отметке не о чем говорить
                raise
            if self._trial is not None:
                self._trial.text = text                  # таблица другая, срок — прежний: пробу нельзя продлить
                return
            span = seconds * self._scale
            trial = _Trial(self._clock() + span, text)
            if self._timers:
                trial.timer = threading.Timer(span, self._expire, args=(trial,))
                trial.timer.daemon = True
                trial.timer.start()
            self._trial = trial
            log.warning("файервол хоста: пробная таблица на %d с", seconds)

    def try_end(self) -> bool:
        with self._lock:
            if self._trial is None:
                return self._orphan()                    # оборванная перезапуском, чья принятая не встала, — тоже проба
            self._back("проба снята командой")
            return True

    # ── чтения ───────────────────────────────────────────────────────────────
    def state(self) -> HostState:
        with self._lock.within(gate.READ):
            held = self._desired.get(RESOURCE)
            doc = self._k.table()
            marked = has_chain(doc, TRIAL_CHAIN)
            left = self._left() if self._trial is not None else 0
            if left and not marked:
                left = 0                                 # пробную таблицу в ядре сменили мимо службы хоста: пробы уже нет
            # проба кончилась (срок вышел или её оборвал перезапуск), а в ядре всё ещё пробная таблица:
            # принятая не вернулась — просто «пробы нет» было бы неправдой о ядре
            over = marked and not left
            return HostState(table=doc is not None, accepted=held is not None,
                             in_file=held is not None and self._k.file_text() == _text(held.body),
                             nat=self._k.nat(doc), try_left=left, try_over=over)

    def accepted(self) -> HostSpec | None:
        try:
            held = self._desired.get(RESOURCE, strict=True)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            # образ есть, а не прочитан: «принятой нет» здесь было бы неправдой — по нему решают,
            # стоит ли правило входа из туннеля и ставить ли таблицу как впервые
            raise ApiError("failed", {"why": "read", "path": self._image_path}) from None
        if held is None:
            return None
        got = held.body.get("spec") if isinstance(held.body, dict) else None
        try:
            spec = decode(HostSpec, got)
        except (ApiError, TypeError, ValueError):
            spec = None
        if not isinstance(spec, HostSpec):
            raise ApiError("failed", {"why": "read", "path": self._image_path})
        return spec

    def render(self, spec: HostSpec) -> str:
        text, _body = image_of(spec)
        if len(text) > TABLE_TEXT:
            raise ApiError("limit", {"why": "text", "max": TABLE_TEXT})
        return text

    def live(self, name: str) -> SetLive:
        if name not in table.SETS:
            raise invalid("name", "unknown")
        return self._k.live(name)

    def counters(self, name: str) -> tuple[Counted, ...]:
        if name not in table.SETS:
            raise invalid("name", "unknown")
        return self._k.counters(name)

    def relay(self) -> Relay:
        return self._k.relay()

    # ── старт и такт ─────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт службы хоста: отметка «шла проба» — значит, процесс оборвался в её окне
        (или хост перезагружался): ядру — принятая, отметка — прочь. Затем та же
        сверка, что у такта: таблицы в ядре нет (служба nftables не загрузила
        файл при старте системы), файл не тот — принятая ставится сейчас, до
        первой команды, а не через период такта."""
        with self._lock:
            self._orphan()
            held = self._desired.get(RESOURCE)
            if held is not None and self._drifted(held.body):
                log.warning("файервол хоста при старте разошёлся с принятым — возвращаю")
                self._k.accept(_text(held.body), pin=False)

    def check(self) -> None:
        """Такт: срок пробы (если таймер не сработал) и расхождение ядра или
        файла с принятой таблицей. В окне пробы принятая не возвращается.
        Замок занят командой — такт пропускает круг (срок пробы стережёт таймер)."""
        with self._lock.idle() as free:
            if not free:
                return
            self._orphan()                               # на старте не вышло — пробуем, пока не выйдет
            self._displaced()
            if self._trial is not None:
                if self._clock() < self._trial.until:
                    return
                self._back("срок пробы вышел")
            held = self._desired.get(RESOURCE)
            if held is None:
                return
            if self._drifted(held.body):
                log.warning("файервол хоста разошёлся с принятым — возвращаю")
                self._k.accept(_text(held.body), pin=False)

    def stop(self) -> None:
        """Остановка службы хоста: проба кончается здесь же — ядру принятая. Иначе пробная
        таблица стояла бы в ядре без срока всё время, пока службу хоста не поднимут снова
        (обновление, отказ запуска). Не вышло — отметка остаётся, старт вернёт."""
        with self._lock.within(STOP_WAIT_S):
            if self._trial is None:
                return
            try:
                self._back("служба хоста останавливается")
            except ApiError as e:
                log.error("файервол хоста: принятая таблица при остановке не встала (%s %r) — вернёт старт", e.name, e.data)
                if self._trial.timer is not None:
                    self._trial.timer.cancel()

    # ── принятая ─────────────────────────────────────────────────────────────
    def _orphan(self) -> bool:
        """Отметка есть, а пробы в памяти нет — её оборвал перезапуск. `True` — так и было."""
        if self._trial is not None or self._mark is None or not self._host.exists(self._mark):
            return False
        held = self._desired.get(RESOURCE)
        if held is not None:
            log.warning("файервол хоста: проба оборвана перезапуском — возвращаю принятую таблицу")
            self._k.load(_text(held.body))
        self._host.remove(self._mark)
        return True

    def _again(self, text: str, body: object) -> HostPut:
        """Команда с той же таблицей, что принята. В окне пробы хост не трогается —
        проба идёт дальше. Срок пробы вышел, а принятая не вернулась, — эта команда
        её и возвращает. Вне пробы — сверка такта: в ядре или в файле не то —
        принятая ставится заново, и ответ говорит «поставлена»: «применена» при
        пустом ядре была бы неправдой до следующего такта."""
        if self._trial is not None:
            if self._clock() < self._trial.until:
                return HostPut(False, False)
            self._back("срок пробы вышел")
            return HostPut(True, True)
        touched = self._orphan()
        if self._drifted(body):
            log.warning("файервол хоста разошёлся с принятым — возвращаю")
            self._k.accept(text)
            touched = True
        return HostPut(touched, False)

    def _drifted(self, body: object) -> bool:
        """Ядро или файл загрузки разошлись с принятой: файл не тот, таблицы или
        набора подсетей туннеля в ядре нет, набор устройств администратора не тот
        (он стоит в обеих формах таблицы: на нём держится вход по SSH из туннеля)."""
        if self._k.file_text() != _text(body):
            return True
        seen = self._k.live(table.SET_TUNNEL_NETS)
        admin = self._k.live(table.SET_TUNNEL_ADMIN)
        return not seen.present or set(admin.elems) != set(_admin(body))

    # ── проба ────────────────────────────────────────────────────────────────
    def _left(self) -> int:
        """Секунд до конца пробы — в секундах договора, а не процесса."""
        assert self._trial is not None
        return max(0, math.ceil((self._trial.until - self._clock()) / self._scale))

    def _expire(self, trial: _Trial) -> None:
        # таймер срока пробы — не команда: отказ «занято» оставил бы пробную таблицу стоять. Ждём
        # идущую команду, сколько она может идти; не дождались — срок доберёт такт
        with self._lock.within(EXPIRE_WAIT_S):
            if self._trial is trial:
                try:
                    self._back("срок пробы вышел")
                except ApiError as e:
                    log.error("файервол хоста: принятая таблица после пробы не встала (%s %r) — вернёт такт", e.name, e.data)

    def _displaced(self) -> None:
        """Такт: проба числится, а её таблицы в ядре уже нет (метки нет) — таблицу
        сменили мимо службы хоста. Пробы больше нет — ядру принятая. Принятая не встала —
        проба всё равно снята: пробовать нечего, расхождение с принятой вернёт такт.
        Чтение состояния само ничего не возвращает — оно лишь отвечает, что пробы нет."""
        if self._trial is None or self._k.marked():
            return
        try:
            self._back("пробную таблицу в ядре сменили мимо службы хоста")
        except ApiError as e:
            log.error("файервол хоста: принятая таблица после сорванной пробы не встала (%s %r) — вернёт такт", e.name, e.data)
            self._forget()

    def _back(self, why: str) -> None:
        """Ядру — принятая таблица, пробы больше нет. Отказ хоста — наружу:
        проба остаётся числиться, срок её вышел — такт попробует снова, а
        чтение состояния до тех пор отвечает `try_over`."""
        held = self._desired.get(RESOURCE)
        if held is not None:
            self._k.load(_text(held.body))
        log.warning("файервол хоста: %s — в ядре принятая таблица", why)
        self._forget()

    def _forget(self) -> None:
        if self._trial is None:
            return
        if self._trial.timer is not None:
            self._trial.timer.cancel()
        self._trial = None
        if self._mark is None:
            return
        try:
            self._host.remove(self._mark)
        except (ApiError, OSError) as e:
            log.warning("файервол хоста: отметка пробы не снята: %s", e)


def _text(body: object) -> str:
    return str(body.get("text", "")) if isinstance(body, dict) else ""


def _admin(body: object) -> list[str]:
    got = body.get("tunnel_admin4") if isinstance(body, dict) else None
    return [str(a) for a in got] if isinstance(got, list) else []
