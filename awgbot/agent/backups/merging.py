"""merging.py — сторона копий у слияния восстанавливаемой копии вне процесса агента.

Вход восстановления агента (`agent/restore.py`) получает копию, которую модуль приготовил к запуску
(`_restore._prepare`: под одноразовым ключом, ключ — в файле плана рядом), и делает с ней здесь всё, что
знает только модуль копий: расшифровка ключом плана, правило приёма (из терминала сценария — без сверки
администратора), база копии в схеме кода («копия′»), план заново по ключам линков из файла плана и сверка с
планом вопроса (`signature`: что человек видел, то и исполняется), судьба каждого слота для шагов владельцев,
итог слияния (`model.RestoreMerge`) и раскладка выхода: файлы агента — рядом с живыми под `SUFFIX`, файлы
службы хоста — архивом, итог — его последним членом.

Отказ — `Refused` с кодом по месту (`model.RestoreCode`): его кладёт в маркер отказа сценарий.
"""
from __future__ import annotations

import io
import json
import os
import tarfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Final, Mapping, Sequence

from nacl.exceptions import CryptoError

from awgbot.agent.backups import _accept, _crypto, _label, plan as _plan
from awgbot.agent.backups._archive import AGENT_PART, DB_NAME, UI_NAME
from awgbot.agent.backups._plantypes import Plan
from awgbot.agent.backups._restore import PLAN, PLAN_KEY, _unb64
from awgbot.agent.backups.model import NEWER, NOT_BACKUP, RestoreCode
from awgbot.agent.backups.starts import UI
from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.merging import Fate, Merging
from awgbot.agent.kernel.wholedb import Ro

SUFFIX: Final = ".restore-new"             # файл агента после слияния — рядом с живым, на место его ставит сценарий
MERGE: Final = "restore-merge.json"        # итог слияния — последний член архива выхода
COPY_DB: Final = "copy.db"                 # копия′ во временном каталоге входа
DISPLAY: Final = "bot/display.yaml"        # файл части бота, который едет из копии (токен бота — никогда)
PLAN_MAX: Final = 1 << 20                  # байт файла плана: как у службы хоста, которая его приняла
# байт файла архива копии, кроме базы: предел службы хоста на файл, который она читает целиком, — больше
# файлов в копию не кладёт выгрузка, и раскладка их не передала бы
MEMBER_MAX: Final = 1 << 20


