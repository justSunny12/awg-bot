"""guestadmin.py — часть пакета rsvproc (см. __init__): номер аккаунта администратора
гостя — из его базы, когда журнал уже применён.

В пакете номера нет: едут участники, роли и привязки. Правило то же, что у основы
(`domain/adminid.primary`): участник с ролью администратора, его основная — старейшая
— привязка Telegram. Другой выбор оставил бы гостя без «администратора как
пользователя» (профиль ищется по старейшей привязке), а старт гостя отдал бы роль
другому участнику — и правка ушла бы основе решением гостя. Журнал мог сменить
привязки после снимка, поэтому — по базе после журнала."""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.infra.rsvproc.status import OpenError

NO_ADMIN = "у администратора основы нет аккаунта Telegram"


class NoAdmin(OpenError):
    """Номер администратора по базе гостя не выводится: участника с ролью нет или у него
    нет привязки Telegram. Отказ — до подъёма зоны, своими словами."""


def admin_tg(db_path) -> int:
    """Номер основной привязки администратора по базе `db_path`; нет — NoAdmin."""
    from awgbot.agent.identity.ops import Identity
    from awgbot.agent.kernel.clock import Clock
    from awgbot.agent.kernel.db import Kernel
    from awgbot.domain import adminid

    def attach(conn) -> bool:
        conn.execute("ATTACH DATABASE ? AS guest", (str(db_path),))
        return True
    # Соединение ядра переводит свой файл в WAL — файл хранилища гостю не трогать: ядро — над
    # базой в памяти, база гостя подключена к нему и только читается, имена таблиц без схемы
    # находят её (в базе в памяти таблиц нет)
    kernel = Kernel(":memory:", on_connect=(attach,))
    try:
        identity = Identity(kernel, clock=Clock(), completes={})
        got = adminid.primary(SimpleNamespace(agent=SimpleNamespace(identity=identity)))
    finally:
        kernel.close()
    if not got:
        raise NoAdmin(NO_ADMIN)
    return int(got)
