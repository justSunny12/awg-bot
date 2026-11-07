"""
rsv.py — часть пакета gwguard (см. __init__): постоянный линк шлюза к резерву
`awgrsv` — режимы install/reserve-gw-setup.sh, состояние пересылки, счётчики.
Скрипт запускает core (`link.gw_rsv_up`, `link.gw_rsv`; счётчики —
`link.gw_rsv_transfer`), конфиг уходит ему строками по белому списку; здесь
прямого запуска скрипта и `awg` нет. Гостевой экземпляр к этим операциям не ходит.

Скрипт ведёт конфиг линка (из раздела `reserve` документа конфигурации),
юнит `awg-rsv-gw.service`, свою таблицу nft `inet awg_rsv_guard` (вход с
линка закрыт, пересылка — по набору `rsv_open4`, ответы — по connmark).
Агент решает, когда открывать пересылку (слово сервера `state = away` или
`serving` резерва вместе с фактом записи DNS), и зовёт `open`/`close`.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.common import config
from awgbot.util import kvfile

RSV_IF = "awgrsv"
CONF_PATH = Path("/etc/awg-gw") / f"{RSV_IF}.conf"
STATE_PATH = Path("/var/lib/awg-gw/rsv.status")


class RsvError(RuntimeError):
    """Скрипт линка к резерву отказал; текст — его последние строки."""


def _run(mode: str, arg: str = "") -> str:
    """Режим скрипта линка к резерву — у core (`link.gw_rsv`): вывод скрипта;
    отказ — `RsvError` словами; срок держит core."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    if config.GUEST:
        raise RsvError("гостевой экземпляр линком к резерву не управляет")
    try:
        got = coreclient.link().gw_rsv(mode, arg)   # type: ignore[arg-type]
    except RemoteError as e:
        why = e.data.get("why")
        raise RsvError(f"скрипт линка к резерву: core отказал ({e.name}{', ' + str(why) if why else ''})") from None
    except ValueError as e:
        raise RsvError(f"скрипт линка к резерву: {e}") from None
    if not got.ok:
        raise RsvError(f"скрипт линка к резерву --{mode}: {got.out[-300:]}")
    return str(got.out)


def run(mode: str, *args: str) -> str:
    """Прежний вид вызова: `run("tg", "on")`, `run("open", "a,b")`, `run("status")`;
    срок держит core."""
    return _run(mode.lstrip("-"), ",".join(args) if args else "")


def status() -> dict:
    """{link: up|down, open: 0|1, src, rx, tx, conf: present|absent}; скрипт
    не отвечает — всё пусто."""
    try:
        return kvfile.parse(_run("status"))
    except RsvError:
        return {}


def present() -> bool:
    return CONF_PATH.exists()


def up(conf_text: str, admin_ips: list[str] | None = None) -> str:
    """Конфиг линка — строками по белому списку `rsvlink` в core, тот ставит его
    скриптом (повтор того же — без изменений)."""
    from awgbot.infra import coreclient
    from awgbot.infra.gwguard import script as _script
    from awgbot.proto.errors import RemoteError
    if config.GUEST:
        raise RsvError("гостевой экземпляр линком к резерву не управляет")
    try:
        conf = _script.conf_lines(conf_text, "rsvlink")
    except Exception as e:                                 # noqa: BLE001 — GwGuardError: конфиг не по форме
        raise RsvError(f"конфиг линка к резерву: {e}") from None
    try:
        got = coreclient.link().gw_rsv_up(conf, tuple(str(a) for a in (admin_ips or []) if a))
    except RemoteError as e:
        why = e.data.get("why")
        raise RsvError(f"линк к резерву: core отказал ({e.name}{', ' + str(why) if why else ''})") from None
    except ValueError as e:
        raise RsvError(f"линк к резерву: {e}") from None
    if not got.ok:
        raise RsvError(f"скрипт линка к резерву --up: {got.out[-300:]}")
    return str(got.out)


def reassert() -> str:
    return _run("reassert")


def open_forward(sources: list[str]) -> str:
    srcs = [s for s in sources if s]
    if not srcs:
        return close_forward()
    return _run("open", ",".join(srcs))


def close_forward() -> str:
    return _run("close")


def down() -> str:
    return _run("down")


def remove() -> str:
    return _run("remove")


def is_open() -> bool:
    """Открыта ли пересылка — по файлу состояния скрипта (его пишет --open/--close,
    0644 без секретов): такт зовёт это каждые 5 с, скрипт ради строки не нужен."""
    try:
        for line in STATE_PATH.read_text(encoding="utf-8").splitlines():
            if line.startswith("open="):
                return line[5:].strip() == "1"
    except OSError:
        pass
    return False


def counters() -> tuple[int, int] | None:
    """(rx, tx) линка — со слов core; линка нет или core не ответил — None."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    if config.GUEST:
        return None
    try:
        got = coreclient.link().gw_rsv_transfer()
    except (RemoteError, ValueError):
        return None
    return (int(got.rx), int(got.tx)) if got.present else None