class Refused(Exception):
    """Слияние не начато или не сложилось: `code` — причина по месту (`RestoreCode`), `detail` — строка системы."""

    def __init__(self, code: RestoreCode, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code: Final[RestoreCode] = code
        self.detail: Final = detail


@dataclass(frozen=True)
class Opened:
    """Принятая копия: план, по которому идёт слияние (сверенный с планом вопроса), копия′ и файлы архива копии
    под их именами (без базы)."""
    plan: Plan
    copy_db: Path
    files: Mapping[str, bytes]


def plan_doc(raw: bytes) -> dict[str, Any]:
    """Содержимое файла плана подготовленной копии; больше предела или не JSON-объект — отказ `plan`."""
    if len(raw) > PLAN_MAX:
        raise Refused("plan", "size")
    try:
        got = json.loads(raw.decode("utf-8"))
    except ValueError as e:
        raise Refused("plan", type(e).__name__) from None
    if not isinstance(got, dict):
        raise Refused("plan", "not an object")
    return got


def _members(plain: bytes) -> dict[str, bytes]:
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:*") as tar:
            out: dict[str, bytes] = {}
            for info in tar.getmembers():
                if info.isfile() and info.name != DB_NAME and info.size > MEMBER_MAX:
                    raise Refused("unpack", "member size")
                f = tar.extractfile(info) if info.isfile() else None
                if f is not None:
                    out[info.name] = f.read()
            return out
    except (tarfile.TarError, OSError, EOFError) as e:
        raise Refused("unpack", type(e).__name__) from None


def _copy_db(db: bytes, folder: Path, schema: Sequence[str]) -> Path:
    """База копии во временном каталоге, доведённая шагами схемы кода."""
    path = folder / COPY_DB
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(db)
    kernel = Kernel(path)
    try:
        migrate.run(kernel, schema=tuple(schema))
        kernel.conn().execute("PRAGMA journal_mode = DELETE")
    except Exception as e:                             # noqa: BLE001 — база копии не доводится: плана нет
        raise Refused("plan", type(e).__name__) from None
    finally:
        kernel.close()
    return path


def open(raw: bytes, doc: Mapping[str, Any], *, folder: Path, live_db: Path, installed: str,
         generation: Callable[[], int], now: datetime, schema: Sequence[str]) -> Opened:
    """Копия под ключом файла плана `doc` → принятая копия. `folder` — временный каталог входа (там копия′);
    `live_db` — живая база (читается только на чтение); `installed`, `generation` — установленный выпуск и поколение
    AmneziaWG — правилу приёма. План заново — по ключам линков из файла плана; разошёлся с планом вопроса — отказ
    `merge`, ничего не создано сверх временного каталога."""
    key = _unb64(doc.get(PLAN_KEY))
    if key is None:
        raise Refused("decrypt", "no key")
    try:
        plain = _crypto.unseal(raw, key)
    except (CryptoError, _crypto.NotCopy) as e:
        raise Refused("decrypt", type(e).__name__) from None
    files = _members(plain)
    label = _label.read(plain)
    if label is None:
        raise Refused("not_backup")
    db = files.pop(DB_NAME, None)
    verdict = _accept.decide(label, db_head=_label.head(db), installed=installed, generation=generation, chat=False)
    if not verdict.ok:
        raise Refused("newer" if verdict.why == NEWER else "not_backup" if verdict.why == NOT_BACKUP else "label",
                      verdict.why)
    if db is None:
        raise Refused("unpack", "no database")
    copy_db = _copy_db(db, folder, schema)
    asked = Plan.from_dict(dict(doc))
    try:
        again = _plan.plan(label, str(copy_db), str(live_db), pubs=asked.pubs, now=now)
    except Exception as e:                             # noqa: BLE001 — план не строится
        raise Refused("plan", type(e).__name__) from None
    if again.signature() != asked.signature():
        raise Refused("merge", "plan changed")
    again.pubs = asked.pubs
    return Opened(plan=again, copy_db=copy_db, files=files)


def fates(p: Plan) -> dict[int, Fate]:
    """Судьба каждого слота плана: текущие — `live` (добавленные после копии — `added`), встающие из копии —
    `copy`, снятые после копии — `gone`."""
    offered = set(p.offer_slots())
    out: dict[int, Fate] = {n: ("live" if n in offered else "added") for n in p.current_slots()}
    out.update({n: "copy" for n in p.copy_slots()})
    out.update({n: "gone" for n in p.removed_slots()})
    return out


def context(opened: Opened, other: Ro | None, copy: Ro) -> Merging:
    """Контекст шагов владельцев: `other` — вторая база (на той же линии — копия′, на другой — живая, не
    читается — `None`), `copy` — копия′ (опись её слотов для `replaced`)."""
    p = opened.plan
    got = fates(p)
    replaced = _plan.slot_devices(copy, [n for n, f in got.items() if f in ("live", "added")])
    return Merging(same=p.same_line, other=other, fates=got, replaced=replaced, created_at=p.created_at,
                   copy=dict(opened.files), copy_db=copy)


def own_files(m: Merging) -> bytes | None:
    """Файлы, которые сливает сам модуль копий: часть бота из копии (`DISPLAY`; токен бота — текущий) — в
    раскладку на любой линии; ответ — следы интерфейса копии (`restore-ui.json`) на другой линии; на той же
    основа — живая, и живые следы остаются (`None`, как и когда их в копии нет)."""
    if DISPLAY in m.copy:
        m.put(DISPLAY, m.copy[DISPLAY])
    return None if m.same else m.copy.get(UI_NAME)


def outcome(p: Plan, m: Merging, blocked: Sequence[str], *, provision: bool = False,
            windows: Sequence[str] = ()) -> dict[str, Any]:
    """Итог слияния — форма `model.RestoreMerge`; запись `lost` несёт ещё номер профиля (`profile_id`)."""
    return {"line": p.line, "empty": bool(p.empty), "created_at": p.created_at,
            "slots": [asdict(s) for s in p.slots],
            "lost": [{"device": x.device, "profile": x.profile, "profile_id": x.profile_id, "address": x.address}
                     for x in m.lost],
            "expired": int(p.expired_now), "blocked": [str(a) for a in blocked], "provision": bool(provision),
            "windows": [str(w) for w in windows]}


def layout(m: Merging, merge: Mapping[str, Any]) -> tuple[dict[str, bytes], bytes]:
    """Раскладка выхода: файлы части агента (имя в каталоге частей → байты) и архив файлов службы хоста, где
    последний член — итог слияния (`MERGE`)."""
    agent = {name: data for name, data in m.files.items() if name.startswith(AGENT_PART)}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
        for name in sorted(n for n in m.files if n not in agent):
            add(name, m.files[name])
        add(MERGE, json.dumps(merge, ensure_ascii=False).encode("utf-8"))
    return agent, buf.getvalue()


__all__ = ["COPY_DB", "DISPLAY", "MEMBER_MAX", "MERGE", "Opened", "PLAN_MAX", "PLAN", "Refused", "SUFFIX", "UI", "context", "fates", "layout", "open",
           "outcome", "own_files", "plan_doc"]
