"""
_accept.py — копии (см. __init__): правило приёма присланной копии.

Какая база в копии, говорит сама база: номер шага схемы и редакция шага в
заголовке `state/bot.db` (`PRAGMA user_version`, `PRAGMA application_id`).
Метка схемы 3 повторяет их полями `db_step`/`db_rev` — для того, кто держит
только метку. Метка схемы 2 (выпуски 4.x) этих полей не несёт: копия ниже
линии совместимости снята выпуском 4.x, а у баз 4.x номер шага 0; копия выше
линии (сборки до метки схемы 3) шага не называет — она идёт по версии, как
шла.

Исходы по базе копии:
- шагов не проходила, метка 2, версия не ниже `BACKUP_FLOOR` — годится через
  шаг схемы (`step1`): база проходит тот же шаг, что при обновлении (`legacy42`,
  во временном каталоге), и дальше восстанавливается как копия своей версии;
- шагов не проходила, версия ниже `BACKUP_FLOOR` — `too_old` с этой линией;
- шаг и редакция кода — версия ниже линии совместимости `too_old`, иначе
  годится (та же версия — на месте, другая — переход на выпуск копии); у
  метки 2 с версией от `BACKUP_FLOOR` до линии это копия 4.x, чью базу шаг уже
  перевёл, — годится с тем же признаком `step1`: план и слияние идут по
  переведённой базе;
- шаг кода, редакция другая — `build_copy`: копия промежуточной сборки (на
  ней шаг дописывался), её база этой версии не подходит;
- шаг новее кода — `schema_newer`; между нулём и шагом кода — `schema_older`.
Копия шлюза прежних выпусков и другое поколение AmneziaWG — как прежде.

Из чата — ещё и администратор. Копия своя, если номер администратора в её
окружении — здешний (так сверялось всегда: что принималось, принимается), или
если её администратор — участник с ролью `admin` и привязкой Telegram — тот же
человек, что здесь: общая привязка Telegram у администратора копии и у
здешнего. У копии 4.x участников нет — только окружение. Из терминала чужую
копию восстановить можно.

Фраза и ключ копий сюда не приходят: правило видит метку, заголовок базы и
номера Telegram администраторов.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Final, Mapping, Sequence

from awgbot.agent.backups import model as m
from awgbot.agent.kernel import migrate
from awgbot.common import compat

SCHEMA: Final = 3                          # метка с полями базы: db_step, db_rev
SCHEMA_42: Final = 2                       # метка выпусков 4.x (и сборок до схемы 3)
_SQLITE: Final = b"SQLite format 3\x00"


@dataclass(frozen=True)
class Verdict:
    """Исход правила. `why` — код отказа (`model`), пусто — копия годится;
    `step1` — копия 4.x через шаг схемы (база шагов не проходила или уже
    переведена шагом): признак стоит и тогда, когда копию отверг следующий
    сторож (поколение, администратор); `version` — версия копии из метки;
    `floor` — линия, по которой отказано `too_old`, когда это не линия
    совместимости (копия 4.x ниже `BACKUP_FLOOR`)."""
    why: str = ""
    step1: bool = False
    version: str = ""
    floor: str = ""

    @property
    def ok(self) -> bool:
        return not self.why


def code_base() -> tuple[int, int]:
    """(номер шага схемы, редакция последнего шага) — к чему код приводит базу."""
    return len(migrate.STEPS), (migrate.STEPS[-1].rev if migrate.STEPS else 0)


def head(raw: bytes | None) -> tuple[int, int] | None:
    """(номер шага, редакция) из заголовка файла базы SQLite — без открытия базы;
    не база (или её нет) — `None`."""
    if raw is None or len(raw) < 100 or not raw.startswith(_SQLITE):
        return None
    return int.from_bytes(raw[60:64], "big", signed=True), int.from_bytes(raw[68:72], "big", signed=True)


def _base(label: Mapping[str, Any], got: tuple[int, int] | None, version: str) -> tuple[int, int] | None:
    """База копии: заголовок; без него — поля метки 3; у метки 2 ниже линии
    совместимости — база 4.x (шаг 0); иначе не узнать — `None`."""
    if got is not None:
        return got
    if label.get("schema") == SCHEMA:
        step, rev = label.get("db_step"), label.get("db_rev")
        if type(step) is int and type(rev) is int:
            return step, rev
        return None
    return (0, 0) if compat.below_floor(version) else None


def decide(label: Mapping[str, Any] | None, *, db_head: tuple[int, int] | None = None,
           generation: Callable[[], int], chat: bool = False, env_admin: str = "",
           admin_here: Callable[[], str], copy_admins: Callable[[], Sequence[str] | None] = lambda: None,
           here_admins: Callable[[], Sequence[str]] = lambda: ()) -> Verdict:
    """Годится ли копия. `db_head` — заголовок её базы (`head`); `generation` —
    поколение AmneziaWG поставки; `env_admin` — номер администратора из
    окружения копии, `admin_here` — здешний; `copy_admins` / `here_admins` —
    привязки Telegram администратора в базе копии (`None` — участников в ней
    нет) и здесь. Всё, что дорого узнать, спрашивается только когда нужно."""
    if not label:
        return Verdict(m.NOT_BACKUP)
    if str(label.get("role") or "") == "gw":
        return Verdict(m.GW_COPY)
    ver = str(label.get("version") or "")
    schema = label.get("schema")
    if schema not in (SCHEMA_42, SCHEMA):
        # метка прежних схем — копия старше нижней границы копий: отказ называет её, а не линию
        # совместимости (копии между ними принимаются через шаг схемы)
        return Verdict(m.TOO_OLD, version=ver, floor=compat.BACKUP_FLOOR)
    base = _base(label, db_head, ver)
    step1 = False
    if base is None:
        # метка 2 в линии совместимости без базы под рукой — по версии, как прежде
        if schema == SCHEMA:                   # метка 3 без полей базы — не наша метка
            return Verdict(m.NOT_BACKUP, version=ver)
    else:
        step, rev = base
        code_step, code_rev = code_base()
        if step == 0:
            if schema == SCHEMA:               # метка 3 над базой без шагов: метка и база не сходятся
                return Verdict(m.NOT_BACKUP, version=ver)
            if compat.below_floor(ver, compat.BACKUP_FLOOR):
                return Verdict(m.TOO_OLD, version=ver, floor=compat.BACKUP_FLOOR)
            step1 = True
        elif step == code_step:
            if rev != code_rev:
                return Verdict(m.BUILD_COPY, version=ver)
            if compat.below_floor(ver):
                # копия 4.x, чью базу шаг уже перевёл во временном каталоге: метка та же, база — кода
                if schema != SCHEMA_42:
                    return Verdict(m.TOO_OLD, version=ver)
                if compat.below_floor(ver, compat.BACKUP_FLOOR):
                    return Verdict(m.TOO_OLD, version=ver, floor=compat.BACKUP_FLOOR)
                step1 = True
        elif step > code_step:
            return Verdict(m.SCHEMA_NEWER, version=ver)
        elif step > 0:
            return Verdict(m.SCHEMA_OLDER, version=ver)
        else:                                  # отрицательный номер шага — не база этого продукта
            return Verdict(m.NOT_BACKUP, version=ver)
    gen = label.get("awg_gen")
    if isinstance(gen, int) and gen and generation() and gen != generation():
        return Verdict(m.COPY_GENERATION, step1=step1, version=ver)
    if chat and not _own(env_admin, admin_here, copy_admins, here_admins):
        return Verdict(m.OTHER_ADMIN, step1=step1, version=ver)
    return Verdict(step1=step1, version=ver)


def _own(env_admin: str, admin_here: Callable[[], str], copy_admins: Callable[[], Sequence[str] | None],
         here_admins: Callable[[], Sequence[str]]) -> bool:
    """Своя ли копия: номер окружения копии пуст или здешний — как сверялось
    всегда; иначе — общая привязка Telegram администраторов копии и здешнего."""
    if not env_admin or str(env_admin) == str(admin_here()):
        return True
    theirs = copy_admins()
    if not theirs:
        return False
    return bool(set(theirs) & set(here_admins()))
