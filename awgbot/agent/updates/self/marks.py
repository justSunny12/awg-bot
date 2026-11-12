"""marks.py — метки установки в каталоге данных, которыми процесс говорит с
`awg-bot.sh` (обе роли).

- `installed-digest` — «<версия> <sha256>» архива, совпавшего с ассетом выпуска
  той же версии на GitHub: кладут установщик одной командой и ручной `awg-bot
  update`. Процесс на старте переносит его в `update_installed_digest` (метка
  резервной копии берёт оттуда digest выпуска) и удаляет. Файл другой версии —
  не наш (обновление прервалось до старта, откат): удаляется, база не трогается.
- `update-guard` — сторож обновления взведён (пишет `awg-bot.sh` до старта
  новой службы); `update-ok` — отметка жизни «<версия> <время>», её пишет
  новый процесс, когда вышел на связь: сервер AWG — после первого ответа
  Telegram на getUpdates, шлюз — после него же или первого подписанного
  слова сервера AWG в сессии канала. Раньше — нельзя: старт процесса ещё не
  значит, что он работает. Сторожа нет — отметка не нужна и не пишется.
  Поставив отметку, процесс сразу зовёт фиксацию (`awg-bot __update_guard
  --alive` — её запускает служба хоста вне его группы процессов): живой код не
  ждёт окна сторожа.
- `update-rolled-back` — метка отката сторожем (JSON: version, prev, at и
  minutes — окно сторожа, за которое новая версия не вышла на связь; меток
  прежних установщиков без него — окно из своих настроек, rolled_minutes):
  её читает прежний процесс на старте. Сервер снимает свой шаг набора, дописывает
  в метку `taken` и версию для текста и говорит администратору; метка уходит
  только после доставки, а не доставленное повторяет такт набора — недоступный
  Telegram и есть главная причина такого отката. Шлюз забирает её сразу
  (pop_rolled_mark) и отвечает серверу `rolled_back`.
- `update-first-failed` — установщик отказал в первой половине до остановки
  службы (пишет `awg-bot.sh`, снимает следующий установщик): процесс на
  старте снимает по ней отметку ожидания итога без итога «не обновился» —
  неудачу ступени уже назвал процесс, который её ждал.
- `update_installed_digest_prev` — digest прежних версий, до трёх строк
  «<версия> <sha256>», свежая первой: новая версия при первом старте
  переписывает `update_installed_digest`, и без копии прежняя после отката
  (сторожем или откатом набора через цепочку ступеней) осталась бы без
  digest (резервные копии без ссылки на выпуск). Старт с другой версией, чем в
  базе, откладывает прежнее значение; есть отложенное этой версии — откат: оно
  возвращается.

Каталог — каталог базы (как у прочих меток старта). Имена файлов и форма
записей — прежние: их читает и код прежней версии после отката.

Файлы, настройки, часы и служба хоста — портом (`_markhost`). Прежний путь отдаёт
этот же модуль: функции зовут друг друга по имени модуля, и подмены его атрибутов
доходят до тела. Отметка жизни — одна на процесс, как бы ни собирались модули.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any, Optional

from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.self._markhost import StateDb, host

log = logging.getLogger("awgbot.selfupdate")

INSTALLED_DIGEST_FILE = "installed-digest"
UPDATE_GUARD_FILE = "update-guard"
UPDATE_OK_FILE = "update-ok"
RUNNING_FILE = "update-running"      # pid awg-bot.sh под замком установки (update, откат, сторож)
ROLLED_MARK_FILE = "update-rolled-back"
FIRST_FAILED_FILE = "update-first-failed"   # установщик отказал до остановки службы (awg-bot.sh, update_first_exit)

DIGEST_KEY = "update_installed_digest"
DIGEST_PREV_KEY = "update_installed_digest_prev"

_HEX = re.compile(r"[0-9a-f]{64}")
DIGEST_PREV_MAX = 3                  # цепочка ступеней одного хода — не длиннее

# отметка жизни — одна на процесс: решается на первом признаке
_alive_lock = threading.Lock()
_alive_done = False


def _data_dir(data_dir: Optional[str]) -> str:
    return data_dir or os.path.dirname(host().conf.db_path())


def data_path(name: str, data_dir: Optional[str] = None) -> str:
    """Путь метки в каталоге данных."""
    return os.path.join(_data_dir(data_dir), name)


def guard_armed(data_dir: Optional[str] = None) -> bool:
    """Сторож обновления взведён: новый процесс ещё не отметился."""
    return host().files.exists(data_path(UPDATE_GUARD_FILE, data_dir))


GUARD_MINUTES_KEY = "updates.guard_minutes"
GUARD_MINUTES_DEFAULT = 10
GUARD_MINUTES_RANGE = (2, 60)
_DIGITS = re.compile(r"\d{1,3}")


def guard_minutes() -> int:
    """Окно сторожа обновления, минут — то же правило, что у awg-bot.sh
    (update_guard_window): целое 2…60, иначе умолчание. Взводит и решает
    сторожа скрипт — он и пишет строку о негодном значении; здесь окно нужно
    текстам о сроке и ожиданию шлюзом снятия сторожа."""
    v = host().conf.setting(GUARD_MINUTES_KEY)
    if isinstance(v, str) and _DIGITS.fullmatch(v.strip()):
        v = int(v.strip())
    lo, hi = GUARD_MINUTES_RANGE
    if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
        return v
    return GUARD_MINUTES_DEFAULT


def rolled_minutes(mark: dict[str, Any]) -> Optional[int]:
    """Окно сторожа из метки отката — то, по которому решал установщик; поля нет
    (метку писал прежний установщик) или оно не по правилу окна — None: текст
    назовёт окно из своих настроек, как прежде."""
    v = mark.get("minutes")
    lo, hi = GUARD_MINUTES_RANGE
    if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
        return v
    return None


def rolled_mark(data_dir: Optional[str] = None) -> dict[str, Any]:
    """Метка отката сторожем — прочитать, не убирая; нет или не читается — пусто."""
    return host().files.read_dict(data_path(ROLLED_MARK_FILE, data_dir))


def rolled_mark_take(mark: dict[str, Any], tag: str, data_dir: Optional[str] = None) -> bool:
    """Ход набора по метке разобран: в метку — `taken` и версия для уведомления
    (`tag`). Повтор уведомления (Telegram не ответил) хода больше не трогает и
    шлёт тот же текст. False — не записано: тогда метку убирает вызывающий, как
    прежде, — второй разбор хода хуже потерянного уведомления."""
    try:
        host().files.write_json(data_path(ROLLED_MARK_FILE, data_dir), {**mark, "taken": True, "tag": str(tag or "")})
    except OSError as e:
        log.warning("метка отката сторожем не дописана: %s", e)
        return False
    return True


def drop_rolled_mark(at: str, data_dir: Optional[str] = None) -> None:
    """Уведомление об откате доставлено — метку прочь. Только ту же (`at`):
    метку следующего отката, легшую за время доставки, не трогаем."""
    path = data_path(ROLLED_MARK_FILE, data_dir)
    if str(rolled_mark(data_dir).get("at") or "") != str(at or ""):
        return
    try:
        host().files.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("метка отката сторожем не убрана: %s", e)


def rolled_pending(data_dir: Optional[str] = None) -> bool:
    """Метка отката сторожем ждёт доставки уведомления. Битая (не читается) —
    не ждёт: разобрать её некому, а такт набора звал бы разбор каждый раз."""
    return bool(rolled_mark(data_dir))


def pop_rolled_mark(data_dir: Optional[str] = None) -> dict[str, Any]:
    """Метка отката сторожем — прочитать и убрать; нет или не читается — пусто
    (шлюз: исход идёт серверу ответом канала, который хранится до доставки)."""
    files = host().files
    path = data_path(ROLLED_MARK_FILE, data_dir)
    try:
        mark = files.load(path)
    except (OSError, ValueError):
        return {}                          # битую метку не трогаем — как и прежде
    try:
        files.remove(path)
    except OSError:
        pass
    return mark if isinstance(mark, dict) else {}


def first_failed_take(data_dir: Optional[str] = None) -> Optional[str]:
    """Метка отказа первой половины установщика до остановки службы — прочитать и
    убрать. Строка — версия, на которую он шёл (пусто — не узнана); метки нет —
    None. Метку пишет только установщик, взявший замок, и снимает следующий: она
    всегда о последнем установщике, а отметка ожидания итога, записанная до его
    запуска, — о нём же."""
    files = host().files
    path = data_path(FIRST_FAILED_FILE, data_dir)
    if not files.exists(path):
        return None
    try:
        ver = (files.read_text(path).split() or [""])[0][:32]
    except OSError:
        ver = ""
    try:
        files.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("метка отказа установщика не убрана: %s", e)
    return ver


def revert_check() -> int:
    """`awg-bot __update_revert --check` у службы хоста: 0 — есть на что
    откатиться, 2 — нет. Не узнать (служба хоста не ответила, установщик
    отказал) — тоже 2: откат на месте без уверенности не начинают, понижение
    идёт с GitHub; причина — в журнале."""
    try:
        return 0 if host().core.revert_ready() else 2
    except UpdateError as e:
        log.warning("проверка отката не удалась — считаю, что откатиться не на что: %s", e)
        return 2


def _shift_digest(db: StateDb) -> None:
    """Старт другой версией, чем у digest в базе: прежний — в отложенный, а
    если отложенный как раз этой версии (откат) — он возвращается."""
    installed = host().conf.installed()
    cur = db.get_state(DIGEST_KEY) or ""
    if cur.partition(" ")[0] == installed:
        return
    kept = [x.strip() for x in (db.get_state(DIGEST_PREV_KEY) or "").splitlines() if x.strip()]
    back = next((x for x in kept if x.partition(" ")[0] == installed), "")
    if not cur and not back:
        return
    kept = [x for x in kept if x != back]
    if cur:
        kept = [cur] + [x for x in kept if x.partition(" ")[0] != cur.partition(" ")[0]]
    if back:
        db.set_state(DIGEST_KEY, back)
        log.info("digest выпуска v%s возвращён после отката", installed)
    db.set_state(DIGEST_PREV_KEY, "\n".join(kept[:DIGEST_PREV_MAX]))


def adopt_release_digest(db: StateDb, version: str, sha256: Optional[str]) -> bool:
    """Digest установки пуст, а установленная версия — опубликованный выпуск с
    таким ассетом: записать его. Непустой digest не трогается (его дал архив
    при установке). True — записан."""
    sha = str(sha256 or "").lower()
    if not _HEX.fullmatch(sha):
        return False
    cur = db.get_state(DIGEST_KEY) or ""
    if cur.partition(" ")[0] == version and _HEX.search(cur):
        return False
    db.set_state(DIGEST_KEY, f"{version} {sha}")
    log.info("установка — выпуск v%s: digest ассета взят из списка выпусков", version)
    return True


def adopt_installed_digest(db: StateDb, data_dir: Optional[str] = None) -> bool:
    """Перенести `installed-digest` в `update_installed_digest` и удалить файл;
    перед этим — отложить или вернуть digest прежней версии (_shift_digest).
    True — перенесён (версия файла — установленная, sha256 читается)."""
    _shift_digest(db)
    files = host().files
    path = os.path.join(_data_dir(data_dir), INSTALLED_DIGEST_FILE)
    try:
        raw = files.read_text(path).strip()
    except FileNotFoundError:
        return False
    except OSError as e:
        log.warning("installed-digest не прочитан: %s", e)
        return False
    ver, _, hexd = raw.partition(" ")
    hexd = hexd.strip().lower()
    ours = ver == host().conf.installed() and bool(_HEX.fullmatch(hexd))
    if ours:
        db.set_state(DIGEST_KEY, f"{ver} {hexd}")
        log.info("установка из выпуска v%s: digest известен", ver)
    else:
        log.info("installed-digest не этой установки (%s) — снят", ver or "пусто")
    try:
        files.remove(path)
    except OSError as e:
        log.warning("installed-digest не удалён: %s", e)
    return ours


def mark_alive(reason: str, data_dir: Optional[str] = None) -> bool:
    """Отметка жизни для сторожа обновления — один раз на процесс, на первом
    признаке. Сторож не взведён — отметки нет (и решать больше нечего: новый
    сторож бывает только с новым процессом). True — отметка записана."""
    global _alive_done
    with _alive_lock:
        if _alive_done:
            return False
        _alive_done = True
    if not guard_armed(data_dir):
        return False
    h = host()
    path = data_path(UPDATE_OK_FILE, data_dir)
    installed = h.conf.installed()
    try:
        h.files.write_atomic(path, f"{installed} {h.conf.now_iso()}\n")
    except OSError as e:
        log.warning("отметка жизни для сторожа обновления не записана: %s", e)
        with _alive_lock:
            _alive_done = False            # следующий признак попробует снова
        return False
    log.info("обновление: v%s на связи (%s) — отметка для сторожа", installed, reason)
    try:
        _commit_now()
    except Exception as e:                               # noqa: BLE001
        log.warning("фиксация обновления не запущена — решит сторож по таймеру: %s", e)
    return True


def _commit_now() -> None:
    """Фиксация сразу по отметке — вне группы процессов службы (как апдейтер;
    запускает служба хоста): прежние код и окружение снимает `awg-bot.sh`, без
    отметки он ничего не делает."""
    host().core.alive()


def install_busy() -> bool:
    """Идёт ли сейчас `awg-bot update` / откат / решение сторожа (pid под
    замком установки жив)."""
    files = host().files
    try:
        pid = int((files.read_text(data_path(RUNNING_FILE)).split() or ["0"])[0])
    except (OSError, ValueError):
        return False
    if pid <= 1:
        return False
    try:
        files.signal0(pid)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                                   # процесс есть, просто не наш
    except OSError:
        return False
    return True
