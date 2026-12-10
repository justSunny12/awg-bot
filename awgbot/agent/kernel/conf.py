"""conf.py — чтение и запись объявленных настроек над файлами каталога части (`/etc/awg-bot/agent`).

Модуль читает СВОИ настройки только так: `base.conf.get(ONLINE_AFTER)` — действующее значение,
приведённое к виду объявления; умолчание — из объявления (умолчаний в местах чтения нет); пишет
своё — `base.conf.put(DECL, value)` (запись владельца реакцию владельца не зовёт, но такты,
назвавшие модуль в `wake`, будятся, сигнал интерфейсам `sig_settings_changed` уходит). Чужое
значение модуль берёт чтением договора владельца, не ключом (сторож: `Conf.get`/`Conf.put`
получают только константу, импортированную из `model` своего пакета).

Действующее значение — принятое. Файлы правят и руками (YAML остаётся). Что из файла принять,
решает модуль `settings` (вид и пределы объявления, проверка владельца ключа): он один держит
`Table` — принимает значения первым шагом старта (`settings.load`: до шагов старта модулей выше;
конструкторы модулей настроек не читают, до него `get` отдаёт умолчания) и после каждой подхваченной
правки руками. Ключ, значение которого в файле не принято, работает на
прежнем принятом значении этого процесса; у процесса прежнего нет (сверка при старте) — на
умолчании объявления. Прежнее принятое значение нигде не хранится, кроме памяти процесса: файл —
единственное хранилище настроек, его правку человека модуль не переписывает.

Ядро договоров модулей не импортирует: объявление оно принимает утиной формой `Declared` — её
исполняет `settings.model.Setting`. Секретные объявления (`secret=True`) через `Conf` не читаются —
их значения у `secretfile.SecretFile`.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Collection, Final, Mapping, Protocol, Sequence, TypeVar, cast

from awgbot.common import conflayout
from awgbot.proto.types import sys_text

T = TypeVar("T", covariant=True)
V = TypeVar("V")


class DeclaredLimits(Protocol):
    @property
    def kind(self) -> str: ...


class Declared(Protocol[T]):
    """Объявление настройки глазами ядра: ключ «<основа>.<путь>», умолчание, вид значения,
    файл раскладки, читается ли на каждом обращении, секрет ли."""

    @property
    def key(self) -> str: ...

    @property
    def default(self) -> T: ...

    @property
    def limits(self) -> DeclaredLimits: ...

    @property
    def file(self) -> str: ...

    @property
    def hot(self) -> bool: ...

    @property
    def secret(self) -> bool: ...


class Conf(Protocol):
    """Настройки процесса: таблица объявлений роли (собирает `settings.model.collect`) над
    файлами каталога части — то, что модуль получает в `Base.conf`."""

    def get(self, decl: Declared[V]) -> V:
        """Действующее значение по объявлению: принятое модулем `settings` (не принято ни разу —
        умолчание объявления). `hot` — действует последнее принятое (правка руками видна, как
        только её подхватил и принял наблюдатель каталога), иначе — принятое при старте процесса, а
        своя запись `put` меняет его сразу: правка руками ключа без `hot` ждёт перезапуска."""
        ...

    def put(self, decl: Declared[V], value: V) -> None:
        """Записать своё значение (атомарно, комментарии и порядок файла сохраняются); записанное —
        сразу принятое и действующее, в том числе у ключа без `hot` (запись программы — операция,
        развёртывание — до перезапуска не ждёт). Файл не разбирается на запись — `OSError` с местом;
        прежние значения целы."""

    def tz(self) -> str:
        """Пояс показа установки (IANA или «UTC+N») — планировщику и письмам; правило выбора —
        `settings.zone()`."""
        ...


class Table(Protocol):
    """Принятые значения — только модулю `settings` (аргумент `table` его `build`; другим
    модулям не даётся). Файлы — по раскладке объявлений (`Setting.file` и строки исключений
    `common/conflayout`); файлы каталога вне раскладки (`agent/unknown-4.2.yaml` и т. п.) не
    читаются."""

    def files(self) -> Mapping[str, Mapping[str, object]]:
        """Содержимое файлов раскладки: имя файла части → ключ «<основа>.<путь>» → значение, как
        лежит. Файл не разобран целиком — его нет в ответе, `OSError` не поднимается: файл назван в
        `broken()`."""
        ...

    def broken(self) -> Mapping[str, str]:
        """Файлы раскладки, которые не разобрались целиком при последнем чтении: имя → текст
        ошибки разбора (`SysText` — строка журнала и поле события)."""
        ...

    def marks(self) -> Mapping[str, tuple[tuple[int, int], ...]]:
        """Места ошибок разбора файлов из `broken()` — по отметкам самой ошибки разборщика, не по её тексту (в тексте
        кусок файла, и «line N, column M», написанное в файле, дало бы ложное место): имя → (строка, столбец) с
        единицы, отметка контекста раньше отметки ошибки. У ошибки отметок нет (кодек, не словарь) — пусто."""
        ...

    def accept(self, values: Mapping[str, object], *, absent: Collection[str] = ()) -> None:
        """Принять значения ключей (ключ → значение вида объявления); ключ, которого нет в
        `values`, держит прежнее принятое (не было — умолчание). `absent` — ключи без `hot`, которых в
        файлах при старте нет (первая сверка): до перезапуска действует умолчание, позднее принятое
        правкой руками его не меняет, а своя запись `Conf.put` меняет сразу."""


# ── исполнение: файлы каталога части ─────────────────────────────────────────

log = logging.getLogger("awgbot.kernel.conf")

_MISS: Final = object()
_ABSENT: Final = object()                                # снимка `memo`: записи о ключе в памяти не было


def place(decl: Declared[object]) -> tuple[str, str]:
    """Файл части и путь в нём для объявления: файл — объявления; путь — по строке раскладки
    `common/conflayout`, если она ведёт в тот же файл (исключения раскладки), иначе путь ключа без
    основы."""
    try:
        name, inner = conflayout.locate(decl.key)
    except KeyError:
        return decl.file, decl.key.partition(".")[2]
    return (name, inner) if name == decl.file else (decl.file, decl.key.partition(".")[2])


def value_in(raw: bytes | None, decl: Declared[V]) -> V:
    """Значение объявления `decl` по байтам его файла части, а не по каталогу частей (файл копии при
    слиянии): файла или ключа нет, значение не того вида, что умолчание, — умолчание. Файл не разбирается
    — `ValueError`."""
    if raw is None:
        return decl.default
    try:
        doc = _load(raw.decode("utf-8"))
    except Exception as e:                               # noqa: BLE001 — иерархия ошибок ruamel и кодека
        raise ValueError(f"файл {decl.file} не разбирается: {type(e).__name__}") from None
    got = _walk(doc, place(decl)[1])
    default = decl.default
    return got if got is not _MISS and type(got) is type(default) else default


def _walk(obj: object, path: str) -> object:
    for seg in path.split(".") if path else ():
        if not isinstance(obj, dict) or seg not in obj:
            return _MISS
        obj = obj[seg]
    return obj


class Files:
    """Исполнение `Conf` и `Table` над каталогом частей `root` (`/etc/awg-bot`: `agent/…`, `bot/…`).
    Один объект на процесс, его создаёт вход процесса (`agent/main.py`): модули получают его как
    `Conf`, модуль `settings` — ещё и как `Table`. Сверх протоколов (зовут до шагов старта):
    `declare` — объявления роли (вход процесса), `zone_by` — пояс показа (модуль `settings`),
    `on_put` — слушатели своей записи владельца (планировщик будит такты, `settings` называет
    сигнал интерфейсам), `drop` — снять ключ из файла, `memo` и `revert` — откат своей записи (модуль
    `settings`: откат копии настроек)."""

    def __init__(self, root: str | Path, *, read_only: bool = False) -> None:
        """`read_only` — каталог частей только читается (вход восстановления: настройки результата кладёт
        раскладка слияния рядом с живыми, а живые файлы трогает только сценарий): `put`/`drop` — `PermissionError`."""
        self._root: Final = Path(root)
        self._read_only: Final = read_only
        self._lock: Final = threading.RLock()
        self._decls: dict[str, Declared[object]] = {}
        self._accepted: dict[str, object] = {}
        # `hot = False`: действующее против правки руками — принятое первым, до перезапуска; `_MISS` — умолчание
        # (ключа при старте в файле не было или его сняла своя запись). Своя запись `put`/`drop` меняет его сразу: запись
        # программы — операция, развёртывание — до перезапуска не ждёт
        self._frozen: dict[str, object] = {}
        self._broken: dict[str, str] = {}
        self._marks: dict[str, tuple[tuple[int, int], ...]] = {}
        self._zone: Callable[[], str] = lambda: ""
        self._puts: list[Callable[[str], None]] = []
        self.self_writing: Final = threading.Event()   # своя запись идёт — наблюдатель каталога её пропускает

    # ── сборка ───────────────────────────────────────────────────────────────

    def declare(self, decls: Sequence[Declared[object]]) -> None:
        """Объявления роли (`settings.model.collect`): по ним — раскладка файлов (`files`, `put`) и
        какие файлы читаются. Зовёт вход процесса один раз, до первого `files`; повторный вызов
        заменяет перечень, принятое остаётся."""
        with self._lock:
            self._decls = {d.key: d for d in decls}

    def zone_by(self, zone: Callable[[], str]) -> None:
        """Откуда `tz()` берёт пояс показа: функция модуля `settings` (`settings.zone()`), зовётся при
        каждом `tz()`. Не названа — пустая строка."""
        self._zone = zone

    def on_put(self, fn: Callable[[str], None]) -> None:
        """`fn(ключ)` — после каждой своей записи владельца (`put`, `drop`), в потоке записи, по порядку
        подписки; отказ слушателя — строка журнала, запись не отменяется. Правку руками и запись
        `settings.set` слушатели не получают — их сообщает модуль `settings`."""
        self._puts.append(fn)

    # ── Conf ─────────────────────────────────────────────────────────────────

    def get(self, decl: Declared[V]) -> V:
        if decl.secret:
            raise KeyError(f"{decl.key}: секрет через настройки не читается")
        with self._lock:
            source = self._accepted if decl.hot else self._frozen
            value = source.get(decl.key, _MISS)
        return decl.default if value is _MISS else cast(V, value)

    def put(self, decl: Declared[V], value: V) -> None:
        if decl.secret:
            raise KeyError(f"{decl.key}: секрет через настройки не пишется")
        name, inner = place(decl)
        # файл и память — одним захватом: две записи одного ключа иначе разошлись бы (файл — вторая, память — первая)
        with self._lock:
            self._write(name, inner, value)
            self._accepted[decl.key] = value
            self._frozen[decl.key] = value
        self._heard(decl.key)

    def drop(self, decl: Declared[V]) -> bool:
        """Снять ключ из его файла (атомарно, комментарии и порядок прочего целы; разделы, ставшие
        пустыми, остаются): после снятия действует умолчание объявления. Ответ — был ли ключ в файле;
        файла или ключа нет — ничего и `False`. Файл не разбирается — `OSError` с местом; прежнее
        содержимое цело. Снятие — своя запись владельца: слушатели `on_put` получают ключ; у ключа без `hot`
        умолчание действует сразу, как записанное `put`."""
        if decl.secret:
            raise KeyError(f"{decl.key}: секрет через настройки не снимается")
        name, inner = place(decl)
        with self._lock:
            if not self._cut(name, inner):
                return False
            self._accepted.pop(decl.key, None)
            # ключ без `hot`: снятое своей записью не действует и до перезапуска — как своя запись `put`
            self._frozen[decl.key] = _MISS
        self._heard(decl.key)
        return True

    def memo(self, decl: Declared[V]) -> object:
        """Снимок действующего значения ключа — для `revert` (до своей записи, которую, может быть, придётся
        откатить)."""
        with self._lock:
            return (self._accepted.get(decl.key, _ABSENT), self._frozen.get(decl.key, _ABSENT))

    def revert(self, decl: Declared[V], found: bool, held: object, memo: object) -> None:
        """Откат своей записи: файл — как лежал (`found` — ключ в нём был, `held` — значение как лежало; не был —
        снимается), действующее — снимок `memo`, а не значение файла: лежавшее в файле могло не быть принятым
        (вне пределов, пустое) — тогда действовало прежнее принятое или умолчание, оно и возвращается. Файл и
        память — одним захватом; слушатели `on_put` получают ключ, когда действует уже возвращённое. Файл не
        разбирается — `OSError` с местом, ни файл, ни действующее не тронуты."""
        if decl.secret:
            raise KeyError(f"{decl.key}: секрет через настройки не пишется")
        name, inner = place(decl)
        accepted, frozen = cast("tuple[object, object]", memo)
        with self._lock:
            if found:
                self._write(name, inner, held)
            else:
                self._cut(name, inner)
            for cell, value in ((self._accepted, accepted), (self._frozen, frozen)):
                if value is _ABSENT:
                    cell.pop(decl.key, None)
                else:
                    cell[decl.key] = value
        self._heard(decl.key)

    def tz(self) -> str:
        return self._zone()

    def _heard(self, key: str) -> None:
        for fn in tuple(self._puts):
            try:
                fn(key)
            except Exception:                            # noqa: BLE001 — слушатель запись не отменяет
                log.exception("слушатель записи настройки %s", key)

    def _cut(self, name: str, inner: str) -> bool:
        """Снять путь из файла части; ответ — был ли он там."""
        *head, last = inner.split(".")

        def cut(doc: Any) -> bool:
            cur = doc
            for seg in head:
                cur = cur.get(seg) if isinstance(cur, dict) else None
            if not isinstance(cur, dict) or last not in cur:
                return False
            del cur[last]
            return True

        return self._rewrite(name, cut, create=False)

    def _write(self, name: str, inner: str, value: object) -> None:
        """Записать значение под путём в файле части: комментарии и порядок целы (ruamel), атомарно.
        Файл не разбирается — `OSError` с местом; прежнее содержимое цело."""
        *head, last = inner.split(".")

        def put(doc: Any) -> bool:
            cur = doc
            for seg in head:
                if seg not in cur or not isinstance(cur[seg], dict):
                    cur[seg] = {}
                cur = cur[seg]
            cur[last] = value
            return True

        self._rewrite(name, put, create=True)

    def _rewrite(self, name: str, edit: Callable[[Any], bool], *, create: bool) -> bool:
        """Правка файла части: разобрать (ruamel — комментарии и порядок целы), `edit(doc)` (ложь —
        править нечего, файл не трогается), записать атомарно. Подмена — как у файла секретов: свой
        временный файл рядом, fsync его до подмены и fsync каталога после — правка переживает потерю
        питания целиком либо не случается. Файла нет и `create` ложно — ложь."""
        if self._read_only:
            raise PermissionError(f"{name}: каталог частей открыт только на чтение")
        from ruamel.yaml import YAML                     # ленивый импорт: на старте не нужен
        path = self._root / name
        ruamel = YAML()
        ruamel.preserve_quotes = True
        with self._lock:
            if not path.exists() and not create:
                return False
            try:
                doc = (ruamel.load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
            except Exception as e:                       # noqa: BLE001 — иерархия ошибок ruamel
                mark = getattr(e, "problem_mark", None)
                line = int(getattr(mark, "line", -1)) + 1
                raise OSError(f"{name}: файл не разбирается на запись (строка {line})") from e
            if not edit(doc):
                return False
            fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
            self.self_writing.set()
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    ruamel.dump(doc, f)
                    f.flush()
                    os.fsync(f.fileno())
                if path.exists():
                    os.chmod(tmp, path.stat().st_mode & 0o777)
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            finally:
                self.self_writing.clear()
            _sync_dir(path.parent)
            return True

    # ── Table ────────────────────────────────────────────────────────────────

    def _layout(self) -> tuple[str, ...]:
        with self._lock:
            names = [place(d)[0] for d in self._decls.values() if not d.secret]
        return tuple(dict.fromkeys(names))

    def files(self) -> Mapping[str, Mapping[str, object]]:
        out: dict[str, Mapping[str, object]] = {}
        broken: dict[str, str] = {}
        marks: dict[str, tuple[tuple[int, int], ...]] = {}
        for name in self._layout():
            path = self._root / name
            if not path.exists():
                out[name] = {}
                continue
            try:
                content = _load(path.read_text(encoding="utf-8"))
            except Exception as e:                       # noqa: BLE001 — файл, правленный руками, бывает любым
                broken[name], marks[name] = sys_text(e), _marks_of(e)
                continue
            if not isinstance(content, dict):
                broken[name], marks[name] = "не словарь", ()
                continue
            out[name] = self._keys_of(name, content)
        with self._lock:
            self._broken, self._marks = broken, marks
        return out

    def _keys_of(self, name: str, content: dict[str, object]) -> dict[str, object]:
        """Содержимое файла части → «основа.путь» → значение. Объявленный ключ — целиком (раздел или
        перечень под ним — значение); прочее — до листьев (незнакомые ключи называет `settings`)."""
        with self._lock:
            mine = {d.key: d for d in self._decls.values() if place(d)[0] == name and not d.secret}
        out: dict[str, object] = {}
        taken: set[str] = set()
        for key, decl in mine.items():
            inner = place(decl)[1]
            value = _walk(content, inner)
            taken.add(inner)
            if value is not _MISS:
                out[key] = value
        stems = sorted({key.partition(".")[0] for key in mine} | set(conflayout.stems_of(name)))
        for inner, value in _leaves(content, ""):
            if any(inner == t or inner.startswith(t + ".") for t in taken):
                continue
            found = next((k for k in (_key_of(stem, name, inner) for stem in stems) if k is not None), None)
            if found is None:
                # путь вне строк раскладки: ключ под единственной основой файла, иначе — путём как есть
                found = f"{stems[0]}.{inner}" if len(stems) == 1 else inner
            out.setdefault(found, value)
        return out

    def broken(self) -> Mapping[str, str]:
        with self._lock:
            return dict(self._broken)

    def marks(self) -> Mapping[str, tuple[tuple[int, int], ...]]:
        with self._lock:
            return dict(self._marks)

    def accept(self, values: Mapping[str, object], *, absent: Collection[str] = ()) -> None:
        with self._lock:
            for key in absent:
                if key not in values:
                    self._frozen.setdefault(key, _MISS)
            for key, value in values.items():
                self._accepted[key] = value
                self._frozen.setdefault(key, value)


def _sync_dir(folder: Path) -> None:
    """fsync каталога после подмены файла: запись о новом файле в каталоге — тоже на диск."""
    try:
        dirfd = os.open(str(folder), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dirfd)
    except OSError:
        pass
    finally:
        os.close(dirfd)


def _load(text: str) -> object:
    """Разобрать YAML файла части безопасным загрузчиком; пустой файл — пустой словарь."""
    from ruamel.yaml import YAML                         # ленивый импорт: на старте нужен один раз
    got = YAML(typ="safe", pure=True).load(text)
    return {} if got is None else _plain(got)


def _marks_of(error: BaseException) -> tuple[tuple[int, int], ...]:
    """Отметки ошибки разбора ruamel (`context_mark`, `problem_mark`: строка и столбец с нуля) — с единицы."""
    out: list[tuple[int, int]] = []
    for mark in (getattr(error, "context_mark", None), getattr(error, "problem_mark", None)):
        line, col = getattr(mark, "line", None), getattr(mark, "column", None)
        if isinstance(line, int) and isinstance(col, int):
            out.append((line + 1, col + 1))
    return tuple(out)


def _plain(obj: object) -> object:
    """Значение без типов загрузчика: словари, перечни, скаляры."""
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return obj


def _leaves(obj: object, prefix: str) -> list[tuple[str, object]]:
    if isinstance(obj, dict) and obj:
        out: list[tuple[str, object]] = []
        for k, v in obj.items():
            out += _leaves(v, f"{prefix}.{k}" if prefix else str(k))
        return out
    return [(prefix, obj)] if prefix else []


def _key_of(stem: str, name: str, inner: str) -> str | None:
    """Ключ «основа.путь» для пути в файле части по строкам раскладки основы; у основы без строк —
    путь под основой. Путь вне строк этой основы — `None`."""
    rows = [r for r in conflayout.ROWS if r[0] == stem]
    if not rows:
        return f"{stem}.{inner}"
    for _, r_path, r_file, r_key in rows:
        if r_file != name:
            continue
        if not r_key or inner == r_key or inner.startswith(r_key + "."):
            rest = inner[len(r_key):].lstrip(".") if r_key else inner
            return ".".join(p for p in (stem, r_path, rest) if p)
    return None


__all__ = ["Conf", "Declared", "DeclaredLimits", "Files", "Table", "place", "value_in"]
