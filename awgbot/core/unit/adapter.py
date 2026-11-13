"""adapter.py — файл и юнит адаптера части бота (сегодня один — Telegram) по слову агента.

Токен — настройка адаптера, а не данные агента: агент отдаёт его дескриптором и у
себя не держит, core сверяет форму, кладёт файл окружения юнита части бота и
включает или выключает юнит. Сам core токена тоже не хранит: ни в принятом
состоянии, ни в журнале, ни в данных отказа — значение не по форме называется
словом, без самого значения.

Каталог части бота — её пользователя: root пишет туда только закладкой
(`Host.place`), а прежний файл до итога откладывает рядом переименованием
(`Host.rename`). Содержимое прежнего файла core не читает вовсе: ссылка,
подложенная на его месте, переезжает ссылкой, и её цель root не открывает; вернуть
на место отложенное можно только обычным файлом.

Итог ждёт агент: юнит части бота перезапускается тем же правилом, что
`unit.restart` (пока в этом юните живёт и сам агент — без ожидания), а живость
токена бот проверяет на старте и называет агенту. Пока итога нет, ожидание видно
по файлам рядом: `bot.env.prev` — прежний файл, `bot.env.none` — прежнего не было
(отказ выключит адаптер). Второе включение до итога прежним считает тот же
отложенный файл — последний принятый, а не ещё не проверенный.
"""
from __future__ import annotations

import logging
import pwd
import re
import threading
from typing import Callable, Collection, Final, TypeVar

from awgbot.core.os.host import Host, copy_fd, errno_word, regular_size, tail
from awgbot.core.unit.model import SECRET_MAX, Adapter, AdapterPut, Settle
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all

log = logging.getLogger("awgbot.core")
T = TypeVar("T")

BOT_DIR: Final = "/etc/awg-bot/bot"      # каталог части бота (`bot/` рядом с прежним `conf/`)
ENV_NAME: Final = "bot.env"               # файл окружения юнита части бота
ENV_KEY: Final = "BOT_TOKEN"
PREV: Final = ENV_NAME + ".prev"          # прежний файл до итога
NONE: Final = ENV_NAME + ".none"          # отметка «прежнего не было» до итога
BOT_USER: Final = "awg-bot"               # пользователь части бота: заведён — файл его, нет — root
ADAPTER_UNITS: Final[dict[str, str]] = {"telegram": "awg-bot.service"}   # адаптер → юнит части бота
# та же форма, что у токена на сервере (номер бота, двоеточие, тело), но цифры — только ASCII:
# в строку файла окружения не попадёт ни перевод строки, ни кавычка, ни пробел
TOKEN: Final = re.compile(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}")
SYSTEMCTL_S: Final = 20.0                 # включить или выключить юнит: только ссылки юнита, работы службы не ждёт


def bot_ids() -> tuple[int, int] | None:
    """uid и gid пользователя части бота; не заведён — `None` (файл остаётся за root)."""
    try:
        got = pwd.getpwnam(BOT_USER)
    except KeyError:
        return None
    return got.pw_uid, got.pw_gid


def read_token(fd: int) -> str:
    """Токен из дескриптора соседа: обычный файл не длиннее `SECRET_MAX`, ASCII, без
    пробельных по краям — по форме `TOKEN`; иное — `invalid{path: secret, why: shape}`."""
    regular_size(fd, SECRET_MAX)
    buf = bytearray()
    copy_fd(fd, buf.extend, SECRET_MAX)
    try:
        text = bytes(buf).decode("ascii").strip()
    except UnicodeDecodeError:
        raise invalid("secret", "shape") from None
    if TOKEN.fullmatch(text) is None:
        raise invalid("secret", "shape")
    return text


