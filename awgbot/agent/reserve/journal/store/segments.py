"""segments.py — записи журнала на диске: сегменты событий и файлы пачек счётчиков одной линии (`api.Segments`).

Каталог (у второй стороны `reserve/jrn/`, у гостя — `jrn/` его каталога на диске) хранит только шифротекст под `K`
с открытыми заголовками (`records.py`): `ev-<эпоха>-<первый номер>.seg` — события подряд, новый сегмент на смене
эпохи и после `SEG_MAX` байт; `cnt-<сторона>.seg` — пачки счётчиков стороны. Дописка — с fsync файла (и каталога при
новом файле): подтверждение (`jack`) уходит только после него. Оборванная последняя запись (пропало питание посреди
записи) при чтении отбрасывается, при следующей дописке файл до неё обрезается; мусор посреди файла не трогается
(там могут быть подтверждённые записи) — дописка идёт в новый файл рядом (`ev-E-F.N.seg`).

Компактизация по снимку: события с номером не больше номера снимка и пачки, вошедшие в снимок, — прочь (сегмент
целиком или переписью остатка атомарной записью).

Правило чтения журнала гостя (`epoch_cut`): сегмент большей эпохи, начатый с номера n, отрезает записи меньших
эпох с номером n и дальше — эпоха, взятая с точки F (возврат права записи гостю: номера после F переходят новой
эпохе), отменяет прежний хвост после F, даже если его записи ещё лежат на диске. Где номера не переиспользуются,
сегмент большей эпохи начинается после последнего номера меньшей, и правило ничего не отрезает. Хранилище журнала
основы у второй стороны читается без правила.

Режим «чужой каталог» (`foreign`): журнал гостя открывает не сам гость, а процесс от root — перечень, чтение и
удаление относительно дескриптора каталога, без следования ссылкам (`_disk.py`); запись — отказ `OSError`.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
from typing import Callable, Final, Iterator, Mapping, Sequence

from awgbot.agent.reserve.journal.store import _disk
from awgbot.agent.reserve.journal.store.model import SEG_MAX, EpochMark, RecordBroken
from awgbot.agent.reserve.journal.store.records import HEAD, head_at

Seg = tuple[int, int, Path]                              # эпоха, первый номер, путь

# Отметка эпохи линии, известной стороне: `{"line": …, "e": …}`. Не запись журнала — `wipe` её не снимает: эпоха
# линии только растёт, и гость не должен открыться эпохой ниже уже виденной.
MARK: Final = "meta.json"
_MARK_MAX: Final = 4096


def _scan(data: bytes) -> tuple[list[bytes], int, bool]:
    """(целые записи, длина целой части, хвост оборван): оборванный хвост — заголовок цел, а файл короче заявленной
    длины (пропало питание посреди дописки); мусор посреди файла — тоже конец чтения, но не «оборван»: его не
    обрезают."""
    out: list[bytes] = []
    p = 0
    while p < len(data):
        try:
            h = head_at(data, p)
        except RecordBroken:
            return out, p, len(data) - p < HEAD.size
        if p + h.size > len(data):
            return out, p, True
        out.append(data[p:p + h.size])
        p += h.size
    return out, p, False


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


class SegDir:
    """Каталог записей журнала одной линии."""

    def __init__(self, path: str | Path, *, epoch_cut: bool = False, foreign: bool = False) -> None:
        self.path: Final = Path(path)
        self.epoch_cut: Final = epoch_cut
        self.foreign: Final = foreign

    # ── доступ к каталогу ────────────────────────────────────────────────────
    @contextlib.contextmanager
    def _dir(self) -> Iterator[int | None]:
        """Дескриптор каталога в режиме «чужой каталог»; нет его, ссылка, не каталог или не открылся — `None`."""
        try:
            fd = _disk.open_dir(self.path)
        except OSError:
            fd = None
        try:
            yield fd
        finally:
            if fd is not None:
                os.close(fd)

    def _names(self) -> list[str]:
        if not self.foreign:
            return os.listdir(self.path)
        with self._dir() as fd:
            return [] if fd is None else _disk.names(fd)

    def _load(self, path: Path) -> list[bytes]:
        """Целые записи файла каталога (оборванный хвост и мусор — не записи)."""
        if not self.foreign:
            try:
                data: bytes | None = path.read_bytes()
            except OSError:
                return []
        else:
            with self._dir() as fd:
                data = None if fd is None else _disk.read(fd, self.path, path.name)
        return _scan(data)[0] if data else []

    def _stat(self, path: Path) -> os.stat_result | None:
        if not self.foreign:
            try:
                return path.stat()
            except OSError:
                return None
        with self._dir() as fd:
            return None if fd is None else _disk.lstat(fd, path.name)

    def _writable(self) -> None:
        if self.foreign:
            raise _disk.refused(self.path)

    def _segments(self) -> list[Seg]:
        """[(эпоха, первый номер, путь)] по порядку номеров."""
        try:
            names = self._names()
        except OSError:
            return []
        out: list[Seg] = []
        for n in names:
            if not (n.startswith("ev-") and n.endswith(".seg")):
                continue
            try:
                e, first = n[3:-4].split("-")
                out.append((int(e), int(first.split(".")[0]), self.path / n))   # «.N» — файл рядом с испорченным
            except ValueError:
                continue
        return sorted(out, key=lambda x: (x[1], x[0]))

    def _cut(self, segs: list[Seg]) -> Callable[[int], float]:
        """Правило чтения: номер, с которого записи эпохи e не читаются (начало ближайшего сегмента большей эпохи);
        нет такого или хранилище без правила — без предела."""
        starts: dict[int, int] = {}
        for e, first, _path in segs if self.epoch_cut else ():
            starts[e] = min(starts.get(e, first), first)

        def cut(e: int) -> float:
            return min((first for e2, first in starts.items() if e2 > e), default=float("inf"))
        return cut

    def _append(self, path: Path, records: Sequence[bytes]) -> None:
        """Дописать в `path`: оборванный хвост — обрезать до него; мусор посреди файла — писать в новый файл рядом."""
        self._writable()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.exists():
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            _recs, good, torn = _scan(data)
            if good != len(data):
                if torn:
                    with open(path, "r+b") as f:
                        f.truncate(good)
                else:
                    path = path.with_name(f"{path.stem}.{len(data)}{path.suffix}")
        new = not path.exists()
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "ab") as f:
            f.write(b"".join(records))
            f.flush()
            os.fsync(f.fileno())
        if new:
            _disk.fsync_dir(self.path)

    # ── события ──────────────────────────────────────────────────────────────
    def append_events(self, records: Sequence[bytes]) -> None:
        """События подряд, номера по возрастанию (порядок проверяет вызывающий); одна эпоха на дописку."""
        if not records:
            return
        e = head_at(records[0]).e
        if any(head_at(r).e != e for r in records):
            raise RecordBroken("form")
        segs = self._segments()
        last = segs[-1] if segs else None
        if last is None or last[0] != e or last[2].stat().st_size >= SEG_MAX:
            path = self.path / f"ev-{e}-{head_at(records[0]).n}.seg"
        else:
            path = last[2]
        self._append(path, records)

    def events(self, after: int = 0, epoch: int | None = None) -> list[bytes]:
        """Записи событий с номером больше `after` — по порядку номеров, без повторов (повтор дописки после пропажи
        питания: первая запись номера остаётся); `epoch` — только этой эпохи."""
        seen: dict[int, bytes] = {}
        segs = self._segments()
        cut = self._cut(segs)
        for _e, _first, path in segs:
            for r in self._load(path):
                h = head_at(r)
                if (epoch is not None and h.e != epoch) or h.n >= cut(h.e):
                    continue
                if h.n > after and h.n not in seen:
                    seen[h.n] = r
        return [seen[n] for n in sorted(seen)]

    def epoch_starts(self) -> Mapping[int, int]:
        out: dict[int, int] = {}
        for e, first, _path in self._segments():
            out[e] = min(out.get(e, first), first)
        return out

    def last(self) -> tuple[int, int]:
        segs = self._segments()
        cut = self._cut(segs)
        for _e, _first, path in reversed(segs):
            heads = [h for h in map(head_at, self._load(path)) if h.n < cut(h.e)]
            if heads:
                return heads[-1].e, heads[-1].n
        return 0, 0

    def put_epoch(self, epoch: int, first: int, records: Sequence[bytes]) -> None:
        """События эпохи с номера `first` — новым сегментом одной атомарной записью; пусто — сегмент-метка без
        записей. По правилу чтения сегмент отрезает записи меньших эпох с номера `first`: до записи читается прежнее,
        после — только эта эпоха, без смеси. Сегмент с тем же началом заменяется."""
        if any(head_at(r).e != epoch for r in records):
            raise RecordBroken("form")
        if [head_at(r).n for r in records] != list(range(first, first + len(records))):
            raise RecordBroken("form")
        self._writable()
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        _disk.write_atomic(self.path / f"ev-{epoch}-{first}.seg", b"".join(records))

    def drop_events_upto(self, upto: int) -> int:
        """Снимок держит всё по номер `upto` — события до него прочь; число снятых. Отрезанное правилом чтения — тоже
        прочь: иначе, сними снимок сегмент большей эпохи целиком, отрезанные им записи снова стали бы читаться."""
        self._writable()
        dropped = 0
        segs = self._segments()
        cut = self._cut(segs)
        for _e, _first, path in segs:
            recs = self._load(path)
            keep = [r for r in recs if upto < head_at(r).n < cut(head_at(r).e)]
            dropped += len(recs) - len(keep)
            if not keep:
                _unlink(path)
            elif len(keep) != len(recs):
                newp = path.with_name(f"ev-{head_at(keep[0]).e}-{head_at(keep[0]).n}.seg")
                _disk.write_atomic(newp, b"".join(keep))
                if newp != path:
                    _unlink(path)
        _disk.fsync_dir(self.path)
        return dropped

    def drop_events_after(self, after: int, keep_epoch: int) -> int:
        """Записи с номером больше `after` чужих эпох (не `keep_epoch`) — прочь; число снятых. Номера после `after`
        переходят к эпохе `keep_epoch` (возврат права записи гостю), а чтение при повторе номера оставляет первую
        запись — без обрезки после перезагрузки открылась бы прежняя. Её собственные записи остаются."""
        self._writable()
        dropped = 0
        for e, _first, path in self._segments():
            if e == keep_epoch:
                continue
            recs = self._load(path)
            keep = [r for r in recs if head_at(r).n <= after or head_at(r).e == keep_epoch]
            if len(keep) == len(recs):
                continue
            dropped += len(recs) - len(keep)
            if keep:
                _disk.write_atomic(path, b"".join(keep))  # начало сегмента то же — имя то же
            else:
                _unlink(path)
        if dropped:
            _disk.fsync_dir(self.path)
        return dropped

    def events_size(self) -> int:
        size = 0
        for _e, _first, path in self._segments():
            st = self._stat(path)
            size += st.st_size if st is not None else 0
        return size

    def stamp(self) -> int:
        """Отпечаток состава каталога: имена и длины файлов записей; нет ни одного или каталог не читается — 0."""
        try:
            names = sorted(n for n in self._names() if n.endswith(".seg"))
        except OSError:
            return 0
        h = hashlib.blake2b(digest_size=8)
        seen = False
        for n in names:
            st = self._stat(self.path / n)
            if st is None:
                continue
            seen = True
            h.update(f"{n}\0{st.st_size}\n".encode())
        return (int.from_bytes(h.digest(), "big") or 1) if seen else 0

    # ── пачки счётчиков ──────────────────────────────────────────────────────
    def _cnt(self, side: str) -> Path:
        return self.path / f"cnt-{side}.seg"

    def _cnt_files(self, side: str) -> list[Path]:
        """Файл пачек стороны и запасные рядом с испорченным (`cnt-a.N.seg`) — по порядку."""
        try:
            names = self._names()
        except OSError:
            return []
        files = [n for n in names if n.startswith(f"cnt-{side}") and n.endswith(".seg")]
        return [self.path / n for n in sorted(files, key=lambda n: (len(n), n))]

    def append_counts(self, side: str, records: Sequence[bytes]) -> None:
        if records:
            files = self._cnt_files(side)
            self._append(files[-1] if files else self._cnt(side), records)

    def counts(self, side: str, after: int = 0) -> list[bytes]:
        """Пачки стороны с номером больше `after` — по порядку номеров, без повторов."""
        seen: dict[int, bytes] = {}
        for path in self._cnt_files(side):
            for r in self._load(path):
                n = head_at(r).n
                if n > after and n not in seen:
                    seen[n] = r
        return [seen[n] for n in sorted(seen)]

    def counts_last(self, side: str) -> int:
        return max((head_at(r).n for r in self.counts(side)), default=0)

    def drop_counts_upto(self, side: str, upto: int) -> None:
        self._writable()
        keep = self.counts(side, after=upto)
        files = self._cnt_files(side)
        if not files or len(keep) == sum(len(self._load(f)) for f in files):
            return
        if keep:
            _disk.write_atomic(self._cnt(side), b"".join(keep))
        for f in files:
            if f != self._cnt(side) or not keep:
                _unlink(f)
        _disk.fsync_dir(self.path)

    # ── отметка эпохи ────────────────────────────────────────────────────────
    def epoch_mark(self) -> EpochMark | None:
        """Отметка эпохи линии; нет, не читается или не той формы — `None`."""
        path = self.path / MARK
        if not self.foreign:
            try:
                with open(path, "rb") as f:
                    raw: bytes | None = f.read(_MARK_MAX + 1)
            except OSError:
                return None
        else:
            with self._dir() as fd:
                raw = None if fd is None else _disk.read(fd, self.path, MARK, _MARK_MAX)
        if not raw or len(raw) > _MARK_MAX:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        line, e = data.get("line"), data.get("e")
        if not isinstance(line, str) or not line or len(line) > 16:
            return None
        if not isinstance(e, int) or isinstance(e, bool) or e < 0:
            return None
        return EpochMark(line=line, e=e)

    def epoch_mark_put(self, mark: EpochMark) -> None:
        """Атомарно и с fsync (`_disk.write_atomic`); чужой каталог — отказ."""
        self._writable()
        _disk.write_atomic(self.path / MARK, json.dumps({"line": str(mark.line), "e": int(mark.e)}).encode())

    # ── целиком ──────────────────────────────────────────────────────────────
    def wipe(self) -> None:
        """Всё прочь (пара снята, возврат, новая линия), кроме файлов не записей. В режиме «чужой каталог» — по
        дескриптору каталога: ссылка на месте каталога или файла уводит снятие не дальше самой ссылки."""
        if self.foreign:
            with self._dir() as fd:
                if fd is None:
                    return
                for n in _disk.names(fd):
                    if n.endswith((".seg", ".tmp")):
                        _disk.unlink(fd, n)
                try:
                    os.fsync(fd)
                except OSError:
                    pass
            return
        try:
            names = os.listdir(self.path)
        except OSError:
            return
        for n in names:
            if n.endswith((".seg", ".tmp")):
                _unlink(self.path / n)
        _disk.fsync_dir(self.path)


__all__ = ["MARK", "SegDir"]
