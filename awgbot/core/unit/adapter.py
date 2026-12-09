"""adapter.py — файл и юнит адаптера части бота (сегодня один — Telegram) по слову агента.

Токен — настройка адаптера, а не данные агента: агент отдаёт его дескриптором и у
себя не держит, служба хоста сверяет форму, кладёт файл окружения юнита части бота и
включает или выключает юнит. Сама служба хоста токена тоже не хранит: ни в принятом
состоянии, ни в журнале, ни в данных отказа — значение не по форме называется
словом, без самого значения.

Файл окружения юнита части бота читает systemd от root при каждом старте юнита — со
следованием ссылкам. Поэтому он лежит не в каталоге части бота (там пользователь бота
поставил бы на его место ссылку на секреты агента и перезапустил бы юнит падением), а в
каталоге настроек службы хоста (`Paths.core_conf`, root, 0700); владелец файла — root.
Пишется он и там закладкой (`Host.place`), а прежний файл до итога откладывается рядом
переименованием (`Host.rename`). Содержимое прежнего файла служба хоста не читает вовсе;
вернуть на место отложенное можно только обычным файлом. Нынешний файл она читает только перед
включением без смены токена (`on`) — без следования ссылке и только обычный, чтобы сверить форму;
прочитанное никуда не уходит.

Правка файла и юнита идёт под замком со сроком ожидания (`Gate`): команда, не дождавшаяся
замка в своём сроке, отвечает `busy{why: lock}`, а не исполняется после того, как клиент
уже получил отказ срока.

Итог ждёт агент: юнит части бота перезапускается тем же правилом, что
`unit.restart`, а живость токена бот проверяет на старте и называет агенту. Пока итога нет, ожидание видно
по файлам рядом: `bot.env.prev` — прежний файл, `bot.env.none` — прежнего не было
(отказ выключит адаптер). Второе включение до итога прежним считает тот же
отложенный файл — последний принятый, а не ещё не проверенный.

Юнит, выключенный до включения (`put` или `on`), служба хоста помнит до итога отметкой `bot.env.off` рядом
(свежий `is-enabled` на каждой новой команде; её перезапуск до итога отметку не теряет): отказ итога
останавливает и выключает юнит снова — иначе непринятый бот крутился бы на автозагрузке; у смены токена
прежний файл при этом на месте, у включения без смены (`on`, файлов не трогает) файл остаётся. Был включён —
итог юнит не трогает.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Collection, Final, TypeVar

from awgbot.core.os import gate
from awgbot.core.os.fileops import copy_fd, regular_size
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, tail, write_failed
from awgbot.core.unit._res import BOT_UNIT, ENV_NAME
from awgbot.core.unit.model import SECRET_MAX, Adapter, AdapterPut, Settle
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all

log = logging.getLogger("awgbot.core")
T = TypeVar("T")

ENV_KEY: Final = "BOT_TOKEN"
PREV: Final = ENV_NAME + ".prev"          # прежний файл до итога
NONE: Final = ENV_NAME + ".none"          # отметка «прежнего не было» до итога
OFF: Final = ENV_NAME + ".off"            # отметка «юнит был выключен до включения» до итога
ADAPTER_UNITS: Final[dict[str, str]] = {"telegram": BOT_UNIT}   # адаптер → юнит части бота
# та же форма, что у токена на сервере (номер бота, двоеточие, тело), но цифры — только ASCII:
# в строку файла окружения не попадёт ни перевод строки, ни кавычка, ни пробел
TOKEN: Final = re.compile(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}")
SYSTEMCTL_S: Final = 20.0                 # включить или выключить юнит: только ссылки юнита, работы службы не ждёт


def read_token(fd: int) -> str:
    """Токен из дескриптора соседа: обычный файл не длиннее `SECRET_MAX`, ASCII, без
    пробельных по краям — по форме `TOKEN`; иное — `invalid{path: secret, why: shape}`:
    у токена один отказ формы, будь то вид дескриптора, длина или знаки."""
    buf = bytearray()
    try:
        regular_size(fd, SECRET_MAX)
        copy_fd(fd, buf.extend, SECRET_MAX)
    except ApiError:
        raise invalid("secret", "shape") from None
    try:
        text = bytes(buf).decode("ascii").strip()
    except UnicodeDecodeError:
        raise invalid("secret", "shape") from None
    if TOKEN.fullmatch(text) is None:
        raise invalid("secret", "shape")
    return text


class Adapters:
    def __init__(self, host: Host, *, restart: Callable[[str], None], no_wait: Collection[str],
                 queue_s: float, wait_s: float, folder: str, scale: float = 1.0) -> None:
        """`restart` — перезапуск юнита по правилу `unit.restart`; `no_wait` — юниты, которые
        останавливаются без ожидания итога (тот же перечень, что у перезапуска), `queue_s` —
        срок постановки приказа в очередь, `wait_s` — срок остановки с ожиданием; `folder` —
        каталог настроек службы хоста, где лежит файл адаптера; `scale` — множитель сроков
        процесса (ожидание замка — в нём)."""
        self._host: Final = host
        self._restart: Final = restart
        self._no_wait: Final = frozenset(no_wait)
        self._queue_s: Final = queue_s
        self._wait_s: Final = wait_s
        self._dir: Final = folder.rstrip("/")
        # операции адаптера — класса «скрипт»: ожидание замка — треть класса, как у остальных модулей
        self._lock: Final = Gate("unit.adapter", gate.SCRIPT * scale)

    def put(self, adapter: Adapter, secret: int) -> AdapterPut:
        try:                                             # дескриптор — свой экземпляр: закрыть при любом исходе
            unit = _unit(adapter)
            body = f"{ENV_KEY}={read_token(secret)}\n".encode("ascii")
        finally:
            close_all((secret,))
        with self._lock:
            self._fs(lambda: self._host.mkdir(self._dir, mode=0o700))
            waiting, prev = self._waiting()
            if not waiting:
                prev = self._fs(self._aside)
            try:
                self._fs(lambda: self._host.place(self._dir, ENV_NAME, body, mode=0o600, owner=None,
                                                  limit=len(body)))
                # смена поверх ждущей итога — та же череда: юнит, выключенный до первой, помнится её отметкой
                off = (waiting and self._off()) or self._note_off(unit)
                self._enable(adapter, unit, off)
            except ApiError as e:
                # перезапуск не уложился в срок — юнит ещё работает: файлы как есть, итог — за агентом;
                # иной отказ — включение не состоялось, отложенное возвращается на место
                if e.name != "timeout" and not waiting:
                    try:
                        self._fs(lambda: self._back(prev))
                    except ApiError as undo:
                        log.error("адаптер %s: отложенный файл не вернулся на место (%s)", adapter,
                                  undo.data.get("detail"))
                raise
        log.info("адаптер %s: файл записан, юнит перезапускается (%s)", adapter,
                 "прежний отложен" if prev else "прежнего не было")
        return AdapterPut(prev)

    def on(self, adapter: Adapter) -> None:
        unit = _unit(adapter)
        with self._lock:
            # пока ждёт итога смена токена, нынешний файл — ещё не принятый: включать его как прежний нельзя
            if self._waiting()[0] or not self._usable():
                raise ApiError("failed", {"why": "absent"})
            self._enable(adapter, unit, self._note_off(unit))
        log.info("адаптер %s: включён по лежащему файлу, юнит перезапускается", adapter)

    def _enable(self, adapter: Adapter, unit: str, off: bool) -> None:
        """Включить и перезапустить юнит. Отказ, а не срок, — итога не будет: юнит, выключенный до шага, снова
        выключается (`enable` мог пройти, а `restart` отказать — юнит остался бы на автозагрузке), отметка
        прочь. Не уложился в срок — юнит ещё поднимается: итог за агентом, отметка остаётся."""
        try:
            self._systemctl("enable", unit)
            self._restart(unit)
        except ApiError as e:
            if e.name != "timeout":
                if off:
                    try:
                        self._stop(unit)
                    except ApiError as undo:
                        log.warning("адаптер %s: после отказа включения юнит не выключен снова (%s)", adapter,
                                    undo.name)
                try:                                     # уборка отметки не подменяет отказ самого шага
                    self._fs(lambda: self._host.remove(self._path(OFF)))
                except ApiError as undo:
                    log.warning("адаптер %s: после отказа включения отметка выключенного юнита не снята (%s)",
                                adapter, undo.data.get("detail"))
            raise

    def settle(self, adapter: Adapter, accepted: bool) -> Settle:
        unit = _unit(adapter)
        with self._lock:
            waiting, prev = self._waiting()
            off = self._off()
            if not waiting:
                return self._settle_on(adapter, unit, accepted, off)
            if accepted:
                self._fs(self._drop_marks)
                log.info("адаптер %s: новый файл принят", adapter)
                return "kept"
            if not prev:
                self._stop(unit)
                self._fs(self._drop_all)
                log.info("адаптер %s: новый файл не принят, прежнего не было — адаптер выключен", adapter)
                return "off"
            # отложенное ставится на место юнита только обычным файлом: цель ссылки на его месте
            # (отложенное прежних установок, правка руками) systemd прочёл бы от root
            if not self._host.regular(self._path(PREV)):
                raise ApiError("failed", {"why": "prev"})
            self._fs(lambda: self._back(True))
            if off:
                self._stop(unit)
                self._fs(lambda: self._host.remove(self._path(OFF)))
                log.info("адаптер %s: новый файл не принят — прежний вернулся, юнит снова выключен", adapter)
                return "off"
            log.info("адаптер %s: новый файл не принят — прежний вернулся, юнит перезапускается", adapter)
            self._restart(unit)
        return "restored"

    def _settle_on(self, adapter: Adapter, unit: str, accepted: bool, off: bool) -> Settle:
        """Итог включения без смены: юнит был выключен — отказ выключает его снова, файл остаётся."""
        if not off:
            return "idle"
        if accepted:
            self._fs(lambda: self._host.remove(self._path(OFF)))
            log.info("адаптер %s: включение по лежащему файлу принято", adapter)
            return "kept"
        self._stop(unit)
        self._fs(lambda: self._host.remove(self._path(OFF)))
        log.info("адаптер %s: включение по лежащему файлу не принято — юнит снова выключен, файл на месте",
                 adapter)
        return "off"

    def off(self, adapter: Adapter) -> bool:
        unit = _unit(adapter)
        with self._lock:
            self._stop(unit)
            had = self._fs(self._drop_all)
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

    def _usable(self) -> bool:
        """Файл адаптера на месте и годен: обычный файл (ссылке не следуем), одна строка токена по форме."""
        try:
            raw = self._host.read_in(self._dir, ENV_NAME, limit=len(ENV_KEY) + SECRET_MAX + 2)
            text = raw.decode("ascii")
        except (OSError, ApiError, UnicodeDecodeError):
            return False
        key, sep, token = text.removesuffix("\n").partition("=")
        return key == ENV_KEY and bool(sep) and TOKEN.fullmatch(token) is not None

    def _aside(self) -> bool:
        """Прежний файл — в сторону до итога; не было — отметка об этом. Ответ — был ли прежний."""
        if self._host.rename(self._dir, ENV_NAME, PREV):
            return True
        self._host.place(self._dir, NONE, b"", mode=0o600, owner=None, limit=0)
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
        self._host.remove(self._path(OFF))

    def _off(self) -> bool:
        return self._host.exists(self._path(OFF))

    def _note_off(self, unit: str) -> bool:
        """Отметка «юнит выключен до включения» по свежему `is-enabled`; ответ — выключен ли."""
        off = not self._enabled(unit)

        def note() -> None:
            if off:
                self._host.place(self._dir, OFF, b"", mode=0o600, owner=None, limit=0)
            else:
                self._host.remove(self._path(OFF))
        self._fs(note)
        return off

    def _drop_all(self) -> bool:
        """Файл адаптера и отметки ожидания — прочь; ответ — был ли файл."""
        had = self._host.remove(self._path(ENV_NAME))
        self._drop_marks()
        return had

    # ── юнит ─────────────────────────────────────────────────────────────────
    def _enabled(self, unit: str) -> bool:
        return self._host.run(["systemctl", "is-enabled", "--quiet", unit], timeout=SYSTEMCTL_S,
                              ok=range(256)).code == 0

    def _systemctl(self, verb: str, unit: str) -> None:
        done = self._host.run(["systemctl", verb, unit], timeout=SYSTEMCTL_S, ok=range(256))
        if done.code != 0:
            raise _verb_failed(verb, done)

    def _stop(self, unit: str) -> None:
        """Остановить и выключить юнит. Юнит из `no_wait` — приказом в очередь: в нём может
        жить сам вызывающий, и ответ должен уйти раньше, чем его остановят."""
        argv, limit = ((["systemctl", "--no-block", "stop", unit], self._queue_s) if unit in self._no_wait
                       else (["systemctl", "stop", unit], self._wait_s))
        try:
            done = self._host.run(argv, timeout=limit, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                # та же форма, что у перезапуска: юнит ещё останавливается, исход не узнан
                raise ApiError("timeout", {"why": "unit", "program": "systemctl", "seconds": int(limit)}) from None
            raise
        if done.code != 0:
            raise _verb_failed("stop", done)
        self._systemctl("disable", unit)

    def _fs(self, step: Callable[[], T]) -> T:
        """Шаг с файлами адаптера: отказ ОС — `failed{why: write, path, detail}` с
        путём файла адаптера и словом errno."""
        try:
            return step()
        except OSError as e:
            raise write_failed(self._path(ENV_NAME), e) from None


def _unit(adapter: str) -> str:
    unit = ADAPTER_UNITS.get(adapter)
    if unit is None:
        raise invalid("adapter", "unknown")
    return unit


def _verb_failed(verb: str, done: Done) -> ApiError:
    """`systemctl <verb>` ответил не нулём: `failed{why: <verb>}` с кодом и текстом системы."""
    return ApiError("failed", {"why": verb, "program": "systemctl", "code": done.code,
                               "detail": tail(done.err or done.out)})