class Adapters:
    def __init__(self, host: Host, *, restart: Callable[[str], None], no_wait: Collection[str],
                 queue_s: float, wait_s: float, folder: str = BOT_DIR,
                 ids: Callable[[], tuple[int, int] | None] | None = None) -> None:
        """`restart` — перезапуск юнита по правилу `unit.restart`; `no_wait` — юниты, которые
        останавливаются без ожидания итога (тот же перечень, что у перезапуска), `queue_s` —
        срок постановки приказа в очередь, `wait_s` — срок остановки с ожиданием; `folder` —
        каталог части бота; `ids` — владелец файла (по умолчанию — пользователь части бота)."""
        self._host: Final = host
        self._restart: Final = restart
        self._no_wait: Final = frozenset(no_wait)
        self._queue_s: Final = queue_s
        self._wait_s: Final = wait_s
        self._dir: Final = folder.rstrip("/")
        self._ids: Final = ids if ids is not None else (lambda: bot_ids())   # имя модуля — в момент вызова
        self._lock: Final = threading.Lock()

    def put(self, adapter: Adapter, secret: int) -> AdapterPut:
        try:                                             # дескриптор — свой экземпляр: закрыть при любом исходе
            unit = _unit(adapter)
            body = f"{ENV_KEY}={read_token(secret)}\n".encode("ascii")
        finally:
            close_all((secret,))
        with self._lock:
            _fs(lambda: self._host.mkdir(self._dir, mode=0o700))
            waiting, prev = self._waiting()
            if not waiting:
                prev = _fs(self._aside)
            try:
                _fs(lambda: self._host.place(self._dir, ENV_NAME, body, mode=0o600, owner=self._ids(),
                                             limit=len(body)))
                self._systemctl("enable", unit)
                self._restart(unit)
            except ApiError as e:
                # перезапуск не уложился в срок — юнит ещё работает: файлы как есть, итог — за агентом;
                # иной отказ — включение не состоялось, отложенное возвращается на место
                if e.name != "timeout" and not waiting:
                    try:
                        _fs(lambda: self._back(prev))
                    except ApiError as undo:
                        log.error("адаптер %s: отложенный файл не вернулся на место (%s)", adapter,
                                  undo.data.get("os"))
                raise
        log.info("адаптер %s: файл записан, юнит перезапускается (прежний %s до итога)", adapter,
                 "отложен" if prev else "не было")
        return AdapterPut(prev)

    def settle(self, adapter: Adapter, accepted: bool) -> Settle:
        unit = _unit(adapter)
        with self._lock:
            waiting, prev = self._waiting()
            if not waiting:
                return "idle"
            if accepted:
                _fs(self._drop_marks)
                log.info("адаптер %s: новый файл принят", adapter)
                return "kept"
            if not prev:
                self._stop(unit)
                _fs(self._drop_all)
                log.info("адаптер %s: новый файл не принят, прежнего не было — адаптер выключен", adapter)
                return "off"
            # отложенное ставится на место юнита только обычным файлом (ссылку подложить мог
            # пользователь части бота: её цель systemd прочёл бы от root)
            if not self._host.regular(self._path(PREV)):
                raise ApiError("failed", {"why": "prev"})
            _fs(lambda: self._back(True))
            log.info("адаптер %s: новый файл не принят — прежний вернулся, юнит перезапускается", adapter)
            self._restart(unit)
        return "restored"

    def off(self, adapter: Adapter) -> bool:
        unit = _unit(adapter)
        with self._lock:
            self._stop(unit)
            had = _fs(self._drop_all)
        log.info("адаптер %s: выключен%s", adapter, "" if had else " (файла не было)")
        return had

    # ── файлы ────────────────────────────────────────────────────────────────
    def _path(self, name: str) -> str:
        return f"{self._dir}/{name}"

    def _waiting(self) -> tuple[bool, bool]:
        """Ждёт ли включение итога и есть ли у него прежний файл."""
        if self._host.exists(self._path(PREV)):
            return True, True
        return self._host.exists(self._path(NONE)), False

    def _aside(self) -> bool:
        """Прежний файл — в сторону до итога; не было — отметка об этом. Ответ — был ли прежний."""
        if self._host.rename(self._dir, ENV_NAME, PREV):
            return True
        self._host.place(self._dir, NONE, b"", mode=0o600, owner=self._ids(), limit=0)
        return False

    def _back(self, prev: bool) -> None:
        """Отложенное — на место: прежний файл вместо нового или нового прочь, если прежнего не было."""
        if prev:
            self._host.rename(self._dir, PREV, ENV_NAME)
            self._host.remove(self._path(NONE))
        else:
            self._drop_all()

    def _drop_marks(self) -> None:
        self._host.remove(self._path(PREV))
        self._host.remove(self._path(NONE))

    def _drop_all(self) -> bool:
        """Файл адаптера и отметки ожидания — прочь; ответ — был ли файл."""
        had = self._host.remove(self._path(ENV_NAME))
        self._drop_marks()
        return had

    # ── юнит ─────────────────────────────────────────────────────────────────
    def _systemctl(self, verb: str, unit: str) -> None:
        done = self._host.run(["systemctl", verb, unit], timeout=SYSTEMCTL_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"cmd": "systemctl", "why": verb, "code": done.code,
                                      "tail": tail(done.err or done.out)})

    def _stop(self, unit: str) -> None:
        """Остановить и выключить юнит. Юнит из `no_wait` — приказом в очередь: в нём может
        жить сам вызывающий, и ответ должен уйти раньше, чем его остановят."""
        argv, limit = ((["systemctl", "--no-block", "stop", unit], self._queue_s) if unit in self._no_wait
                       else (["systemctl", "stop", unit], self._wait_s))
        try:
            done = self._host.run(argv, timeout=limit, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                raise ApiError("timeout", {"cmd": "systemctl", "seconds": int(limit)}) from None
            raise
        if done.code != 0:
            raise ApiError("failed", {"cmd": "systemctl", "why": "stop", "code": done.code,
                                      "tail": tail(done.err or done.out)})
        self._systemctl("disable", unit)


def _unit(adapter: str) -> str:
    unit = ADAPTER_UNITS.get(adapter)
    if unit is None:
        raise invalid("adapter", "unknown")
    return unit


def _fs(step: Callable[[], T]) -> T:
    """Шаг с файлами каталога части бота: отказ ОС — `failed{why: write, os}` словом errno
    (путь в отказ не идёт: каталог — константа core)."""
    try:
        return step()
    except OSError as e:
        raise ApiError("failed", {"why": "write", "os": errno_word(e)}) from None
