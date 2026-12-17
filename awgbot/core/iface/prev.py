"""prev.py — принятый в модель конфиг интерфейса сервера и запись приёма: что модель из него не взяла.

Приём модели из файла (`access.Confs.model`) кладёт принятый файл байт в байт рядом с моделями — в каталог
состояния службы хоста (`<state>/iface-prev/<имя>.conf`, 0600 в 0700: в нём закрытый ключ), а не в каталог
конфигов AWG: тот — набор конфигов туннелей. Рядом — запись приёма (`<имя>.json`): отметка, своя у каждого
приёма, имена ключей `[Interface]` и `[Peer]` вне модели, число строк-комментариев и пиров не по правилу — без
значений (`left.left_of`). Один раз на приём: чтения модели после приёма файлов не трогают; повторный приём (модель
сняли снова) перезаписывает оба, если ему есть что выбросить. Приём, которому выбрасывать нечего (принят собранный
файл — после возврата по снимку, восстановления копии), их не трогает: иначе собранный файл затёр бы прежний, ради
которого они и лежат. До записи модели оба файла ложатся рядом под временными именами (`<имя>.conf.next`,
`<имя>.json.next`) и встают на свои только после неё: модель не записалась — на своих именах остаётся прежний приём
(агент о нём уже слышал), приём повторится с новой отметкой, и агент не услышит о нём дважды — ни в этом процессе,
ни после перезапуска службы хоста. Модель записалась, а перенос не дошёл (служба хоста оборвана между ними) —
временные встают на свои имена первым чтением записи в новом процессе (`settle`), при модели по форме: агент
услышит о приёме один раз. Приём, которому выбрасывать нечего, временные прежнего неудавшегося приёма убирает
(`unstage`): иначе после записи его модели они встали бы на свои имена чужим приёмом. Запись читает `conf_wait` (поле `left`): по отметке агент
говорит о приёме один раз. Запись не прочитать или она не по форме — «выброшенного нет» (о приёме сказал журнал
службы хоста), строкой журнала раз на интерфейс. Снятый интерфейс (`life.Life.retire`) уносит оба файла и их
временные имена: в прежнем — закрытый ключ интерфейса, которого больше нет.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
from dataclasses import dataclass
from typing import Any, Final

from awgbot.core.iface._res import PREV
from awgbot.core.iface.model import KEY_NAME, LEFT_KEYS, PATH, Left
from awgbot.core.os.host import Host, write_failed

log = logging.getLogger("awgbot.core")

FORMAT: Final = 1                        # форма записи приёма
NEXT: Final = ".next"                    # временное имя файлов приёма до записи модели


@dataclass(frozen=True)
class Lost:
    """Что приём модели из файла не взял (`left.left_of` и счёт пиров `store.of_text`): имена и числа, без значений."""
    keys: tuple[str, ...] = ()                     # ключи `[Interface]` вне модели
    comments: int = 0                              # строк-комментариев, которых модель не держит
    peer_keys: tuple[str, ...] = ()                # ключи `[Peer]` вне модели
    peers: int = 0                                 # пиров не по правилу `peer_put`

    def __bool__(self) -> bool:
        return bool(self.keys or self.comments or self.peer_keys or self.peers)


class Prev:
    """Принятые конфиги интерфейсов сервера и записи приёма (путь хоста)."""

    def __init__(self, host: Host, state: str) -> None:
        self._host: Final = host
        self._dir: Final = f"{state.rstrip('/')}/{PREV}"
        self._held: dict[str, Left | None] = {}   # запись приёма по интерфейсу: с диска — раз за жизнь процесса
        self._lock: Final = threading.Lock()

    def path(self, iface: str) -> str:
        return f"{self._dir}/{iface}.conf"

    def _record(self, iface: str) -> str:
        return f"{self._dir}/{iface}.json"

    def keep(self, iface: str, raw: bytes, lost: Lost) -> Left:
        """Принятый файл и запись приёма — на диск под временными именами; ответ — что не взято. Зовётся, только
        когда взято не всё. Не записаны — `failed{why: write, path}`: модель тогда не принимается, приём повторит
        следующая операция. На свои имена и в память процесса их ставит `hold` — после записи модели."""
        stamp = secrets.token_hex(8)
        path = self.path(iface) + NEXT
        try:
            self._host.mkdir(self._dir.rsplit("/", 1)[0], mode=0o700)
            self._host.mkdir(self._dir, mode=0o700)
            self._host.write(path, raw, mode=0o600)
            path = self._record(iface) + NEXT
            self._host.write(path, json.dumps(_encode(stamp, lost), separators=(",", ":")).encode("utf-8"),
                             mode=0o600)
        except OSError as e:
            raise write_failed(path, e) from None
        return Left(stamp=stamp, keys=lost.keys, comments=lost.comments, path=self.path(iface)[:PATH],
                    peer_keys=lost.peer_keys, peers=lost.peers)

    def hold(self, iface: str, left: Left) -> None:
        """Модель записана, приём состоялся: файлы приёма (`keep`) — с временных имён на свои (принятый файл, затем
        запись), запись — ответом `left`. Не встали — строка журнала, и запись в памяти остаётся прежней: на своём
        имени лежит прежний приём, о котором агент уже слышал; после перезапуска временные встанут на свои имена
        первым чтением записи (`settle`) — агент услышит об этом приёме один раз."""
        try:
            for name in (self.path(iface), self._record(iface)):
                name = name.rsplit("/", 1)[1]
                if not self._host.rename(self._dir, name + NEXT, name):
                    raise FileNotFoundError(2, "No such file or directory")
        except OSError as e:
            log.warning("интерфейс %s: файлы приёма модели из файла не встали на свои имена (%s) — о выброшенных "
                        "строках агенту не сказать; принятый файл — в %s", iface, e.strerror or e, self._dir)
            return
        with self._lock:
            self._held[iface] = left

    def settle(self, iface: str) -> None:
        """Модель интерфейса записана, а файлы приёма — ещё под временными именами (обрыв между записью модели и
        `hold`): встают на свои, как в `hold`, — принятый файл, затем запись; запись в память — первым чтением
        `left`. Временных нет — ничего. Зовёт `access.Confs.left` до первого чтения записи в процессе и только при
        модели по форме: без неё временные — от приёма, модель которого не записалась."""
        moved = False
        try:
            for name in (self.path(iface), self._record(iface)):
                name = name.rsplit("/", 1)[1]
                moved = self._host.rename(self._dir, name + NEXT, name) or moved
        except FileNotFoundError:
            return                                       # каталога приёма нет — и временных нет
        except OSError as e:
            log.warning("интерфейс %s: файлы приёма модели из файла не встали на свои имена (%s) — о выброшенных "
                        "строках агенту не сказать; принятый файл — в %s", iface, e.strerror or e, self._dir)
            return
        if moved:
            log.info("интерфейс %s: файлы приёма модели из файла встали на свои имена после перезапуска", iface)

    def unstage(self, iface: str) -> None:
        """Приём, которому выбрасывать нечего: временные файлы прежнего неудавшегося приёма — прочь. Не убраны —
        строка журнала: перенос `settle` после записи модели поставил бы их на свои имена."""
        try:
            for path in (self.path(iface), self._record(iface)):
                self._host.remove(path + NEXT)
        except OSError as e:
            log.warning("интерфейс %s: временные файлы прежнего приёма модели из файла не убраны (%s) — в %s",
                        iface, e.strerror or e, self._dir)

    def loaded(self, iface: str) -> bool:
        """Запись приёма интерфейса уже в памяти процесса (прочитана с диска или поставлена `hold`)."""
        with self._lock:
            return iface in self._held

    def drop(self, iface: str) -> None:
        """Интерфейс снят: прежний файл и запись приёма прочь, и под временными именами (их нет — не отказ). Не
        убраны — `OSError`."""
        with self._lock:
            self._held.pop(iface, None)
        for path in (self.path(iface), self._record(iface)):
            self._host.remove(path)
            self._host.remove(path + NEXT)

    def left(self, iface: str) -> Left | None:
        """Что не взял последний приём модели интерфейса из файла; приёма не было или не взято ничего — `None`."""
        with self._lock:
            if iface in self._held:
                return self._held[iface]
        got = self._load(iface)
        with self._lock:
            return self._held.setdefault(iface, got)   # приём посреди чтения с диска — его запись свежее

    def _load(self, iface: str) -> Left | None:
        path = self._record(iface)
        try:
            raw = self._host.read(path)
        except FileNotFoundError:
            return None
        except OSError as e:
            log.warning("интерфейс %s: запись приёма модели из файла не прочитана (%s) — о выброшенных строках "
                        "агенту не сказать", iface, e.strerror)
            return None
        try:
            return _decode(json.loads(raw.decode("utf-8")), self.path(iface))
        except (ValueError, KeyError, TypeError, AttributeError):
            log.warning("интерфейс %s: запись приёма модели из файла не по форме — о выброшенных строках агенту "
                        "не сказать", iface)
            return None


def _encode(stamp: str, lost: Lost) -> dict[str, Any]:
    return {"format": FORMAT, "stamp": stamp, "keys": list(lost.keys), "comments": lost.comments,
            "peer_keys": list(lost.peer_keys), "peers": lost.peers}


def _count(v: object, what: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise ValueError(what)
    return v


def _names(v: object, what: str) -> tuple[str, ...]:
    if not isinstance(v, list) or len(v) > LEFT_KEYS or not all(isinstance(k, str) and 0 < len(k) <= KEY_NAME
                                                                for k in v):
        raise ValueError(what)
    return tuple(v)


def _decode(d: dict[str, Any], path: str) -> Left | None:
    stamp = d["stamp"]
    if d["format"] != FORMAT or not isinstance(stamp, str) or not 0 < len(stamp) <= 64:
        raise ValueError("stamp")
    lost = Lost(keys=_names(d["keys"], "keys"), comments=_count(d["comments"], "comments"),
                peer_keys=_names(d["peer_keys"], "peer_keys"), peers=_count(d["peers"], "peers"))
    if not lost:
        return None
    return Left(stamp=stamp, keys=lost.keys, comments=lost.comments, path=path[:PATH], peer_keys=lost.peer_keys,
                peers=lost.peers)


__all__ = ["FORMAT", "NEXT", "Lost", "Prev"]
