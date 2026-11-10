"""guard.py — таблица файервола хоста `inet awg_bot_guard`: принятая и пробная.

**Принятая таблица** — та, что должна стоять: она в ядре и в файле, который
система грузит при старте. Команда с той же таблицей хост не трогает; с
другой — проверка (`nft -c`), файл, ядро; ядро не приняло — прежний файл
возвращён, отказ. Такт возвращает таблицу, если её снесли, файл правили или
набор устройств с полным доступом разошёлся с принятым.

**Пробная таблица** — ставится только в ядро и только на срок: файл загрузки
её не видит, срок не продлевается. Срок вышел — ядро возвращается к
принятой. Так включают фильтр входа, не рискуя запереть себя: пока тот, кто
пробует, не принял решение, ничего долговечного не изменилось. Кончается
проба одним из пяти путей, и итог у всех один — в ядре принятая:

  срок             core сам, по таймеру (и тактом — если таймер не сработал)
  снятие           команда `try_end`
  другая принятая  команда `put` с новой таблицей: она встаёт в ядро и в файл,
                   пробовать больше нечего — ответ говорит, что проба снята
  перезапуск       остановка core возвращает ядру принятую сама; оборвался
                   процесс — на диске осталась отметка «шла проба», и по ней
                   принятую возвращает старт
  смена мимо core  таблицу в ядре сменил не core (перезапуск службы nftables,
                   `nft flush ruleset`): пробная таблица несёт цепочку-метку,
                   метки нет — пробы нет: чтение состояния сразу отвечает «проба
                   не идёт», принятую ядру возвращает такт

Что пробовать, сколько ждать и кто вправе подтвердить — не здесь: core
держит срок, решения принимает тот, кто командует.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Final

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.fw.host import render as table
from awgbot.core.fw.model import TRY_MAX, TRY_MIN, Counted, HostPut, HostSpec, HostState, Relay, SetLive
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host, tail
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "fw.host"
RULES_DIR: Final = "/etc/nftables.d"
RULES_FILE: Final = RULES_DIR + "/awg-bot-guard.nft"      # принятая таблица: её грузит система при старте
MAIN_CONF: Final = "/etc/nftables.conf"
# Потолки шагов: самая длинная команда (первая постановка — проверка, загрузка,
# включение службы) и самая длинная проба (чтение метки, проверка, загрузка)
# укладываются в свой класс времени с запасом на ответ об отказе.
APPLY_S: Final = timeouts.LOCAL_APPLY / 3
ENABLE_S: Final = 10.0                                     # `systemctl enable` — короткий потолок, как у всех вызовов systemctl
READ_S: Final = timeouts.LOCAL_READ - 1.0
EXPIRE_WAIT_S: Final = timeouts.LOCAL_APPLY * 2            # таймер срока пробы ждёт идущую команду столько
STOP_WAIT_S: Final = timeouts.LOCAL_APPLY / 2              # остановка core ждёт идущую команду столько
READ_MAX: Final = 8 << 20


@dataclass
class _Trial:
    until: float                                      # срок по часам процесса
    text: str
    timer: threading.Timer | None = None


# Пробная таблица несёт пустую цепочку-метку. Таблицу в ядре в окне пробы может
# сменить не core (перезапуск службы nftables грузит файл с принятой, `nft flush
# ruleset` сносит всё) — без метки core считал бы, что проба идёт, а человек
# проверял бы вход на прежней таблице и подтвердил бы непроверенную.
TRIAL_CHAIN: Final = "awg_trial"


def _trial_text(text: str) -> str:
    return text + f"add chain {table.FAMILY} {table.NAME} {TRIAL_CHAIN}\n"


class Guard:
    def __init__(self, host: Host, desired: Desired, state: Path, *,
                 clock: Callable[[], float] = time.monotonic, rules_file: str = RULES_FILE,
                 main_conf: str = MAIN_CONF, timers: bool = True) -> None:
        """`state` — каталог состояния core (отметка «шла проба»); `timers` —
        заводить ли таймер срока (без него срок проверяет только такт)."""
        self._host: Final = host
        self._desired: Final = desired
        self._mark: Final = str(state / "fw-host-trial")
        self._clock: Final = clock
        self._file: Final = rules_file
        self._dir: Final = str(Path(rules_file).parent)  # его и подключает общий конфиг: include "<каталог>/*.nft"
        self._conf: Final = main_conf
        self._timers: Final = timers
        # постановка — до 50 с: ожиданию остаётся 8 с класса «применение»; такт замок не ждёт
        self._lock: Final = Gate("fw", 8.0, again=True)
        self._trial: _Trial | None = None

    # ── команды ──────────────────────────────────────────────────────────────
    def put(self, spec: HostSpec) -> HostPut:
        text, body = self._image(spec)
        with self._lock:
            held = self._desired.get(RESOURCE)
            if held is not None and _text(held.body) == text:
                return HostPut(False, False)             # та же таблица: хост не трогается, проба идёт дальше
            tried = self._trial is not None
            self._desired.put(RESOURCE, body, (held.gen if held is not None else 0) + 1,
                              lambda _held: self._accept(text))
            self._forget()                               # в ядре новая принятая — пробовать больше нечего
            return HostPut(True, tried)

    def try_(self, spec: HostSpec, seconds: int) -> None:
        if not TRY_MIN <= seconds <= TRY_MAX:
            raise invalid("seconds", "range")
        text, _body = self._image(spec)
        with self._lock:
            if self._desired.get(RESOURCE) is None:
                raise invalid("spec", "no_accepted")     # возвращаться было бы не к чему
            if self._trial is not None and not self._marked():
                self._forget()                           # прежнюю пробу сорвали мимо core: эта — новая, со своим сроком
            self._check(_trial_text(text))
            if self._trial is None:
                self._host.write(self._mark, b"1\n", mode=0o600)   # до ядра: упади процесс после — старт вернёт принятую
            try:
                self._load(_trial_text(text))
            except ApiError:
                if self._trial is None:
                    self._host.remove(self._mark)        # проба не началась — отметке не о чем говорить
                raise
            if self._trial is not None:
                self._trial.text = text                  # таблица другая, срок — прежний: пробу нельзя продлить
                return
            trial = _Trial(self._clock() + seconds, text)
            if self._timers:
                trial.timer = threading.Timer(seconds, self._expire, args=(trial,))
                trial.timer.daemon = True
                trial.timer.start()
            self._trial = trial
            log.warning("файервол хоста: пробная таблица на %d с", seconds)

    def try_end(self) -> bool:
        with self._lock:
            if self._trial is None:
                return False
            self._back("проба снята командой")
            return True

    def state(self) -> HostState:
        with self._lock.within(gate.READ):
            held = self._desired.get(RESOURCE)
            doc = self._json(["list", "table", table.FAMILY, table.NAME])
            left = max(0, math.ceil(self._trial.until - self._clock())) if self._trial is not None else 0
            if left and not _has_chain(doc, TRIAL_CHAIN):
                left = 0                                 # пробную таблицу в ядре сменили мимо core: пробы уже нет
            rules = [x["rule"] for x in doc if isinstance(x, dict) and isinstance(x.get("rule"), dict)] if doc else []
            return HostState(table=doc is not None, accepted=held is not None,
                             in_file=held is not None and self._file_text() == _text(held.body),
                             nat=any("masquerade" in json.dumps(r) for r in rules), try_left=left)

    def live(self, name: str) -> SetLive:
        if name not in table.SETS:
            raise invalid("name", "unknown")
        doc = self._json(["list", "set", table.FAMILY, table.NAME, name])
        if doc is None:
            return SetLive(False)
        return SetLive(True, tuple(sorted({_elem(el) for s in _sets(doc) for el in s.get("elem", []) or []} - {""})))

    def counters(self, name: str) -> tuple[Counted, ...]:
        if name not in table.SETS:
            raise invalid("name", "unknown")
        doc = self._json(["list", "set", table.FAMILY, table.NAME, name])
        out: dict[str, int] = {}
        for s in _sets(doc or []):
            for el in s.get("elem", []) or []:
                addr, packets = _elem(el), 0
                if isinstance(el, dict) and isinstance(el.get("elem"), dict) and isinstance(el["elem"].get("counter"), dict):
                    packets = int(el["elem"]["counter"].get("packets") or 0)
                if addr:
                    out[addr] = max(out.get(addr, 0), packets)
        return tuple(Counted(addr, out[addr]) for addr in sorted(out))

    def relay(self) -> Relay:
        doc = self._json(["list", "chain", table.FAMILY, table.NAME, "prerouting"])
        total, found = 0, False
        for item in doc or []:
            rule = item.get("rule") if isinstance(item, dict) else None
            expr = (rule or {}).get("expr") or []
            if not any(isinstance(e, dict) and "dnat" in e for e in expr):
                continue
            for e in expr:
                if isinstance(e, dict) and isinstance(e.get("counter"), dict):
                    total += int(e["counter"].get("packets") or 0)
                    found = True
        return Relay(found, total)

    # ── старт и такт ─────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт core: отметка «шла проба» — значит, процесс оборвался в её окне
        (или хост перезагружался): ядру — принятая, отметка — прочь."""
        with self._lock:
            self._orphan()

    def _orphan(self) -> None:
        """Отметка есть, а пробы в памяти нет — её оборвал перезапуск."""
        if self._trial is not None or not self._host.exists(self._mark):
            return
        held = self._desired.get(RESOURCE)
        if held is not None:
            log.warning("файервол хоста: проба оборвана перезапуском — возвращаю принятую таблицу")
            self._load(_text(held.body))
        self._host.remove(self._mark)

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
            text = _text(held.body)
            wrong = self._file_text() != text
            if not wrong:
                seen = self.live(table.SET_TUNNEL_NETS)
                admin = self.live(table.SET_TUNNEL_ADMIN) if _filtered(held.body) else None
                wrong = not seen.present or (admin is not None and set(admin.elems) != set(_admin(held.body)))
            if wrong:
                log.warning("файервол хоста разошёлся с принятым — возвращаю")
                self._accept(text)

    def stop(self) -> None:
        """Остановка core: проба кончается здесь же — ядру принятая. Иначе пробная
        таблица стояла бы в ядре без срока всё время, пока core не поднимут снова
        (обновление, отказ запуска). Не вышло — отметка остаётся, старт вернёт."""
        with self._lock.within(STOP_WAIT_S):
            if self._trial is None:
                return
            try:
                self._back("core останавливается")
            except ApiError as e:
                log.error("файервол хоста: принятая таблица при остановке не встала (%s %r) — вернёт старт", e.name, e.data)
                if self._trial.timer is not None:
                    self._trial.timer.cancel()

    # ── проба ────────────────────────────────────────────────────────────────
    def _expire(self, trial: _Trial) -> None:
        # таймер срока пробы — не команда: отказ «занято» оставил бы пробную таблицу стоять. Ждём
        # идущую команду, сколько она может идти; не дождались — срок доберёт такт
        with self._lock.within(EXPIRE_WAIT_S):
            if self._trial is trial:
                try:
                    self._back("срок пробы вышел")
                except ApiError as e:
                    log.error("файервол хоста: принятая таблица после пробы не встала (%s %r) — вернёт такт", e.name, e.data)

    def _marked(self) -> bool:
        """Стоит ли в ядре метка пробной таблицы."""
        return self._json(["list", "chain", table.FAMILY, table.NAME, TRIAL_CHAIN]) is not None

    def _displaced(self) -> None:
        """Такт: проба числится, а её таблицы в ядре уже нет (метки нет) — таблицу
        сменили мимо core. Пробы больше нет — ядру принятая. Принятая не встала —
        проба всё равно снята: пробовать нечего, расхождение с принятой вернёт такт.
        Чтение состояния само ничего не возвращает — оно лишь отвечает, что пробы нет."""
        if self._trial is None or self._marked():
            return
        try:
            self._back("пробную таблицу в ядре сменили мимо core")
        except ApiError as e:
            log.error("файервол хоста: принятая таблица после сорванной пробы не встала (%s %r) — вернёт такт", e.name, e.data)
            self._forget()

    def _back(self, why: str) -> None:
        """Ядру — принятая таблица, пробы больше нет. Отказ хоста — наружу:
        проба остаётся числиться, срок её вышел — такт попробует снова."""
        held = self._desired.get(RESOURCE)
        if held is not None:
            self._load(_text(held.body))
        log.warning("файервол хоста: %s — в ядре принятая таблица", why)
        self._forget()

    def _forget(self) -> None:
        if self._trial is None:
            return
        if self._trial.timer is not None:
            self._trial.timer.cancel()
        self._trial = None
        try:
            self._host.remove(self._mark)
        except (ApiError, OSError) as e:
            log.warning("файервол хоста: отметка пробы не снята: %s", e)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _image(self, spec: HostSpec) -> tuple[str, dict[str, object]]:
        try:
            text = table.render(spec)
        except ValueError as e:
            log.warning("файервол хоста: %s", e)
            raise invalid("spec", "shape") from None
        return text, {"text": text, "filter": bool(spec.filter), "admin4": sorted(spec.tunnel_admin4)}

    def _check(self, text: str) -> None:
        self._host.run(["nft", "-c", "-f", "-"], timeout=APPLY_S, stdin=text.encode("utf-8"))

    def _load(self, text: str) -> None:
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=text.encode("utf-8"))

    def _file_text(self) -> str | None:
        try:
            return self._host.read(self._file, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError:
            return None

    def _accept(self, text: str) -> None:
        """Проверить, записать файл загрузки, поставить в ядро. Порядок важен:
        файл не опережает проверку; ядро не приняло — прежний файл возвращён."""
        self._check(text)
        prev = self._file_text()
        first = prev is None
        self._host.mkdir(str(Path(self._file).parent))
        self._host.write(self._file, text.encode("utf-8"), mode=0o644)
        try:
            self._host.run(["nft", "-f", self._file], timeout=APPLY_S)
        except ApiError:
            try:
                if prev is None:
                    self._host.remove(self._file)        # первого файла не было — отвергнутый не оставлять
                else:
                    self._host.write(self._file, prev.encode("utf-8"), mode=0o644)
            except (ApiError, OSError) as e:
                log.error("файервол хоста: прежний файл таблицы не возвращён: %s", e)
            raise
        if first:
            self._persist()

    def _persist(self) -> None:
        """Первое появление таблицы на хосте: закрепить её загрузку при старте —
        строка `include` в общем конфиге nftables и включённая служба. Не вышло —
        строка в журнал: таблица стоит, но перезагрузку может не пережить."""
        try:
            try:
                cur = self._host.read(self._conf, limit=READ_MAX).decode("utf-8", "replace")
            except FileNotFoundError:
                cur = ""
            if self._dir not in cur:
                head = "" if cur else "#!/usr/sbin/nft -f\n"
                self._host.write(self._conf, (cur + head + f'\ninclude "{self._dir}/*.nft"\n').encode("utf-8"), mode=0o644)
                log.info("файервол хоста: include в %s", self._conf)
            done = self._host.run(["systemctl", "enable", "nftables"], timeout=ENABLE_S, ok=range(256))
            if done.code != 0:
                log.warning("файервол хоста: служба nftables не включена (%s) — таблица может не пережить перезагрузку",
                            tail(done.err or done.out))
        except (ApiError, OSError) as e:
            log.warning("файервол хоста: загрузка таблицы при старте не закреплена: %s", e)

    def _json(self, args: list[str]) -> list[Any] | None:
        """`nft -j <args>`: список объектов ответа; None — таблицы, набора или цепочки нет."""
        done = self._host.run(["nft", "-j", *args], timeout=READ_S, ok=(0, 1))
        if done.code != 0:
            return None
        try:
            doc = json.loads(done.out or "{}").get("nftables", [])
        except (ValueError, AttributeError):
            raise ApiError("failed", {"cmd": "nft", "why": "output"}) from None
        return doc if isinstance(doc, list) else []


def _has_chain(doc: list[Any] | None, name: str) -> bool:
    return any(isinstance(x, dict) and isinstance(x.get("chain"), dict) and x["chain"].get("name") == name
               for x in doc or [])


def _text(body: object) -> str:
    return str(body.get("text", "")) if isinstance(body, dict) else ""


def _filtered(body: object) -> bool:
    return bool(body.get("filter")) if isinstance(body, dict) else False


def _admin(body: object) -> list[str]:
    got = body.get("admin4") if isinstance(body, dict) else None
    return [str(a) for a in got] if isinstance(got, list) else []


def _sets(doc: list[Any]) -> list[dict[str, Any]]:
    return [x["set"] for x in doc if isinstance(x, dict) and isinstance(x.get("set"), dict)]


def _elem(el: Any) -> str:
    """Элемент набора из ответа nft → строка: адрес или «адрес/длина»."""
    if isinstance(el, str):
        return el
    if isinstance(el, dict):
        if isinstance(el.get("prefix"), dict):
            return f"{el['prefix'].get('addr')}/{el['prefix'].get('len')}"
        if "elem" in el:
            inner = el["elem"]
            return _elem(inner.get("val") if isinstance(inner, dict) else inner)
        if "val" in el:
            return _elem(el["val"])
    return ""
