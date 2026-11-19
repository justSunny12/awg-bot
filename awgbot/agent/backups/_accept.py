"""_accept.py — правило приёма присланной копии.

Копии 5.x, и только они. Нижняя граница — своя линия (`proto.release.LINE`): копия, снятая ниже, —
`too_old` (копии 4.x не принимаются; разбора прежней формы — случайного ключа, копии шлюза, базы 4.x —
нет). Восстановление выпуск сервера не меняет: копию, снятую на выпуске не новее установленного,
восстанавливает установленный код (шаги схемы 5.x доводят её базу); копия с выпуска новее — `newer`
(сначала обновиться до её выпуска).

Какая база в копии, говорит сама база: номер схемы и редакция в заголовке `state/bot.db`; метка
повторяет их полями `db_step`/`db_rev` — для того, кто держит только метку (копия без базы). Номер
схемы новее кода — `schema_newer`; номер кода, редакция другая — `build_copy` (копия промежуточной
сборки: на ней шаг дописывался, её база этой версии не подходит); номер не 5.x — `not_backup`.

Из чата — ещё и администратор: копия своя, если у её администратора (участник с ролью `admin` и
привязкой Telegram в базе копии) есть привязка Telegram здешнего администратора; в копии
администратора нет — сверять не по чему, копия своя. Из терминала чужую копию восстановить можно.

Фраза и ключ копий сюда не приходят: правило видит метку, заголовок базы и номера Telegram.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Final, Mapping, Sequence

from awgbot.agent.backups import model as m
from awgbot.agent.backups._label import SCHEMA
from awgbot.agent.kernel import migrate
from awgbot.common import version as _version
from awgbot.proto.release import LINE

GW_ROLE: Final = "gw"                       # копии шлюза бывали только у выпусков 4.x


@dataclass(frozen=True)
class Verdict:
    """Исход правила: `why` — код отказа (`model`), пусто — копия годится; `version` — выпуск копии из
    метки (пусто — не назван); `installed` — установленный выпуск (у `newer`)."""
    why: str = ""
    version: str = ""
    installed: str = ""

    @property
    def ok(self) -> bool:
        return not self.why

    def data(self) -> dict[str, str]:
        """Данные отказа `failed{why, version}` (выпуск копии, пусто — не назван); у `newer` — ещё
        `installed`."""
        out = {"why": self.why, "version": self.version}
        if self.why == m.NEWER:
            out["installed"] = self.installed
        return out


def code_base() -> tuple[int, int]:
    """(номер схемы, редакция последнего шага) — к чему код приводит базу."""
    return migrate.latest(), (migrate.STEPS[-1].rev if migrate.STEPS else 0)


def _base(label: Mapping[str, Any], got: tuple[int, int] | None) -> tuple[int, int] | None:
    """База копии: заголовок; без него — поля метки."""
    if got is not None:
        return got
    step, rev = label.get("db_step"), label.get("db_rev")
    if type(step) is int and type(rev) is int:
        return step, rev
    return None


def decide(label: Mapping[str, Any] | None, *, db_head: tuple[int, int] | None, installed: str,
           generation: Callable[[], int], chat: bool,
           copy_admins: Callable[[], Sequence[str] | None] = lambda: None,
           here_admins: Callable[[], Sequence[str]] = lambda: ()) -> Verdict:
    """Годится ли копия. `db_head` — заголовок её базы (`_label.head`); `installed` — установленный
    выпуск; `generation` — поколение AmneziaWG поставки; `copy_admins` / `here_admins` — привязки
    Telegram администратора в базе копии (`None` — сверять не по чему) и здесь. Что дорого узнать,
    спрашивается только когда нужно."""
    if not label:
        return Verdict(m.NOT_BACKUP)
    ver = str(label.get("version") or "")
    if str(label.get("role") or "") == GW_ROLE or label.get("schema") != SCHEMA:
        return Verdict(m.TOO_OLD, version=ver)
    got, line = _version.parse(ver), _version.parse(LINE)
    if got is None or line is None or got < line:
        return Verdict(m.TOO_OLD, version=ver)
    here = _version.parse(installed)
    if here is not None and got > here:
        return Verdict(m.NEWER, version=ver, installed=installed)
    base = _base(label, db_head)
    if base is None:
        return Verdict(m.NOT_BACKUP, version=ver)
    step, rev = base
    code_step, code_rev = code_base()
    if step > code_step:
        return Verdict(m.SCHEMA_NEWER, version=ver)
    if step == code_step and rev != code_rev:
        return Verdict(m.BUILD_COPY, version=ver)
    if step < migrate.BASE:                    # не база 5.x
        return Verdict(m.NOT_BACKUP, version=ver)
    gen = label.get("awg_gen")
    if isinstance(gen, int) and not isinstance(gen, bool) and gen and generation() and gen != generation():
        return Verdict(m.COPY_GENERATION, version=ver)
    if chat and not _own(copy_admins, here_admins):
        return Verdict(m.OTHER_ADMIN, version=ver)
    return Verdict(version=ver)


def _own(copy_admins: Callable[[], Sequence[str] | None], here_admins: Callable[[], Sequence[str]]) -> bool:
    theirs = copy_admins()
    if not theirs:
        return True
    return bool(set(theirs) & set(here_admins()))


__all__ = ["Verdict", "code_base", "decide"]
