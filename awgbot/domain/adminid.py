"""adminid.py — номер Telegram администратора: идентичность и её зеркало в окружении.

Пока служба работает, «кто администратор» отвечает идентичность: `config.ADMIN_ID`
читается через поставщика (`source`) — основная привязка Telegram участника с ролью
`admin` (первая по времени). Второй аккаунт администратора и смена аккаунта кодом
действуют сразу, без перезапуска.

Окружение установки (`ADMIN_ID` в файле окружения) остаётся тем, что читают команды
терминала, установщик, сверка резервной копии и пакет резерву, и тем, чем человек
называет администратора заново (свежая установка, перенастройка). Поэтому служба
сводит файл с идентичностью (`mirror`): после смены основной привязки на ходу — тактом
и сразу после принятого кода администратора.

Кто прав на старте, решает отметка в базе — каким был номер в окружении при последнем
сведении (`admin_env_mirrored`):
- окружение с тех пор не менялось — истина идентичность: смена на ходу могла не дойти до
  файла (служба упала раньше такта, файл не записался), и старт не возвращает прежнего
  администратора из устаревшего окружения, а дописывает зеркало;
- окружение другое (или отметки ещё нет) — его правил человек: роль и привязка терминала
  идут участнику из окружения, как прежде; затем файл сводится к основной привязке
  (названный аккаунт мог быть вторым аккаунтом того же администратора).
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Callable

from awgbot.agent.access import api as access_api
from awgbot.common import config
from awgbot.domain import accessmemo

log = logging.getLogger("awgbot.services")

MIRRORED_KEY = "admin_env_mirrored"        # номер в окружении при последнем сведении с идентичностью
_primary = accessmemo.Memo()               # номер основной привязки: короткий срок, сброс — с любой записью в базу
_LINE = re.compile(r"^[ \t]*ADMIN_ID[ \t]*=.*$", re.M)
_busy = threading.local()
_write_failed = 0                          # номер, запись которого в файл окружения уже отказала (строка журнала — одна)


def primary(services) -> int:
    """Основная привязка Telegram администратора; 0 — администратора или привязки нет."""
    admin = services.agent.identity.admin()
    if admin is None:
        return 0
    for b in admin.bindings:
        if b.provider == "telegram" and str(b.subject).isdigit():
            return int(b.subject)
    return 0


def source(services) -> Callable[[], int]:
    """Поставщик для `config.admin_source_set`: номер из идентичности с короткой памятью
    (любая запись в базу её сбрасывает). Агент ещё не собран или идёт сборка — 0:
    `config` отдаст значение окружения, как без поставщика."""
    def admin_tg() -> int:
        hit = _primary.get()
        if hit is not accessmemo.MISS:
            return int(hit or 0)
        if "agent" not in services.__dict__ or getattr(_busy, "on", False):
            return 0
        _busy.on = True
        try:
            got = primary(services)
        finally:
            _busy.on = False
        _primary.put(got)
        return got
    return admin_tg


def _write_env(tg_id: int) -> bool:
    """Строки `ADMIN_ID=` файла окружения — атомарно, права прежние: все вхождения (читатели берут кто
    первое, кто последнее), нет ни одного — в конец. Файла нет (окружение задано иначе) — писать
    некуда: True, зеркало — только окружение процесса."""
    from awgbot.util import fsatomic
    path = config.ENV_PATH
    if path is None:
        return True
    try:
        text = path.read_text(encoding="utf-8")
        line = f"ADMIN_ID={int(tg_id)}"
        new = _LINE.sub(line, text) if _LINE.search(text) else text.rstrip("\n") + ("\n" if text else "") + line + "\n"
        if new != text:
            fsatomic.write_atomic(path, new)
    except OSError as e:
        global _write_failed
        if _write_failed != int(tg_id):                  # такт повторяет каждые полминуты — строка одна на расхождение
            _write_failed = int(tg_id)
            log.error("администратор: файл окружения %s не обновлён (%s) — повторяю тактом и на старте", path, e)
        return False
    _write_failed = 0
    return True


def _mark(services) -> None:
    """Отметка сведения: номер, который сейчас в окружении."""
    now = str(config.admin_env())
    if services.db.get_state(MIRRORED_KEY) != now:
        services.db.set_state(MIRRORED_KEY, now)


def mirror(services) -> bool:
    """Свести окружение с основной привязкой администратора. True — согласны (после записи или
    изначально). Файл не записался — отметка сведения остаётся прежней: следующий старт увидит,
    что окружение не меняли, и прежнего администратора из него не вернёт."""
    want = primary(services)
    if not want:
        return True
    if want != config.admin_env():
        if not _write_env(want):
            return False
        config.admin_env_put(want)
        log.warning("администратор: основной аккаунт Telegram теперь %s — файл окружения обновлён", want)
    _mark(services)
    return True


def due(services) -> bool:
    """Такту: идентичность и окружение разошлись (смена основной привязки на ходу) — пора сводить."""
    want = source(services)()                            # той же памятью, что у поставщика: без расхождения — без запросов
    return bool(want) and want != config.admin_env()


def start(services) -> None:
    """Старт службы: кто прав — окружение или идентичность — по отметке сведения (см. шапку)."""
    mirrored = str(services.db.get_state(MIRRORED_KEY) or "")
    if mirrored and mirrored == str(config.admin_env()):
        _ = services.agent                               # поставщику нужен собранный агент
        config.admin_source_set(source(services))
        mirror(services)
        services.ensure_admin_client()
        return
    services.ensure_admin_client()
    _ = services.agent
    config.admin_source_set(source(services))
    mirror(services)


def _drop_env() -> bool:
    """Строки `ADMIN_ID=` файла окружения — прочь (у администратора нет привязки Telegram). Файла нет —
    убирать нечего."""
    from awgbot.util import fsatomic
    path = config.ENV_PATH
    if path is None:
        return True
    try:
        text = path.read_text(encoding="utf-8")
        new = "".join(line for line in text.splitlines(keepends=True) if not _LINE.match(line.rstrip("\n")))
        if new != text:
            fsatomic.write_atomic(path, new)
    except OSError as e:
        log.error("администратор: строка ADMIN_ID не убрана из файла окружения %s (%s)", path, e)
        return False
    return True


def mirror_gateway(services) -> bool:
    """Шлюз: свести окружение с администратором — основная привязка Telegram в строке `ADMIN_ID`,
    привязок нет (шлюз сопряжён без них) — строки нет. Отметки сведения у шлюза нет: окружение за
    идентичностью не ходит никогда, а пока участника нет, старт берёт администратора из окружения."""
    want = primary(services)
    if want:
        if want != config.admin_env():
            if not _write_env(want):
                return False
            config.admin_env_put(want)
            log.warning("администратор шлюза: основной аккаунт Telegram теперь %s — файл окружения обновлён", want)
        return True
    if not _drop_env():
        return False
    if config.admin_env():
        config.admin_env_put(0)
        log.warning("администратор шлюза: аккаунтов Telegram нет — строка ADMIN_ID убрана из файла окружения")
    return True


def start_gateway(services) -> None:
    """Старт агента шлюза: администратор — участник с ролью в его идентичности (его называет
    сопряжение и раздел документа, принятый на шлюзе). Окружение называет его, только пока участника
    нет (шлюз, обновлённый с прежнего выпуска до шага схемы, не сопряжённый); участник есть — роль за
    окружением не ходит, окружение — её зеркало."""
    if services.agent.identity.admin() is None:
        services.db.admin_sync(config.admin_env())
    config.admin_source_set(source(services))
    mirror_gateway(services)


def stop() -> None:
    """Остановка службы (и конец теста): поставщика нет — снова значение окружения."""
    config.admin_source_set(None)
    access_api.changes().changed()                         # и своя память номера, и память «кто это» у клиента
