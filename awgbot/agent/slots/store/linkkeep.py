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

`FORM` — номер формы связи: вид записи, конфига линка и выведения ключа канала. Выпуск, меняющий что-то из этого,
поднимает номер и несёт перевод вниз (сторож — отпечаток `fingerprint` в тестах); номер снимка и скрипта разошлись
— `awg-bot rollback` отказывает до подмены кода.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Final, Mapping

from awgbot.agent.configs.model import SELF_HOST, SERVER_HOST
from awgbot.agent.kernel import conf, wholedb
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.slots.model import CHANNEL_PORT

FORM: Final = 1
ROW: Final = ("link_if", "link_port", "link_cidr")
SETTINGS: Final = (CHANNEL_PORT, SERVER_HOST, SELF_HOST)
_T: Final = ("gateways",)
_MISS: Final = object()


def _rows(db: wholedb.Ro) -> dict[str, dict[str, object]]:
    return {str(r[0]): dict(zip(ROW, tuple(r)[1:])) for r in db.rows(_T, f"SELECT id, {', '.join(ROW)} FROM gateways")}


def _raw(files: conf.Files, decl: conf.Declared[object]) -> object:
    """Значение ключа, как оно записано в файле части; ключа нет — `_MISS` (действует умолчание)."""
    return files.files().get(decl.file, {}).get(decl.key, _MISS)


def _files(etc: str | Path, *, read_only: bool) -> conf.Files:
    files = conf.Files(etc, read_only=read_only)
    files.declare(SETTINGS)
    return files


def _map(raw: object) -> Mapping[str, object]:
    return raw if isinstance(raw, dict) else {}


def take(db: str | Path, etc: str | Path) -> dict[str, object]:
    """Запись связи нынешней базы и настроек (до подмены кода)."""
    with wholedb.open_ro(db) as ro:
        rows, keys = _rows(ro), ro.kept()
    files = _files(etc, read_only=True)
    settings = {d.key: (None if (v := _raw(files, d)) is _MISS else v) for d in SETTINGS}
    return {"form": FORM, "rows": rows, "state": keys, "conf": settings}


def put(db: str | Path, etc: str | Path, rec: Mapping[str, object]) -> list[str]:
    """Запись связи — в возвращённую базу и настройки (после их возврата). Ответ — что не легло (слова для
    предупреждения); пусто — легло всё. Строки слотов и ключи — одной транзакцией: занятое значение (порт линка
    у слота, которого нынче нет) — ни одной строки и ни одного ключа."""
    missed: list[str] = []
    got_rows = _map(rec.get("rows"))
    got_state = {str(t): {str(k): str(v) for k, v in _map(vals).items()} for t, vals in _map(rec.get("state")).items()}
    try:
        with wholedb.open_rw(db) as rw:
            both = sorted(int(n) for n in _rows(rw.read) if n in got_rows)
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
        missed.append(f"линки и записи слотов ({type(e).__name__})")
    files = _files(etc, read_only=False)
    want = _map(rec.get("conf"))
    for decl in SETTINGS:
        value = want.get(decl.key, _MISS)
        if value is _MISS:
            continue
        try:
            if value is None:
                files.drop(decl)
            elif _raw(files, decl) != value:
                files.put(decl, value)
        except (OSError, ValueError, TypeError) as e:
            missed.append(f"{decl.key} ({type(e).__name__})")
    return missed


def after(db: str | Path, links: list[str]) -> list[str]:
    """Слоты нынешней базы по именам их линков (`links` — линки без двойника в снимке: шлюзы, подключённые после
    обновления) — «слот N»; слота нет (линк заявки до кода) — пропуск."""
    try:
        with wholedb.open_ro(db) as ro:
            nums = {str(r[0]): int(r[1]) for r in ro.rows(_T, "SELECT link_if, id FROM gateways")}
    except DbFileError:
        nums = {}
    return [f"слот {nums[link]}" for link in links if link in nums]


def main(argv: list[str]) -> int:
    """`python -m awgbot.agent.slots.store.linkkeep take|put|after|form …` — вход скрипта возврата (prevlink.sh)."""
    import sys
    verb = argv[0] if argv else ""
    if verb == "form":
        print(FORM)
        return 0
    if verb == "take" and len(argv) == 3:
        print(json.dumps(take(argv[1], argv[2]), ensure_ascii=False, sort_keys=True))
        return 0
    if verb == "put" and len(argv) == 4:
        missed = put(argv[1], argv[2], json.loads(argv[3]))
        print("; ".join(missed))
        return 0
    if verb == "after" and len(argv) >= 2:
        print("\n".join(after(argv[1], argv[2:])))
        return 0
    print("usage: linkkeep take DB ETC | put DB ETC JSON | after DB LINK… | form", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
