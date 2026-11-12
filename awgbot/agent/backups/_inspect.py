"""
_inspect.py — копии (см. __init__): разбор копии, присланной в чат, и план
восстановления для вопроса.

Принимается только шифрованная копия сервера AWG (распознаётся по
содержимому, не по имени): годная правилу приёма (`_accept`: база копии по её
заголовку, версия, то же поколение AmneziaWG, тот же администратор — из чата
чужую копию не восстанавливают; из терминала — можно). Версия бэкапа другая —
переход на его выпуск: выпуск есть на GitHub и sha256 совпал с digest метки,
иначе отказ. Копия выпуска 4.x перехода не требует: её база проходит шаг схемы
(`legacy42`) во временном каталоге плана — план в вопросе строится по
переведённой базе, как его построит `awg-bot restore`; отказ шага — отказ
осмотра с причиной. Ответ несёт план — тот же, что исполнит слияние в `awg-bot
restore`, со строкой версии. У шлюза этого осмотра нет: его настройки — в
бэкапе сервера AWG, копию в чате шлюза бот убирает с объяснением.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, cast

from awgbot.agent.backups import legacy42 as _legacy42
from awgbot.agent.backups import plan as _plan
from awgbot.agent.backups._crypto import enc_kwargs

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

log = logging.getLogger("awgbot.backup")

OPEN_REFUSAL = "резервная копия не зашифрована — восстанавливаются только шифрованные резервные копии (.tgz.enc)"
NOT_BACKUP = "не похоже на резервную копию сервера AWG"
RANDOM_KEY = ("это резервная копия прежних версий (шлюза или сервера), зашифрованная случайным ключом, — восстановиться "
              "из неё не получится")
TERMINAL = "sudo awg-bot restore <файл>"
TOO_BIG = f"резервная копия больше 20 МБ — из чата бот её не скачает; восстанови в терминале сервера: {TERMINAL}"
SUFFIXES = (".tgz", ".tgz.enc", ".tar.gz", ".tar.gz.enc")
UNREADABLE = "база в резервной копии не читается"
NO_PHRASE_HERE = ("резервная копия зашифрована, а ключевая фраза здесь не задана — задай её в «🔐 Шифрование» "
                  "и пришли файл снова")
WRONG_PHRASE = ("не удалось расшифровать — ключевая фраза не подходит: резервную копию, снятую "
                f"с прежней фразой, восстанови в терминале сервера: {TERMINAL}")


class _StepRefused(Exception):
    """Шаг схемы над базой копии 4.x не прошёл: причина словами — в `args[0]`."""


def recognize(name: str, blob: bytes | None, *, magic: bytes,
              read_label: Callable[[bytes], dict[str, Any] | None]) -> str:
    """Чей это бэкап: "main" | "gw" | "any" (шифрованный, роль внутри) | ""
    — не бэкап. По имени (awg-bot-backup-<роль>-…, awg-bot-gw…) или, когда
    содержимое есть, по нему: подпись шифрованного бэкапа или метка в
    архиве. Архив выпуска awg-bot.tgz и прочие файлы — не бэкап."""
    n = (name or "").lower()
    by_name = ""
    if n.endswith(SUFFIXES):
        if n.startswith("awg-bot-backup-main"):
            by_name = "main"
        elif n.startswith(("awg-bot-backup-gw", "awg-bot-gw")):
            by_name = "gw"
        elif n.startswith("awg-bot-backup"):
            by_name = "any"
    if blob is None:
        return by_name
    if blob.startswith(magic):
        return by_name or "any"
    label = read_label(blob) if blob[:2] == b"\x1f\x8b" or blob[257:262] == b"ustar" else None
    if label is not None:
        return "gw" if str(label.get("role") or "") == "gw" else "main"
    return by_name


def _member(plain: bytes, name: str) -> bytes | None:
    import io
    import tarfile
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:*") as tar:
            f = tar.extractfile(name)
            return f.read() if f else None
    except Exception:                                  # noqa: BLE001 — не архив, нет файла
        return None


def inspect(m: Backups, blob: bytes, filename: str = "") -> dict[str, Any]:
    """Расшифровать, прочитать метку, проверить сторожа и построить план.
    {ok, created_at, plan (dict), error}; файл держит вызывающий сам —
    шифрованным (prepare_restore)."""
    magic = m.p.crypt.magic()
    if not blob.startswith(magic):
        known = recognize(filename, blob, magic=magic, read_label=m.p.label.read)
        return {"ok": False, "error": OPEN_REFUSAL if known else NOT_BACKUP}
    try:
        if m.p.crypt.mode(blob) == "random":
            # случайным ключом шифровали только бэкапы прежних версий (шлюза и сервера):
            # фраза к нему не подойдёт по построению — отказ словами до расшифровки
            return {"ok": False, "error": RANDOM_KEY}
    except ValueError:
        return {"ok": False, "error": NOT_BACKUP}
    kw = enc_kwargs(m)
    if kw is None:
        return {"ok": False, "error": NO_PHRASE_HERE}
    try:
        plain = m.p.crypt.decrypt(blob, kw)
    except Exception:                              # noqa: BLE001
        return {"ok": False, "error": WRONG_PHRASE}
    label = m.p.label.read(plain)
    db = _member(plain, "state/bot.db")
    admin_copy = m.p.label.env_admin_id(_member(plain, "state/env"))
    err = m.p.label.check(label, admin_id_copy=admin_copy, chat=True, db=db)
    if err:
        log.info("бэкап отвергнут: %s", err)
        return {"ok": False, "error": err}
    label = cast(dict[str, Any], label)            # сторож метки пропускает только метку
    step = None
    if _legacy42.former(label):
        rel = _same_release(m, label)              # копия 4.x: перехода на её выпуск нет, сети не нужно
        if _legacy42.needs_step(db):
            step = _step(m, _legacy42.admin_number(admin_copy))
    else:
        cache = m.p.release.meta_cache()
        rel = m.p.release.plan(label, meta_cache=cache,     # другая версия — выпуск с GitHub (сеть)
                               installed_release=bool(m.p.label.installed_digest()))
        if rel["error"]:
            log.info("бэкап отвергнут: %s", rel["error"])
            return {"ok": False, "error": rel["error"]}
    try:
        p = restore_plan(plain, label, m.p.setup.db_file(), site=m.p.site, step=step)
    except _StepRefused as e:
        log.info("бэкап отвергнут: %s", e.args[0])
        return {"ok": False, "error": e.args[0]}
    except Exception as e:                         # noqa: BLE001 — база бэкапа не читается
        log.warning("план восстановления не построен: %s", e)
        return {"ok": False, "error": UNREADABLE}
    p.release = m.p.release.public(rel)
    return {"ok": True, "created_at": str(label.get("created_at") or ""), "plan": p.to_dict()}


def _same_release(m: Backups, label: dict[str, Any]) -> dict[str, Any]:
    """Итог перехода «та же версия» для копии 4.x — тот же вид, что у плана
    выпуска: строки версии в вопросе нет, выпуск не качается."""
    ver = str(label.get("version") or "")
    return {"kind": m.p.release.same(), "tag": f"v{ver}" if ver and not ver.startswith("v") else ver,
            "version": ver, "from": "", "digest": str(label.get("digest") or ""), "withdrawn": "",
            "release": None, "error": ""}


def _step(m: Backups, admin_id: int) -> Callable[[str], None]:
    """Шаг схемы над базой копии 4.x в каталоге плана; отказ — `_StepRefused` словами."""
    def run(copy_dir: str) -> None:
        log.info("резервная копия 4.x: база копии переводится шагом схемы во временном каталоге плана")
        facts = _legacy42.migrate_copy(copy_dir, admin_id=admin_id, schema=m.p.setup.schema())
        if not facts.ok:
            raise _StepRefused(m.p.label.step_refused(facts.why, facts.detail, facts.keys))
    return run


def restore_plan(plain: bytes, label: dict[str, Any], cur_db: str | None = None, *,
                 site: _plan.Site | None = None, step: Callable[[str], None] | None = None) -> _plan.Plan:
    """План по базе бэкапа (во временный каталог) и текущей базе. `step` — шаг
    схемы над распакованной копией (копия 4.x) до плана; каталог убирается на
    любом выходе."""
    import io
    import os
    import tarfile
    import tempfile
    with tempfile.TemporaryDirectory(prefix="awg-restore-plan-") as d:
        state = os.path.join(d, "state")
        os.makedirs(os.path.join(state, "conf"))
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:*") as tar:
            for name in ("state/bot.db", "state/conf/app.yaml"):
                f = None
                try:
                    f = tar.extractfile(name)
                except KeyError:
                    pass
                if f is not None:
                    with open(os.path.join(d, name), "wb") as out:
                        out.write(f.read())
        if not os.path.exists(os.path.join(state, "bot.db")):
            raise ValueError("в резервной копии нет базы")
        if step is not None:
            step(d)
        return _plan.plan_for_dir(label, d, cur_db=cur_db, site=site)
