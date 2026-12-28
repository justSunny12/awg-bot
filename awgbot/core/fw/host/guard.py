"""guard.py — таблица файервола хоста `inet awg_bot_guard`: принятая.

**Принятая таблица** — та, что должна стоять: она в ядре и в файле, который
система грузит при старте. Команда с той же таблицей хост не трогает, если
таблица в ядре и файл на месте; с другой — проверка (`nft -c`), файл, ядро;
ядро не приняло — прежний файл возвращён, отказ. Таблицу, которую снесли
(юнит поставки не загрузил файл, `nft flush ruleset`, перезапуск чужой службы nftables), файл которой правили
или чей набор устройств администратора разошёлся с принятым, возвращает
одна и та же сверка — на старте службы хоста, на команде с той же таблицей и тактом;
старт и команда такта не ждут: без таблицы у пользователей VPN нет маскарада,
а вход снаружи без фильтра. Файл при старте системы грузит юнит поставки, а не
служба хоста. Образ принятой хранит и саму спецификацию: её отдаёт
чтение принятой (`host_accepted`). Вместе с таблицей — на команде, на старте и тактом — сверяются
разрешения пересылки подсетей туннеля в чужой цепочке FORWARD (`forward.py`): при чужом запрете
пересылки без них у пользователей нет интернета, с транзитом и без. Команде они достаются в
пределах остатка её класса времени по часам, остальное делает такт.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Final

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.fw.host import render as table
from awgbot.core.fw.host.forward import ForwardPermits
from awgbot.core.fw.host.kernel import HostTable
from awgbot.core.fw.host.parts import SpecError
from awgbot.core.fw.model import HostPut, HostSpec, HostState, SetLive
from awgbot.core.os import gate
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.proto.codec import decode, encode
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "fw.host"
# Класс «применение» команды постановки (60 с, из них ANSWER_S — на ответ): ожидание замка (LOCK_S),
# сверка (файл и два чтения ядра по `kernel.READ_S`), постановка (проверка и загрузка по
# `kernel.APPLY_S`) и подъём юнита загрузки после первого файла (`kernel.START_S`) —
# 8 + 2 × 4 + 2 × 20 + 2 = 58 из 58 в худшем случае; разрешения пересылки (чтение
# цепочки и до двух вставок на подсеть) сверх этого не досчитываются, а идут в остаток срока по
# часам от входа в команду: программа, чей потолок в остаток не укладывается, не запускается —
# её работу доделает такт.
LOCK_S: Final = 8.0
ANSWER_S: Final = 2.0


def _now() -> float:
    return time.monotonic()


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
    def __init__(self, host: Host, desired: Desired, *, image_path: str, kernel: HostTable | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        """`image_path` — путь образа принятой (для отказа чтения); `clock` — монотонные часы срока команды."""
        self._desired: Final = desired
        self._image_path: Final = image_path
        self._k: Final = kernel if kernel is not None else HostTable(host)
        self._clock: Final[Callable[[], float]] = clock if clock is not None else (lambda: _now())
        self._fwd: Final = ForwardPermits(host, self._clock)
        # такт замок не ждёт; команда ждёт LOCK_S — он в сумме потолков её класса (см. выше)
        self._lock: Final = Gate("fw", LOCK_S, again=True)

    # ── команды ──────────────────────────────────────────────────────────────
    def put(self, spec: HostSpec) -> HostPut:
        text, body = image_of(spec)
        until = self._clock() + timeouts.LOCAL_APPLY - ANSWER_S       # срок — от входа, до ожидания замка
        with self._lock:
            held = self._desired.get(RESOURCE)
            if held is not None and _text(held.body) == text:
                done = self._again(text, held.body)
                if held.body != body:
                    # таблица та же, спецификация названа иначе (порядок, имена без адресов): хост не
                    # трогается, а чтение принятой отвечает тем, что поставил этот вызов
                    self._desired.put(RESOURCE, body, held.gen + 1, lambda _held: None)
                self._fwd.ensure(spec.tunnel_nets4, until=until)
                return done
            self._desired.put(RESOURCE, body, (held.gen if held is not None else 0) + 1,
                              lambda _held: self._k.accept(text))
            self._fwd.ensure(spec.tunnel_nets4, until=until)
            return HostPut(True)

    # ── чтения ───────────────────────────────────────────────────────────────
    def state(self) -> HostState:
        with self._lock.within(gate.READ):
            held = self._desired.get(RESOURCE)
            doc = self._k.table()
            return HostState(table=doc is not None, accepted=held is not None,
                             in_file=held is not None and self._k.file_text() == _text(held.body),
                             nat=self._k.nat(doc))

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
            spec = decode(HostSpec, got, stored=True)        # образ мог записать код другого выпуска
        except (ApiError, TypeError, ValueError):
            spec = None
        if not isinstance(spec, HostSpec):
            raise ApiError("failed", {"why": "read", "path": self._image_path})
        return spec

    def live(self, name: str) -> SetLive:
        if name not in table.SETS:
            raise invalid("name", "unknown")
        return self._k.live(name)

    # ── старт и такт ─────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт службы хоста — та же сверка, что у такта: таблицы в ядре нет (юнит поставки не
        загрузил файл при старте системы), файл не тот — принятая ставится сейчас, до первой
        команды, а не через период такта."""
        with self._lock:
            held = self._desired.get(RESOURCE)
            if held is None:
                return
            if self._drifted(held.body):
                log.warning("файервол хоста при старте разошёлся с принятым — возвращаю")
                self._k.accept(_text(held.body))
            self._fwd.ensure(_nets(held.body))

    def check(self) -> None:
        """Такт: расхождение ядра или файла с принятой таблицей. Замок занят командой — такт
        пропускает круг."""
        with self._lock.idle() as free:
            if not free:
                return
            held = self._desired.get(RESOURCE)
            if held is None:
                return
            if not self._stands(held.body) and self._drifted(held.body):
                log.warning("файервол хоста разошёлся с принятым — возвращаю")
                self._k.accept(_text(held.body))
            self._fwd.ensure(_nets(held.body))

    # ── принятая ─────────────────────────────────────────────────────────────
    def _again(self, text: str, body: object) -> HostPut:
        """Команда с той же таблицей, что принята, — сверка такта: в ядре или в файле не то —
        принятая ставится заново, и ответ говорит «поставлена»: «применена» при пустом ядре была
        бы неправдой до следующего такта."""
        if self._drifted(body):
            log.warning("файервол хоста разошёлся с принятым — возвращаю")
            self._k.accept(text)
            return HostPut(True)
        return HostPut(False)

    def _stands(self, body: object) -> bool:
        """Такт: принятая стоит — то же, что смотрит `_drifted`, но одной программой: оба набора — из одного чтения
        таблицы. Ответ только подтверждает: отказ чтения, набор, не названный в ответе, иной состав — `False`, и судит
        `_drifted` своими чтениями прямо перед постановкой. Команде и старту этот ход не нужен: лишнее чтение не
        помещается в класс времени команды (`LOCK_S`), а штатно они ставят, а не подтверждают."""
        if self._k.file_text() != _text(body):
            return False
        try:
            nets, admin = self._k.seen(table.SET_TUNNEL_NETS, table.SET_TUNNEL_ADMIN)
        except ApiError:
            return False
        return nets.present and admin.present and set(admin.elems) == set(_admin(body))

    def _drifted(self, body: object) -> bool:
        """Ядро или файл загрузки разошлись с принятой: файл не тот, таблицы или
        набора подсетей туннеля в ядре нет, набор устройств администратора не тот
        (он стоит в обеих формах таблицы: на нём держится вход по SSH из туннеля)."""
        if self._k.file_text() != _text(body):
            return True
        seen = self._k.live(table.SET_TUNNEL_NETS)
        admin = self._k.live(table.SET_TUNNEL_ADMIN)
        return not seen.present or set(admin.elems) != set(_admin(body))


def _text(body: object) -> str:
    return str(body.get("text", "")) if isinstance(body, dict) else ""


def _nets(body: object) -> list[str]:
    """Подсети туннеля принятой спецификации; образ не той формы — пусто (разрешений не ставить)."""
    spec = body.get("spec") if isinstance(body, dict) else None
    got = spec.get("tunnel_nets4") if isinstance(spec, dict) else None
    return [str(n) for n in got] if isinstance(got, list) else []


def _admin(body: object) -> list[str]:
    got = body.get("tunnel_admin4") if isinstance(body, dict) else None
    return [str(a) for a in got] if isinstance(got, list) else []
