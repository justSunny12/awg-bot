"""adminid.py — номер Telegram администратора: идентичность и её зеркало в окружении.

Пока служба работает, «кто администратор» отвечает идентичность: `config.ADMIN_ID`
читается через поставщика (`source`) — основная привязка Telegram участника с ролью
`admin` (первая по времени). Второй аккаунт администратора и смена аккаунта кодом
действуют сразу, без перезапуска.

Окружение установки (`ADMIN_ID` в файле окружения) остаётся тем, что читают команды
терминала, установщик, сверка резервной копии и пакет резерву, и тем, что задаёт
администратора на старте: свежая установка, смена администратора перенастройкой.
Поэтому смену основной привязки на ходу служба отражает в файле окружения
(`mirror`). Между сменой и записью файла стоит отметка в базе: старт с отметкой не
возвращает администратора из устаревшего окружения, а дописывает зеркало.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Callable

from awgbot.agent import access_cache
from awgbot.common import config

log = logging.getLogger("awgbot.services")

PENDING_KEY = "admin_env_pending"          # номер, который должен встать в файл окружения
_SLOT = -2                                 # ключ кэша ролей: не tg_id, отрицательный не встречается
_LINE = re.compile(r"^\s*ADMIN_ID\s*=.*$", re.M)
_busy = threading.local()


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
    """Поставщик для `config.admin_source_set`: номер из идентичности с коротким кэшем
    (любая запись в базу его сбрасывает). Агент ещё не собран или идёт сборка — 0:
    `config` отдаст значение окружения, как без поставщика."""
    def admin_tg() -> int:
        hit = access_cache.get(_SLOT)
        if hit is not None:
            return int(hit[1] or 0)
        if "agent" not in services.__dict__ or getattr(_busy, "on", False):
            return 0
        _busy.on = True
        try:
            got = primary(services)
        finally:
            _busy.on = False
        access_cache.put(_SLOT, "admin_id", got)
        return got
    return admin_tg


def _write_env(tg_id: int) -> bool:
    """Строка `ADMIN_ID=` файла окружения — атомарно, права прежние. Файла нет (окружение
    задано иначе) — писать некуда: True, зеркало — только окружение процесса."""
    from awgbot.util import fsatomic
    path = config.ENV_PATH
    if path is None:
        return True
    try:
        text = path.read_text(encoding="utf-8")
        line = f"ADMIN_ID={int(tg_id)}"
        new = _LINE.sub(line, text, count=1) if _LINE.search(text) else text.rstrip("\n") + ("\n" if text else "") + line + "\n"
        if new != text:
            fsatomic.write_atomic(path, new)
    except OSError as e:
        log.error("администратор: файл окружения %s не обновлён (%s) — повторю на следующем такте и на старте", path, e)
        return False
    return True


def mirror(services) -> bool:
    """Привести окружение к основной привязке администратора. True — окружение и идентичность
    согласны (после записи или изначально). Отметка в базе ставится до записи файла и снимается
    после: оборванная запись не возвращает прежнего администратора на следующем старте."""
    want = primary(services)
    if not want:
        return True
    db = services.db
    if want == config.admin_env() and not db.get_state(PENDING_KEY):
        return True
    db.set_state(PENDING_KEY, str(want))
    if not _write_env(want):
        return False
    config.admin_env_put(want)
    db.set_state(PENDING_KEY, "")
    log.warning("администратор: основной аккаунт Telegram теперь %s — файл окружения обновлён", want)
    return True


def start(services) -> None:
    """Старт службы. Обычно администратора задаёт окружение (`ensure_admin_client` — роль и
    привязка терминала участнику из окружения, как прежде), затем включается поставщик. Отметка
    незаписанного зеркала — наоборот: сначала поставщик (истина — идентичность), зеркало, и только
    потом профиль администратора."""
    pending = bool(services.db.get_state(PENDING_KEY))
    if pending:
        _ = services.agent                               # поставщику нужен собранный агент
        config.admin_source_set(source(services))
        mirror(services)
        services.ensure_admin_client()
        return
    services.ensure_admin_client()
    _ = services.agent
    config.admin_source_set(source(services))


def stop() -> None:
    """Остановка службы (и конец теста): поставщика нет — снова значение окружения."""
    config.admin_source_set(None)
    access_cache.invalidate_all()
