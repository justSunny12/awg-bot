"""
rsvopenctl.py — процесс открытия резерва у службы хоста: запуск временным юнитом,
вторая строка (конверт с ключом пакета), состояние юнита и его остановка
(`zone.open_*`), сертификат вебхука гостя (`zone.webhook_cert` — его зовёт сам
процесс открытия).

Агент называет данные: вход процесса, ждать ли вторую строку, размеры пакета,
базы и снимка; программу, песочницу и окружение составляет служба хоста.
Гостевой экземпляр и шлюз процессом открытия не управляют — отказ до обращения
к службе хоста. Отказ службы хоста — `rsvzone.ZoneError` словами (`code`, `why`
— её имя и причина).
"""
from __future__ import annotations

import json

from awgbot.common import config
from awgbot.infra.rsvzone import GUEST_REFUSED, ZoneError

GW_REFUSED = "шлюз процессом открытия резерва не управляет"


def _zone():
    from awgbot.infra import coreclient
    return coreclient.zone()


def _not_gateway() -> None:
    if config.ROLE == "gateway":
        raise ZoneError(GW_REFUSED)


def _call(what: str, call):
    """Вызов службы хоста; отказ — `ZoneError`: «<что>: служба хоста отказала (…)» и
    хвост вывода программы, если он есть; каталог зоны не создан (`why == "dir"`) —
    «каталог … не создан: служба хоста отказала (…)»."""
    from awgbot.infra import corewords
    from awgbot.proto.errors import RemoteError
    try:
        return call()
    except RemoteError as e:
        why, path = str(e.data.get("why") or ""), str(e.data.get("path") or "")
        text = corewords.refusal(f"каталог {path} не создан" if why == "dir" and path else what, e)
        if e.data.get("tail"):
            text += f" — {e.data.get('tail')}"
        err = ZoneError(text)
        err.code, err.why = e.name, why
        raise err from None
    except ValueError as e:
        raise ZoneError(f"{what}: {e}") from None


def start(payload: dict, *, await_k: bool, pkg_bytes: int, db_bytes: int, rep_bytes: int) -> None:
    """Запустить процесс открытия: вход — `payload` (JSON одной строкой), `await_k` —
    процесс ждёт вторую строку (`send`). Отказ — `ZoneError` «процесс открытия не
    запустился: …» (каталог зоны не создан — «каталог … не создан: …»)."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    _not_gateway()
    data = json.dumps(payload)
    _call("процесс открытия не запустился",
          lambda: _zone().open_start(data, bool(await_k), int(pkg_bytes), int(db_bytes), int(rep_bytes)))


def send(line: dict) -> None:
    """Вторая строка процессу открытия. Отказ — `ZoneError`: `why` `not_waiting`
    (не ждёт) или `not_running` (не работает) — слова у вызывающего."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    _not_gateway()
    _call("ключ процессу открытия", lambda: _zone().open_send(json.dumps(line)))


def state():
    """Юнит процесса открытия со слов systemd (`OpenState`); не узнать — `ZoneError`."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    _not_gateway()
    return _call("процесс открытия", lambda: _zone().open_state())


def stop() -> None:
    """Остановить юнит процесса открытия; отказ — `ZoneError`."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    _not_gateway()
    _call("юнит процесса открытия", lambda: _zone().open_stop())


def webhook_cert(host: str) -> tuple[str, str]:
    """Сертификат вебхука гостя на адрес или имя резерва — у службы хоста; (ключ,
    сертификат) — пути в хранилище гостя. Отказ — `ZoneError` «сертификат вебхука
    не создался: …» (хвост `openssl` — как прежде, до 200 знаков)."""
    from awgbot.infra import corewords
    from awgbot.proto.errors import RemoteError
    if config.GUEST:                                   # сертификат делает процесс открытия, не гость
        raise ZoneError(GUEST_REFUSED)
    try:
        got = _zone().webhook_cert(host)
    except RemoteError as e:
        said = str(e.data.get("tail") or "").strip()[-200:]
        err = ZoneError("сертификат вебхука не создался: " + said if said
                        else corewords.refusal("сертификат вебхука не создался", e))
        err.code, err.why = e.name, str(e.data.get("why") or "")
        raise err from None
    return str(got.key), str(got.cert)
