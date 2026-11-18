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
рестарт. Не прошло — прежний файл возвращён (или новый убран), отказ
`failed`; образ не принят, и следующая команда с теми же списками пробует
заново.

Такт возвращает файл, если его правили руками или сняли, — но только на
хосте, где обвязка транзита закреплена своим юнитом (тот же признак, что у
перехвата DNS): после её отката резолвера может не быть вовсе.

В гостевой зоне (`reload="watch"`) резолвер перезапускает не служба хоста, а юнит
наблюдения за файлом: запись ждёт факта перезапуска (`zonelists.py`).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Final, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.guest import DnsReload
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, read_failed, tail, write_failed
from awgbot.core.route import table
from awgbot.core.route._res import CONF_DIR, FAMILY, PINNED, TABLE
from awgbot.core.route.model import DOMAINS, DomainList
from awgbot.core.route.zonelists import ZoneApply
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.domains"
CONF_DIR_ARG: Final = "--conf-dir=" + CONF_DIR + ",.dpkg-dist,.dpkg-old,.dpkg-new"
READ_MAX: Final = 16 << 20
TEST_S: Final = timeouts.LOCAL_SCRIPT / 4               # проверка конфига резолвером
RESTART_S: Final = timeouts.LOCAL_SCRIPT / 4            # рестарт резолвера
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
    def __init__(self, host: Host, desired: Desired, *, conf: str, unit: str, reload: DnsReload = "unit",
                 zone: ZoneApply | None = None) -> None:
        """`conf` — файл списков в конфиге резолвера, `unit` — его служба; `reload` — как
        применяются списки: перезапуском юнита (хост) или наблюдением за файлом (`zone` — запись
        с ожиданием факта перезапуска резолвера зоны)."""
        if _UNIT.fullmatch(unit) is None:
            raise ValueError("имя службы резолвера не по форме")
        if reload == "watch" and zone is None:
            raise ValueError("списки зоны применяются наблюдением за файлом — нужен его исполнитель")
        self._host: Final = host
        self._desired: Final = desired
        self._conf: Final = conf
        self._unit: Final = unit
        self._zone: Final = zone if reload == "watch" else None
        # постановка — до 90 с (проверка, рестарт, рестарт при откате): ожиданию остаётся 20 с класса «скрипт»
        self._lock: Final = Gate("lists", 20.0)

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
        if self._zone is not None:
            self._zone.apply(text)
            return
        old = self._read()
        if old == text:
            return                                   # рестарт без смены содержимого только уронил бы кэш имён
        try:
            self._host.write(self._conf, text.encode("utf-8"), mode=0o644)
        except OSError as e:
            raise write_failed(self._conf, e) from None
        try:
            in_dir = os.path.dirname(self._conf) == CONF_DIR
            # файл в каталоге резолвера проверяется вместе с каталогом: голая проверка каталог не читает
            done = self._host.run(["dnsmasq", "--test", CONF_DIR_ARG if in_dir else "--conf-file=" + self._conf],
                                  timeout=TEST_S, ok=range(256))
            if done.code != 0:
                raise _failed("test", "dnsmasq", done)
        except ApiError:
            self._back(old)                          # прежний файл: следующая команда попробует заново целиком
            raise
        try:
            done = self._host.run(["systemctl", "restart", self._unit], timeout=RESTART_S, ok=range(256))
            if done.code != 0:
                raise _failed("restart", "systemctl", done)
        except ApiError:
            # резолвер с новым файлом не поднялся и сейчас, скорее всего, лежит: прежний файл —
            # и ещё один рестарт уже на нём (без этого DNS не было бы у всех до следующей команды)
            self._back(old)
            try:
                self._host.run(["systemctl", "restart", self._unit], timeout=RESTART_S, ok=range(256))
            except ApiError as e:
                log.error("резолвер на прежнем конфиге списков не перезапущен: %s %r", e.name, e.data)
            raise

    def _back(self, old: str | None) -> None:
        try:
            if old is None:
                self._host.remove(self._conf)
            else:
                self._host.write(self._conf, old.encode("utf-8"), mode=0o644)
        except (ApiError, OSError) as e:
            log.error("прежний конфиг списков резолвера не возвращён: %s", e)


def _failed(why: str, program: str, done: Done) -> ApiError:
    """Программа отказала: `failed{why, program, code, detail}` — `detail` хвостом её вывода."""
    return ApiError("failed", {"why": why, "program": program, "code": done.code, "detail": tail(done.err or done.out)})
