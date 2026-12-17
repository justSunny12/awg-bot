"""lists.py — списки доменов транзита: конфиг резолвера «домен → наборы».

Резолвер пользователей кладёт адреса ответов в наборы таблицы транзита по
директивам своего конфига: домен и все его поддомены — в названные наборы.
Этот файл служба хоста пишет сама, из структуры «набор → домены»: текст конфига ей
никто не передаёт. Резолвер работает от root и понимает директивы, которые
читают и пишут файлы и уводят запросы на чужой сервер имён, — строка с
переводом строки внутри домена стала бы одной из них. Поэтому домен и имя
набора проверяются по форме здесь же, у текста, а файл собирается целиком:
правка по месту значила бы второй источник истины (файл против образа).

Применение — одним шагом на все списки: рестарт резолвера роняет кэш имён
всем пользователям, и по рестарту на список было бы по провалу на профиль.
Именно рестарт, а не перечитывание: по сигналу резолвер перечитывает файл
имён, но не конфиг. Порядок: новый файл, проверка резолвером (`--test`),
рестарт, факт: главный процесс юнита слушает порт 53 (окно `BIND_WAIT_S`, всё ожидание — до `BOUND_S`;
постановка с ожиданием замка укладывается в класс «скрипт»). Не прошло —
прежний файл возвращён (или новый убран), отказ `failed`; образ не принят, и следующая команда с теми же списками пробует
заново.

Такт возвращает файл, если его правили руками или сняли, — но только на
хосте, где обвязка транзита закреплена своим юнитом (тот же признак, что у
перехвата DNS): после её отката резолвера может не быть вовсе.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Callable, Final, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host, exit_failed, read_failed, run_unit, write_failed
from awgbot.core.route import table
from awgbot.core.route._res import CONF_DIR, FAMILY, MAIN_CONF, PINNED, TABLE
from awgbot.core.route.model import DOMAINS, DomainList
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.domains"
READ_MAX: Final = 16 << 20
TEST_S: Final = timeouts.LOCAL_SCRIPT / 4               # проверка конфига резолвером
RESTART_S: Final = timeouts.LOCAL_SCRIPT / 4            # рестарт резолвера
PEEK_S: Final = 1.0                                      # одной программе взгляда; не ответила — «не узнать»
LOOK_S: Final = 2 * PEEK_S                               # взгляд: главный процесс юнита и слушатели :53
BIND_WAIT_S: Final = 3.0                                 # окно: взгляд за его концом, никого не увидевший, — отказ
BIND_STEP_S: Final = 0.2
# всё ожидание привязки в худшем случае: последний взгляд в окне кончается до его конца, за концом — не больше
# двух взглядов (увидевший экземпляр и подтверждающий)
BOUND_S: Final = BIND_WAIT_S + 2 * (BIND_STEP_S + LOOK_S)
WORK_S: Final = TEST_S + RESTART_S + BOUND_S + RESTART_S  # постановка под замком (с рестартом отката)
LOCK_S: Final = 20.0                                     # ожидание замка: с работой — в пределах класса «скрипт»
DOMAIN_MAX: Final = 253
_LABEL: Final = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_UNIT: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}")
HEAD: Final = (
    "# Сгенерировано awg-bot. Правки будут перезаписаны.",
    "# Домены, которым нужен РОССИЙСКИЙ адрес: они и уходят на шлюз.",
    "# Всё остальное выходит зарубежным адресом обычным путём.",
    "# Общий список — в общий набор; личные добавления — в набор профиля.",
    "# Директива действует на домен и все его поддомены.",
    "",
)


def is_domain(text: str) -> bool:
    """Готовый домен: метки из строчных букв, цифр и дефиса через точку, не
    меньше двух. Ничего другого в конфиг резолвера не идёт."""
    if not isinstance(text, str) or not text or len(text) > DOMAIN_MAX:
        return False
    labels = text.split(".")
    return len(labels) >= 2 and all(_LABEL.fullmatch(label) is not None for label in labels)


def set_ref(name: str) -> str:
    """Как набор таблицы транзита называется в директиве резолвера."""
    return f"4#{FAMILY}#{TABLE}#{name}"


def body_of(lists: Sequence[DomainList]) -> list[list[object]]:
    """Образ списков: `[[набор, [домены по алфавиту без повторов]], …]` по имени набора —
    те же списки в другом порядке команды — тот же образ (резолвер не трогается). Имя
    набора или домен не по форме, набор назван дважды — `invalid`; доменов больше предела
    — `limit`."""
    seen: set[str] = set()
    out: list[list[object]] = []
    total = 0
    for item in lists:
        if not table.is_name(item.name) or item.name in seen:
            raise invalid("lists", "name")
        seen.add(item.name)
        if not all(is_domain(d) for d in item.domains):
            raise invalid("lists", "domain")
        domains = sorted(set(item.domains))
        total += len(domains)
        out.append([item.name, domains])
    if total > DOMAINS:
        raise ApiError("limit", {"why": "domains", "max": DOMAINS})
    return sorted(out, key=lambda item: str(item[0]))


def render(body: Sequence[Sequence[object]]) -> str:
    """Текст конфига: по строке на домен, наборы — в порядке списков. Форма
    проверяется и здесь: образ мог быть прочитан с диска."""
    per_domain: dict[str, list[str]] = {}
    for name, domains in body:
        if not isinstance(name, str) or not table.is_name(name) or not isinstance(domains, list):
            raise ValueError("образ списков не по форме: набор")
        for domain in domains:
            if not is_domain(domain):
                raise ValueError("образ списков не по форме: домен")
            sets = per_domain.setdefault(domain, [])
            if name not in sets:
                sets.append(name)
    lines = [*HEAD]
    lines += [f"nftset=/{domain}/{','.join(set_ref(s) for s in per_domain[domain])}" for domain in sorted(per_domain)]
    lines.append("")
    return "\n".join(lines)


class Lists:
    def __init__(self, host: Host, desired: Desired, *, conf: str, unit: str, scale: float = 1.0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        """`conf` — файл списков в конфиге резолвера, `unit` — его служба. `scale` — множитель сроков
        процесса: ожидание привязки адреса после рестарта (сроки программ умножает сам хост)."""
        if _UNIT.fullmatch(unit) is None:
            raise ValueError("имя службы резолвера не по форме")
        self._host: Final = host
        self._desired: Final = desired
        self._conf: Final = conf
        self._unit: Final = unit
        self._wait_s: Final = BIND_WAIT_S * scale
        self._step_s: Final = BIND_STEP_S * scale
        self._clock: Final = clock
        self._sleep: Final = sleep
        self._lock: Final = Gate("lists", LOCK_S)

    @property
    def unit(self) -> str:
        """Служба резолвера — её имя нужно и фактам обвязки."""
        return self._unit

    # ── команда ──────────────────────────────────────────────────────────────
    def put(self, lists: tuple[DomainList, ...]) -> bool:
        body = body_of(lists)
        text = render(body)
        with self._lock:
            held = self._desired.get(RESOURCE)
            if held is not None and held.body == body:
                # Списки те же (сверка шлёт их на каждом проходе): образ не переписывается —
                # незачем писать на диск раз в минуту. Файл могли править — он приводится.
                self._apply(text)
                return False
            self._desired.put(RESOURCE, body, (held.gen if held is not None else 0) + 1,
                              lambda _held: self._apply(text))
            return True

    # ── такт ─────────────────────────────────────────────────────────────────
    def check(self) -> None:
        """Файл списков разошёлся с принятым (правили руками, сняли) — вернуть.
        Только там, где обвязка транзита закреплена на хосте. Замок занят
        командой — такт пропускает круг."""
        with self._lock.idle() as free:
            if not free:
                return
            held = self._desired.get(RESOURCE)
            if held is None or not self._host.exists(PINNED):
                return
            try:
                text = render(held.body)
            except (ValueError, TypeError):
                log.error("принятые списки доменов не по форме — файл резолвера не трогаю")
                return
            if self._read() != text:
                log.warning("конфиг списков резолвера разошёлся с принятым — возвращаю")
                self._apply(text)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _read(self) -> str | None:
        try:
            return self._host.read(self._conf, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(self._conf, e) from None

    def _apply(self, text: str) -> None:
        old = self._read()
        if old == text:
            return                                   # рестарт без смены содержимого только уронил бы кэш имён
        try:
            self._host.write(self._conf, text.encode("utf-8"), mode=0o644)
        except FileNotFoundError as e:
            # каталог дополнений своего экземпляра заводит скрипт резолвера (развёртывание транзита зовёт
            # его входом ensure); снесли руками — файл списков не теряется: каталог заводится здесь
            try:
                self._make_dirs()
                self._host.write(self._conf, text.encode("utf-8"), mode=0o644)
            except OSError:
                raise write_failed(self._conf, e) from None
        except OSError as e:
            raise write_failed(self._conf, e) from None
        try:
            in_dir = os.path.dirname(self._conf) == CONF_DIR
            # файл в каталоге дополнений экземпляра проверяется его главным файлом — тем, что даёт
            # экземпляру юнит: повтор ключа между файлами виден только так
            done = self._host.run(["dnsmasq", "--test", "--conf-file=" + (MAIN_CONF if in_dir else self._conf)],
                                  timeout=TEST_S, ok=range(256))
            if done.code != 0:
                raise exit_failed("dnsmasq", done, "test")
        except ApiError:
            self._back(old)                          # прежний файл: следующая команда попробует заново целиком
            raise
        try:
            # срез по сроку — `timeout{why: unit}`: резолвер ещё перезапускается, исход не узнан
            done = run_unit(self._host, ["systemctl", "restart", self._unit], timeout=RESTART_S)
            if done.code != 0:
                raise exit_failed("systemctl", done, "restart")
            if not self._bound():
                # «активен», а адреса не занял — для пользователей то же, что упавший рестарт
                raise exit_failed("systemctl", done, "restart")
        except ApiError:
            # резолвер с новым файлом не поднялся и сейчас, скорее всего, лежит: прежний файл —
            # и ещё один рестарт уже на нём (без этого DNS не было бы у всех до следующей команды)
            self._back(old)
            try:
                run_unit(self._host, ["systemctl", "restart", self._unit], timeout=RESTART_S)
            except ApiError as e:
                log.error("резолвер на прежнем конфиге списков не перезапущен: %s %r", e.name, e.data)
            raise

    def _bound(self) -> bool:
        """Юнит Type=simple «активен» сразу после рестарта, а отказ привязки адреса приходит позже: судим по
        факту, опросом. Один занятый адрес значит все: с bind-interfaces экземпляр, не привязавший любой из
        своих адресов, выходит, — но выход приходит не сразу, поэтому факт — два взгляда подряд тем же
        главным процессом. Взгляд, кончившийся за концом окна и никого не увидевший, — отказ; увидевший
        экземпляр получает ещё один взгляд, последний: так исправный резолвер не откатывается из-за медленного
        взгляда, а за концом окна идёт не больше двух взглядов (`BOUND_S`)."""
        end = self._clock() + self._wait_s
        seen: str | None = None
        last = False                                  # этот взгляд — подтверждающий за концом окна
        while True:
            pid = self._listener()
            if pid is not None and pid == seen:
                return True
            late = self._clock() >= end
            if last or (late and pid is None):
                return False
            last, seen = late, pid
            self._sleep(self._step_s)

    def _listener(self) -> str | None:
        """Главный процесс юнита, если он слушает порт 53; нет его, не слушает или не узнать (программа
        отказала) — `None`: опрос идёт дальше."""
        try:
            pid = self._host.run(["systemctl", "show", "-p", "MainPID", "--value", self._unit],
                                 timeout=PEEK_S).out.strip()
            if not pid.isdigit() or int(pid) == 0:
                return None
            out = self._host.run(["ss", "-Hlnup", "sport = :53"], timeout=PEEK_S).out
        except ApiError:
            return None
        return pid if f"pid={pid}," in out else None

    def _make_dirs(self) -> None:
        """Каталоги над файлом списков, каждый уровень (mkdir хоста заводит один)."""
        folder = os.path.dirname(self._conf)
        chain: list[str] = []
        while folder not in ("", "/") and not self._host.exists(folder):
            chain.append(folder)
            folder = os.path.dirname(folder)
        for one in reversed(chain):
            self._host.mkdir(one, mode=0o755)

    def _back(self, old: str | None) -> None:
        try:
            if old is None:
                self._host.remove(self._conf)
            else:
                self._host.write(self._conf, old.encode("utf-8"), mode=0o644)
        except (ApiError, OSError) as e:
            log.error("прежний конфиг списков резолвера не возвращён: %s", e)
