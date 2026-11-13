"""_spy.py — осмотр присланной копии и выпуск копии кодами договора.

Тела осмотра (`_inspect.inspect`) и подготовки выпуска (`_restore.prepare_release`)
отвечают прежнему слою словами: отказ правила приёма, шага схемы и перехода на
выпуск — словами соседа. Тела не переписываются: операция договора зовёт их над
тем же модулем, у которого метка копии и выпуск — наблюдатели над теми же
портами. Наблюдатель запоминает исход правила кодом (тот же, из которого порт
строит слова), итог плана выпуска и отказ шага (код причины ядра и ключи); отказ
перехода — кодом по его словам. Слова остальных отказов осмотра — константы
самого тела.

Ключевая фраза и ключ копий сюда не приходят: наблюдатели видят метку, заголовок
базы, итог плана выпуска и слова отказов.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NoReturn, Sequence

from awgbot.agent.backups import _inspect, _restore
from awgbot.agent.backups._accept import Verdict
from awgbot.agent.backups._ports import Label, Rec, Release
from awgbot.agent.backups.model import (DB_UNREADABLE, NO_PHRASE, NOT_BACKUP, OPEN, RANDOM_KEY, STEP_FAILED,
                                        WRONG_PHRASE)
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

KEYS_MAX = 20                                            # ключей без владельца в отказе — как в словах ядра
DETAIL_MAX = 1000                                        # слова причины в отказе — как у ответа внешнего исполнителя

# слова отказов самого тела осмотра → код договора
_WORDS = {_inspect.OPEN_REFUSAL: OPEN, _inspect.NOT_BACKUP: NOT_BACKUP, _inspect.RANDOM_KEY: RANDOM_KEY,
          _inspect.NO_PHRASE_HERE: NO_PHRASE, _inspect.WRONG_PHRASE: WRONG_PHRASE,
          _inspect.UNREADABLE: DB_UNREADABLE}


@dataclass
class _Seen:
    verdict: Verdict | None = None
    step: tuple[str, str] | None = None
    keys: tuple[str, ...] = ()
    rel: Rec = field(default_factory=dict)


class _Refused(Exception):
    """Отказ перехода на выпуск копии — данными договора."""

    def __init__(self, data: dict[str, Any]) -> None:
        super().__init__(data.get("why"))
        self.data = data


def _release_refusal(inner: Release, text: str, version: str) -> dict[str, Any] | None:
    got = inner.why(text, version)
    if got is None:
        return None
    code, extra = got
    return {"why": code, "version": version, **{k: extra[k] for k in ("generation", "here", "requires") if k in extra}}


class _Label:
    """Метка копии с наблюдателем за правилом приёма и шагом схемы."""

    def __init__(self, inner: Label, seen: _Seen) -> None:
        self._in, self._seen = inner, seen

    def build(self, role: str) -> Rec:
        return self._in.build(role)

    def read(self, plain: bytes) -> Rec | None:
        return self._in.read(plain)

    def check(self, label: Rec | None, *, admin_id_copy: str, chat: bool, db: bytes | None = None) -> str:
        v = self._in.verdict(label, admin_id_copy=admin_id_copy, chat=chat, db=db)
        self._seen.verdict = v
        return self._in.words(v)

    def verdict(self, label: Rec | None, *, admin_id_copy: str, chat: bool, db: bytes | None = None) -> Verdict:
        return self._in.verdict(label, admin_id_copy=admin_id_copy, chat=chat, db=db)

    def words(self, verdict: Verdict) -> str:
        return self._in.words(verdict)

    def env_admin_id(self, raw_env: bytes | None) -> str:
        return self._in.env_admin_id(raw_env)

    def step_refused(self, why: str, detail: str, keys: Sequence[str] = ()) -> str:
        self._seen.step, self._seen.keys = (why, detail), tuple(keys)
        return self._in.step_refused(why, detail, keys)

    def installed_digest(self) -> str:
        return self._in.installed_digest()

    def root_dir(self) -> str:
        return self._in.root_dir()


class _Release:
    """Выпуск копии с наблюдателем за планом; отказ перехода — данными договора."""

    def __init__(self, inner: Release, seen: _Seen) -> None:
        self._in, self._seen = inner, seen

    def meta_cache(self) -> Any:
        return self._in.meta_cache()

    def plan(self, label: Rec, *, meta_cache: Any, installed_release: bool) -> Rec:
        rel = self._in.plan(label, meta_cache=meta_cache, installed_release=installed_release)
        self._seen.rel = rel
        return rel

    def public(self, rel: Rec) -> Rec:
        return self._in.public(rel)

    def same(self) -> str:
        return self._in.same()

    def _version(self) -> str:
        return str(self._seen.rel.get("version") or "")

    def fetch(self, rel: Rec) -> str:
        try:
            return self._in.fetch(rel)
        except Exception as e:                           # noqa: BLE001 — класс ошибки соседа модулю не виден
            data = _release_refusal(self._in, str(e), str(rel.get("version") or ""))
            if data is None:
                raise
            raise _Refused(data) from None

    def refuse(self, text: str) -> NoReturn:
        data = _release_refusal(self._in, text, self._version())
        if data is None:
            self._in.refuse(text)
        raise _Refused(data)

    def why(self, text: str, version: str) -> tuple[str, Rec] | None:
        return self._in.why(text, version)


def _view(m: Backups, seen: _Seen) -> Backups:
    """Тот же модуль (ядро, часы, память процесса, остальные порты) с наблюдателями
    у метки и выпуска."""
    from awgbot.agent.backups.ops import Backups
    return Backups(m.kernel, clock=m.clock,
                   ports=replace(m.p, label=_Label(m.p.label, seen), release=_Release(m.p.release, seen)))


def _refusal(m: Backups, seen: _Seen, words: str) -> dict[str, Any]:
    """Данные отказа осмотра по тому, что видели наблюдатели, иначе — по словам тела."""
    v = seen.verdict
    if v is not None and not v.ok:
        data: dict[str, Any] = {"why": v.why, "version": v.version}
        if v.floor:
            data["floor"] = v.floor
        return data
    if seen.rel.get("error"):
        version = str(seen.rel.get("version") or "")
        got = _release_refusal(m.p.release, str(seen.rel["error"]), version)
        if got is None:
            raise RuntimeError("отказ перехода на выпуск копии без кода договора")
        return got
    if seen.step is not None:
        why, detail = seen.step
        if why == DB_UNREADABLE or not (detail or why):
            return {"why": DB_UNREADABLE}
        step: dict[str, Any] = {"why": STEP_FAILED}
        if why:
            step["cause"] = why
        if detail:
            step["detail"] = detail[:DETAIL_MAX]          # слова ядра: из кода и ключей их не собрать
        if seen.keys:
            step["keys"] = list(seen.keys[:KEYS_MAX])
        return step
    code = _WORDS.get(words)
    if code is None:
        raise RuntimeError("отказ осмотра копии без кода договора")
    return {"why": code}


def inspect(m: Backups, blob: bytes, filename: str) -> dict[str, Any]:
    """Тело осмотра над модулем с наблюдателями: годится — его ответ как есть,
    нет — `ApiError` с кодом договора."""
    seen = _Seen()
    got = _inspect.inspect(_view(m, seen), blob, filename)
    if not got.get("ok"):
        raise ApiError("failed", _refusal(m, seen, str(got.get("error") or "")))
    return got


def prepare_release(m: Backups, plan: dict[str, Any]) -> str:
    """Тело подготовки выпуска над модулем с наблюдателями: путь скачанного выпуска
    (пусто — перехода нет), отказ — `ApiError` с кодом договора."""
    try:
        return _restore.prepare_release(_view(m, _Seen()), plan)
    except _Refused as e:
        raise ApiError("failed", e.data) from None
