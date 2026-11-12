"""
tools/firewall_lever.py — часть `awg-bot firewall`: аварийный рычаг `off`,
когда агент не принимает команды (служба не запущена или упала).

Выключить фильтр root может и без службы: заперт вход — его чинят именно
так, а ждать подъёма службы человек, потерявший SSH, не может. Это
единственное место команды мимо сокета агента: модуль файервола собирается
здесь над базой службы, таблицу без фильтра ставит служба хоста, итог
снятой проверки входа уходит в чат отсюда (процесса службы, который сказал бы
это сам, нет). Агент на месте — `off` идёт его операцией, сюда не заходит.
"""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Iterator

from awgbot.common import config, settings
from awgbot.domain import fwtrial
from awgbot.domain.notices import firewall as notes
from awgbot.infra import nftguard


@contextlib.contextmanager
def _db() -> Iterator[Any]:
    """База службы или None, если её ещё нет (до первого старта)."""
    from awgbot.infra.db import Database
    if not Path(config.DB_PATH).exists():
        yield None
        return
    db = Database(config.DB_PATH)
    try:
        yield db
    finally:
        db.close()


def _links() -> list[str]:
    """Линки слотов с VPN-транзитом — из базы службы. Базы нет или она не читается —
    пусто: форвардинг между линками закрыт (служба откроет его своей сверкой)."""
    try:
        with _db() as db:
            if db is None:
                return []
            from awgbot.domain.services.gateway_link.peernets import transit_slots
            return [g.link_if for g in transit_slots(db.gateways())]
    except Exception as e:                            # noqa: BLE001
        print(f"[!] БД бота не прочитана ({e}) — список устройств админа пуст и транзит между "
              "линками закрыт до старта бота")
        return []


def _who() -> dict[str, str]:
    from tools.firewall_trial import who
    return {"channel": fwtrial.SSH, "user": who()}


def _off_to_chat(rec: dict) -> None:
    """Итог проверки, которую сняло выключение фильтра, — новым сообщением со звуком и
    «Скрыть»; сообщение о её начале убирается."""
    from awgbot.bot.callbacks import HideCB
    from awgbot.infra import tgsend
    tgsend.send(notes.off_outcome(rec), [(notes.HIDE_BUTTON, HideCB().pack())])
    tgsend.retire(int(rec.get("msg") or 0))


def off() -> int:
    settings.init(config.CONF_DIR)                   # настройки читает и пишет только рычаг
    try:
        with _db() as db:
            ended = fwtrial.cancel(db, by=_who()) if db is not None else None
        if ended is not None:                        # шла проверка входа — она снята вместе с фильтром
            _off_to_chat(ended[1])
            print("проверка входа снята")
        links = _links()
        with _db() as db:
            done = fwtrial.remove(db, links)
    except nftguard.GuardError as e:
        print(f"[ОШИБКА] {e}")
        return 1
    for line in done:
        print(f"  {line}")
    settings.set_value("app.firewall.enabled", False)
    print("firewall.enabled: false — вход открыт со всех адресов (доступ не потерян).")
    print("Старые слои (ufw и т.п.) не возвращаются сами.")
    return 0
