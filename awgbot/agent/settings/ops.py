"""ops.py — исполнение договора модуля settings: настройки установки.

Таблица объявлений роли — из `SETTINGS` модулей (`model.collect`); файлы и принятые значения —
настройки процесса ядра (`_files.Files`). Чтение отдаёт значение ключа словом и видом — как оно
лежит в файле, без умолчаний: умолчание у каждого места показа своё (его называет `rules`). Записанное не принято —
отдаётся действующее: показать лежащее или умолчание значило бы назвать не то, на чём работает хост.
Запись проверяет слово по объявлению и проверкой владельца ключа и пишет его тем же писателем, что
запись владельца: комментарии и порядок файла целы, замена атомарна; записанное — сразу принятое.

После записи — реакция владельца (`Owners.changed`): прежде её делал экран, записавший настройку,
— сразу, не дожидаясь такта. Запись при этом уже сделана: отказ реакции её не отменяет (строка
журнала, досведёт такт модуля). Сигнал интерфейсам и повод планировщику идут от самой записи
(слушатель своей записи, `build.py`).
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, tzinfo
from typing import Callable, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf, place
from awgbot.agent.kernel.errors import ConfUnwritable
from awgbot.agent.settings import _parse
from awgbot.agent.settings._files import Files
from awgbot.agent.settings._sweep import Memo, Swept, Sweeper
from awgbot.agent.settings.needs import Owners
from awgbot.agent.settings.model import (FED, TIMEZONE, UNWRITABLE, FedPut, Held, Key, RuleInfo, Setting, Text,
                                         TzName, Value, Zone, ZoneSource)
from awgbot.common import clock as zones
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.settings")

CHOICES_MAX: Final = 32
DEFAULT_MAX: Final = 16_384
ZONE_MAX: Final = 64


def _invalid(bad: _parse.Bad) -> ApiError:
    data: dict[str, object] = {"why": bad.why}
    if bad.why == "range":
        data.update(lo=bad.lo, hi=bad.hi)
    elif bad.why == "choice":
        data["choices"] = bad.choices
    elif bad.why == "long":
        data["max"] = bad.max
    elif bad.why in ("key", "not_toggle"):
        data["key"] = bad.key
    return ApiError("invalid", data)


def offset_label(tz: tzinfo, at: datetime) -> str:
    """«UTC+5», «UTC+5:30», «UTC-3», «UTC» — смещение пояса без имени в момент `at` («сейчас» часов
    сборки)."""
    off = at.astimezone(tz).utcoffset() or timedelta(0)
    minutes = int(off.total_seconds() // 60)
    if not minutes:
        return "UTC"
    sign = "+" if minutes > 0 else "-"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours}" + (f":{rest:02d}" if rest else "")


class Settings:
    """Настройки установки (см. шапку)."""

    def __init__(self, *, conf: Conf, decls: Mapping[str, Setting[object]], files: Files, sweeper: Sweeper,
                 owners: Callable[[], Owners], clock: Clock, swept: Callable[[Swept], None],
                 fed: frozenset[str] = frozenset()) -> None:
        """`swept` — путь итога сверки, как у правки руками (`starts.Steps.took`): событие о непринятом, реакция
        владельцев и повод планировщику об изменившихся ключах. `fed` — ключи, которые на этом хосте задаёт
        сервер AWG: их пишет только `fed_put`."""
        self._conf: Final = conf
        self._fed: Final = fed
        self._swept: Final = swept
        self._clock: Final = clock
        self._decls: Final = decls
        self._files: Final = files
        self._sweeper: Final = sweeper
        self._owners: Final = owners
        self._zone_lock: Final = threading.Lock()
        self._zone: tuple[str, Zone] | None = None

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, keys: list[Key]) -> list[Value]:
        bad = [k for k in keys if not _parse.key_ok(k)]
        if bad:
            raise _invalid(_parse.invalid_key(bad[0]))
        contents = self._files.files()
        out: list[Value] = []
        for key in keys:
            decl = self._decls.get(key)
            if decl is not None and self._sweeper.refused(key):
                out.append(_parse.value_of(key, True, self._conf.get(decl), refused=True))
                continue
            out.append(_parse.value_of(key, *self._held(contents, key)))
        return out

    def rules(self, keys: list[Key]) -> list[RuleInfo]:
        return [self._rule(key) for key in keys]

    def _rule(self, key: Key) -> RuleInfo:
        decl = self._decls.get(key)
        if decl is None:
            return RuleInfo(key=key, kind="none", lo=None, hi=None, choices=(), form="", max=None, default="",
                            unit="", writable=False, restart=False)
        lim = decl.limits
        default = _parse.word_of(decl.default)
        return RuleInfo(key=key, kind=lim.kind, lo=lim.lo, hi=lim.hi,
                        choices=tuple(str(c)[:64] for c in lim.choices[:CHOICES_MAX]), form=lim.form, max=lim.max,
                        default=default[:DEFAULT_MAX],
                        unit=lim.unit, writable=decl.settable and key not in self._fed,
                        restart=not decl.hot)

    def zone(self) -> Zone:
        """Пояс считается один раз на значение ключа: смена ключа действует сразу, смена пояса хоста — после
        перезапуска; планировщик и письма спрашивают пояс часто."""
        value = str(self._conf.get(TIMEZONE) or "")
        with self._zone_lock:
            if self._zone is not None and self._zone[0] == value:
                return self._zone[1]
            z = zones.resolve(value)
            host_tz, _ = (z.tz, z.host_name) if z.source == "host" else zones.host_zone()
            now = self._clock.now()
            host = TzName((z.host_name or offset_label(host_tz, now))[:ZONE_MAX])
            name = TzName((z.name or offset_label(z.tz, now))[:ZONE_MAX])
            got = Zone(name=name, source=_source(z.source), host=host, bad=z.bad_value[:ZONE_MAX])
            self._zone = (value, got)
            return got

    # ── запись ───────────────────────────────────────────────────────────────

    def set(self, key: Key, value: Text) -> Value:
        if not _parse.key_ok(key):
            raise _invalid(_parse.invalid_key(key))
        decl = self._decls.get(key)
        if decl is None:
            raise _invalid(_parse.invalid_key(key))
        if key in self._fed:
            raise ApiError("invalid", {"why": FED, "key": key})
        stored = self._checked(decl, value, self._files.files())
        self._write(decl, stored)
        self._sweeper.save()
        self._react(key)
        return _parse.value_of(key, True, stored)

    def _checked(self, decl: Setting[object], text: str, contents: Mapping[str, Mapping[str, object]]) -> object:
        """Слово записи → значение для файла. У ключа со своей проверкой значение для файла даёт
        проверка владельца — словом, которое ввёл человек (как «never» у расписания обновлений:
        слово владельца, а не ряд объявления); слово до неё проходит вид объявления (тумблер —
        «true»/«false», число — числом: проверка владельца не обязана разбирать вид), а её
        значение — пределы объявления, иначе следующая сверка файла его бы не приняла. Без
        проверки владельца — по объявлению. Ключ без `settable` — только тумблер, только у ключа вида
        bool и поверх тумблера или пустого места; значение проверки владельца — и здесь через вид и
        пределы объявления."""
        try:
            if not decl.settable:
                stored: object = _parse.toggle(decl, text, *self._held(contents, decl.key))
                checked = self._owners().checked(decl.key, text)
                return stored if checked is None else _parse.from_file(decl, checked)
            _parse.shaped(decl, text)
            if decl.key == TIMEZONE.key:
                text = _zone_word(text)
            checked = self._owners().checked(decl.key, text)
            if checked is None:
                return _parse.parse(decl, text)
            return _parse.from_file(decl, checked)
        except _parse.Bad as bad:
            raise _invalid(bad) from None

    def _write(self, decl: Setting[object], stored: object) -> None:
        name = place(decl)[0]
        try:
            self._files.put(decl, stored)
        except OSError as e:
            line = e.line if isinstance(e, ConfUnwritable) else 0
            raise ApiError("failed", {"why": UNWRITABLE, "file": name, "line": line}) from None
        self._sweeper.written(decl.key, stored, name)

    def _react(self, key: str) -> None:
        try:
            self._owners().changed(key)
        except Exception as e:                           # noqa: BLE001 — записанное не откатывается
            log.warning("реакция на запись %s: %s", key, e)

    # ── настройки от сервера AWG ─────────────────────────────────────────────

    def values(self, keys: list[Key]) -> list[Held]:
        out: list[Held] = []
        for key in keys:
            decl = self._decls.get(key)
            if decl is None:
                continue
            out.append(Held(key=Key(decl.key), value=json.dumps(_plain(self._conf.get(decl)), ensure_ascii=False)))
        return out

    def fed_put(self, items: list[Held]) -> FedPut:
        contents = self._files.files()
        done: list[tuple[Setting[object], bool, object, tuple[object, Memo]]] = []
        failed, why = "", ""
        for item in items:
            decl = self._decls.get(item.key)
            stored = self._fed_value(decl, item.value)
            if decl is None or stored is _BAD:
                failed, why = item.key, "value"
                break
            found, held = self._held(contents, decl.key)
            memo = (self._files.memo(decl), self._sweeper.memo(decl.key))
            try:
                self._write(decl, stored)
            except ApiError:
                failed, why = item.key, "write"
                break
            done.append((decl, found, held, memo))
        if failed:
            self._undo(done)
            return FedPut(written=(), failed=failed[:128], why="write" if why == "write" else "value")
        self._sweeper.save()
        for decl, _, _, _ in done:
            self._react(decl.key)
        return FedPut(written=tuple(Key(d.key) for d, _, _, _ in done))

    def _fed_value(self, decl: Setting[object] | None, text: str) -> object:
        if decl is None or decl.key not in self._fed:
            return _BAD
        try:
            held = json.loads(text)
        except ValueError:
            return _BAD
        value, why = self._sweeper.accept_one(decl, held)
        return _BAD if why is not None else value

    def _undo(self, done: list[tuple[Setting[object], bool, object, tuple[object, Memo]]]) -> None:
        """Записанное до отказа — к прежнему. Файл — как лежал: ключа прежде в файле не было — снимается (не
        умолчанием: такой ключ и после отката берёт умолчание своего выпуска); ключ, лежавший пустым, остаётся
        пустым — по той же причине. Действующее — как было до пачки, а не «из файла»: лежавшее могло быть не принято (вне пределов, пустое),
        и тогда действовало прежнее принятое или умолчание. Слушатели своей записи слышат возврат; итог сверки —
        тем же путём, что итог правки руками."""
        for decl, found, held, (files_memo, sweep_memo) in reversed(done):
            try:
                self._files.revert(decl, found, held, files_memo)
            except OSError as e:
                log.error("настройки от сервера AWG: %s не возвращён к прежнему значению: %s", decl.key, e)
                continue
            self._sweeper.revert(decl.key, sweep_memo)
        self._swept(self._sweeper.sweep())

    # ── файл ─────────────────────────────────────────────────────────────────

    def _held(self, contents: Mapping[str, Mapping[str, object]], key: str) -> tuple[bool, object]:
        """(есть ли ключ в файле, значение как лежит)."""
        decl = self._decls.get(key)
        names = [place(decl)[0]] if decl is not None else list(contents)
        for name in names:
            keys = contents.get(name, {})
            if key in keys:
                return True, keys[key]
        return False, None


_BAD: Final = object()


def _zone_word(text: str) -> str:
    """Пояс, который пишет человек, — только настоящий: его опечатка — отказ записи. Лежащее в файле и
    присланное сервером AWG так не проверяется: там нераспознанный пояс — пояс хоста и строка о нём
    (`zone().bad`), а не отказ."""
    word = zones.written(text)
    if word is None:
        raise _parse.Bad(_parse.FORMAT)
    return word


def _plain(value: object) -> object:
    """Действующее значение — к JSON: перечень (кортеж объявления) — списком."""
    return list(value) if isinstance(value, tuple) else value


def _source(source: str) -> ZoneSource:
    return "conf" if source == "conf" else "conf_bad" if source == "conf_bad" else "host"


__all__ = ["Settings", "offset_label"]
