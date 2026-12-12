"""linkkeep.py — связь сервера со шлюзами, которую возврат на прежнюю версию не трогает.

Возврат со снимком данных (`awg-bot rollback`, сторож, откат набора, ловушка второй половины) кладёт базу и
настройки на момент обновления. Связь со шлюзами при этом остаётся нынешней — на обеих сторонах: конфиги линков и
выданные стороны скрипт не возвращает (`install/lib/prevlink.sh`), а запись о связи в базе и настройках переносится
сюда — иначе прежняя версия знала бы порт линка, порт канала, адрес сервера и идущую смену ключей, каких у шлюза уже
нет, и шлюз остался бы без управления:

- строки слотов (`gateways`): `link_if`, `link_port`, `link_cidr` — у слотов, которые есть в обеих базах;
- ключи состояния `rollback = "current"` реестра владения (порт канала и его смена, идущие смена ключей и
  сопряжение, порт линка, заданный руками) — у тех же слотов, без номера — всегда;
- настройки: порт канала конфигурации и адреса сервера (для шлюзов — Endpoint их стороны; для пользователей — тот же
  адрес: прежнего может уже не быть).

Слот, которого в возвращённой базе нет (подключён после снимка), возвращённая версия не знает — его называет
`after` перед словом `rollback`; слот только из снимка (снят после) — каким его знает снимок. Запись берёт `take`
нынешним кодом до подмены кода (строка `link` журнала возврата), кладёт `put` возвращённым — после возврата базы
и настроек. Секретов в записи сервера нет: ключи — только в файлах.

Базу снимка читает root (`rows`): каталог снимка закрыт для пользователя агента, от которого идут `take` и `after`
(база и настройки — агента); они получают строки слотов снимка готовыми. Снимок не прочитан — отказ, а не «слотов в
снимке нет»: иначе `after` назвал бы подключёнными после обновления все шлюзы, а `take` — оставил бы пустым `keep`
при нынешней записи, и связь легла бы смесью.

`FORM` — номер формы связи: вид записи, конфига линка и выведения ключа канала. Выпуск, меняющий что-то из этого,
поднимает номер и несёт перевод вниз (сторож — отпечаток `fingerprint` в тестах); номер снимка и скрипта разошлись
— `awg-bot rollback` отказывает до подмены кода.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Final, Mapping

from awgbot.agent.configs.model import SELF_HOST, SERVER_HOST
from awgbot.agent.kernel import conf, wholedb
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.slots.model import CHANNEL_PORT

FORM: Final = 1
ROW: Final = ("link_if", "link_port", "link_cidr")
SAME: Final = "device_id"         # слот тот же в обеих базах — тот же номер и то же устройство аплинка
SETTINGS: Final = (CHANNEL_PORT, SERVER_HOST, SELF_HOST)
_T: Final = ("gateways",)
LINKS_MISSED: Final = "линки и записи слотов"     # не легли строки и ключи: скрипт вернёт связь из снимка целиком
_MISS: Final = object()


def _rows(db: wholedb.Ro) -> dict[str, dict[str, object]]:
    return {str(r[0]): dict(zip((*ROW, SAME), tuple(r)[1:]))
            for r in db.rows(_T, f"SELECT id, {', '.join(ROW)}, {SAME} FROM gateways")}


def _same(here: Mapping[str, Mapping[str, object]], there: Mapping[str, object]) -> list[str]:
    """Номера слотов, которые есть в обеих базах с тем же устройством аплинка и тем же линком (номер снятого слота,
    занятый другим шлюзом, — не тот же слот; то же устройство, подключённое заново на номер под другим именем линка
    (имя — от базового интерфейса, а тот мог смениться переездом), — тоже: скрипт оставляет нынешним только линк, чей
    конфиг под тем же именем есть в снимке, и запись не должна лечь мимо файлов)."""
    return sorted((n for n, row in here.items()
                   if isinstance(got := there.get(n), dict) and str(got.get(SAME)) == str(row.get(SAME))
                   and str(got.get("link_if")) == str(row.get("link_if"))), key=int)


def _raw(files: conf.Files, decl: conf.Declared[object]) -> object:
    """Значение ключа, как оно записано в файле части; ключа нет — `_MISS` (действует умолчание)."""
    return files.files().get(decl.file, {}).get(decl.key, _MISS)


def _files(etc: str | Path, *, read_only: bool) -> conf.Files:
    files = conf.Files(etc, read_only=read_only)
    files.declare(SETTINGS)
    return files


def _map(raw: object) -> Mapping[str, object]:
    return raw if isinstance(raw, dict) else {}


def rows(snap: str | Path) -> dict[str, dict[str, object]]:
    """Строки слотов базы снимка (зовёт root: каталог снимка закрыт для агента). Не прочитана — `DbFileError`.

    База снимка на месте не открывается: чтение базы в режиме WAL заводит и переписывает её `-shm`, а снимок сверяется
    по sha256 своих файлов — откат счёл бы снимок повреждённым. Читается база через жёсткую ссылку и копия её `-wal`
    в скрытом подкаталоге самого снимка (`.rows-*`, root 0700 — каталог снимка): места не берёт (база до гигабайта —
    не в /tmp, где он бывает в памяти; ссылка не создалась — отказ, полной копии нет), та же ФС, `-wal`/`-shm` чтения ложатся рядом со ссылкой, а не в `db/`;
    подкаталог не входит в перечень sha256 снимка, остаток после убийства по сроку уходит вместе со снимком. Ссылка
    или не файл на месте базы или её `-wal` — отказ (не идти по ссылке, не виснуть на FIFO, не читать без журнала)."""
    src = Path(snap)
    wal = src.with_name(src.name + "-wal")
    if src.parent.name != "db":
        raise DbFileError("база снимка — не <снимок>/db/<файл>: каталогу чтения в снимке нет места")
    if src.is_symlink() or not src.is_file() or wal.is_symlink() or (wal.exists() and not wal.is_file()):
        raise DbFileError("нет файла базы")
    try:
        work = Path(tempfile.mkdtemp(prefix=".rows-", dir=src.parent.parent))
    except OSError as e:
        raise DbFileError(f"каталог чтения снимка: {e}") from e
    try:
        dst = work / src.name
        try:
            os.link(src, dst, follow_symlinks=False)         # копии нет: гигабайт в снимке после убийства не лежит
            if wal.exists():
                shutil.copyfile(wal, dst.with_name(dst.name + "-wal"), follow_symlinks=False)
        except OSError as e:
            raise DbFileError(f"база снимка: {e}") from e
        with wholedb.open_ro(dst) as ro:
            return _rows(ro)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def take(db: str | Path, etc: str | Path, snap_rows: Mapping[str, object]) -> dict[str, object]:
    """Запись связи нынешней базы и настроек (до подмены кода); `snap_rows` — строки слотов снимка (`rows`): `keep` —
    линки слотов, которые есть в обеих базах (их конфиги и стороны возврат оставляет нынешними)."""
    with wholedb.open_ro(db) as ro:
        rows_, keys = _rows(ro), ro.kept()
    keep = sorted(str(rows_[n]["link_if"]) for n in _same(rows_, snap_rows))
    files = _files(etc, read_only=True)
    # нет ключа, пустой ключ и пустая строка — одно «не задано»: откат не перепишет возвращённый файл ради `''`
    settings = {d.key: (None if (v := _raw(files, d)) is _MISS or v == "" else v) for d in SETTINGS}
    return {"form": FORM, "rows": rows_, "state": keys, "conf": settings, "keep": keep}


def put(db: str | Path, etc: str | Path, rec: Mapping[str, object]) -> list[str]:
    """Запись связи — в возвращённую базу и настройки (после их возврата). Ответ — что не легло (слова для
    предупреждения); пусто — легло всё. Строки слотов и ключи — одной транзакцией: занятое значение (порт линка
    у слота, которого нынче нет) — ни одной строки и ни одного ключа."""
    missed: list[str] = []
    got_rows = _map(rec.get("rows"))
    got_state = {str(t): {str(k): str(v) for k, v in _map(vals).items()} for t, vals in _map(rec.get("state")).items()}
    try:
        with wholedb.open_rw(db) as rw:
            both = [int(n) for n in _same(_rows(rw.read), got_rows)]
            # уникальность link_if/port/cidr: сначала временные значения, затем нынешние — обмен между слотами
            for n in both:
                rw.run(_T, "UPDATE gateways SET link_if = ?, link_port = ?, link_cidr = ? WHERE id = ?",
                       (f"~{n}", -n, f"~{n}", n))
            for n in both:
                row = _map(got_rows[str(n)])
                rw.run(_T, "UPDATE gateways SET link_if = ?, link_port = ?, link_cidr = ? WHERE id = ?",
                       (str(row["link_if"]), int(str(row["link_port"])), str(row["link_cidr"]), n))
            rw.keep_put(got_state, numbers=both)
            rw.commit()
    except (DbFileError, KeyError, ValueError) as e:
        missed.append(f"{LINKS_MISSED} ({type(e).__name__})")
    files = _files(etc, read_only=False)
    want = _map(rec.get("conf"))
    for decl in SETTINGS:
        value = want.get(decl.key, _MISS)
        if value is _MISS:
            continue
        try:
            if value is None:
                # нынче не задано: снимать только заданное — пустой ключ с комментарием в возвращённом файле
                # (или его отсутствие) уже значит то же, и правка сняла бы строку с подсказкой зря
                if _raw(files, decl) not in (_MISS, None, ""):
                    files.drop(decl)
            elif _raw(files, decl) != value:
                files.put(decl, value)
        except (OSError, ValueError, TypeError) as e:
            missed.append(f"{decl.key} ({type(e).__name__})")
    return missed


def after(db: str | Path, snap_rows: Mapping[str, object]) -> list[str]:
    """Шлюзы, подключённые после обновления, — «слот N»: слоты нынешней базы, которых в снимке нет или там на этом
    номере другое устройство (номер снятого слота занял другой шлюз); `snap_rows` — строки слотов снимка (`rows`)."""
    try:
        with wholedb.open_ro(db) as ro:
            here = _rows(ro)
    except DbFileError:
        return []
    same = set(_same(here, snap_rows))
    return [f"слот {n}" for n in sorted(here, key=int) if n not in same]


def main(argv: list[str]) -> int:
    """`python -m awgbot.agent.slots.store.linkkeep rows|take|put|after|form …` — вход скрипта возврата (prevlink.sh).
    `rows` зовёт root; снимок не прочитан — код 4 и причина в stderr."""
    import sys
    verb = argv[0] if argv else ""
    if verb == "form":
        print(FORM)
        return 0
    if verb == "rows" and len(argv) == 2:
        try:
            print(json.dumps(rows(argv[1]), ensure_ascii=False, sort_keys=True))
        except DbFileError as e:
            print(f"база снимка не прочитана: {e}", file=sys.stderr)
            return 4
        return 0
    if verb == "take" and len(argv) == 4:
        print(json.dumps(take(argv[1], argv[2], _map(json.loads(argv[3]))), ensure_ascii=False, sort_keys=True))
        return 0
    if verb == "put" and len(argv) == 4:
        missed = put(argv[1], argv[2], json.loads(argv[3]))
        print("; ".join(missed))
        return 3 if any(m.startswith(LINKS_MISSED) for m in missed) else 0
    if verb == "after" and len(argv) == 3:
        print("\n".join(after(argv[1], _map(json.loads(argv[2])))))
        return 0
    print("usage: linkkeep rows SNAP_DB | take DB ETC SNAP_ROWS | put DB ETC JSON | after DB SNAP_ROWS | form",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
