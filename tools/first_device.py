"""
tools/first_device.py — `awg-bot first-device` на сервере AWG: конфигурация первого устройства
администратора в терминал.

Бот присылает конфигурацию в чат — но ровно в этот момент Telegram у человека может не
открываться: он для того и ставит VPN. Установка, которая заканчивается словами «остальное в
боте», оставляла бы его без способа туда попасть.

Печатает ссылку vpn://, QR полублоками (если ширина окна позволяет) и кладёт файл .conf
(права 600). Пока администратор не назначен — первое устройство (повтор — то же самое); после —
первое устройство администратора, конфигурация которого собирается на сервере.

Запуск:  awg-bot first-device [--no-qr]
Коды: 0 — показали, 1 — устройства нет или агент отказал, 2 — не по форме, 3 — служба не
принимает команды.
"""
from __future__ import annotations

# Команда зовёт агента по его сокету от имени терминала (`tools/agentcli.py`): устройство заводит и конфигурацию
# собирает агент, здесь — только показ и файл.

import contextlib
import importlib
import os
import secrets
import shutil
import sys
from pathlib import Path
from typing import Final, cast

from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import Config
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.people import api as people_api
from awgbot.agent.users import api as users_api
from awgbot.proto.errors import RemoteError
from tools import agentcli

USAGE: Final = "usage: awg-bot first-device [--no-qr]"
OUT: Final = Path("/root/awg-bot-first-device.conf")
# первое устройство уже не выдаётся этой операцией: администратор назначен или устройство по отметке пропало —
# показывается устройство администратора, как показывал терминал до 5.0.0
_SHOWN_ELSEWHERE: Final = frozenset({"admin_exists", "issued"})
# конфигурации этого устройства сервер не соберёт — берётся следующее
_NO_CONFIG: Final = frozenset({"no_device", "gateway", "no_key"})
NONE_LEFT: Final = "у администратора нет устройства с ключом у сервера — заведи его в боте"


def _failed(e: RemoteError, whys: frozenset[str]) -> bool:
    return e.name == "failed" and e.data.get("why") in whys


def _admin_device(link: agentcli.Keyed) -> tuple[Device, Config] | None:
    """Первое по номеру устройство администратора, конфигурацию которого сервер собирает."""
    prof = cast(users_api.Api, agentcli.of(users_api.Api, "users", link)).admin()
    if prof is None:
        return None
    devices = cast(devices_api.Api, agentcli.of(devices_api.Api, "devices", link))
    configs = cast(configs_api.Api, agentcli.of(configs_api.Api, "configs", link))
    after = 0
    while True:
        page = devices.list(prof.id, after)
        for d in page.items:
            if not d.keyed or d.gateway:
                continue
            try:
                return d, configs.of_device(d.id)
            except RemoteError as e:
                if not _failed(e, _NO_CONFIG):
                    raise
        if page.next is None:
            return None
        after = page.next


def _found(link: agentcli.Keyed) -> tuple[Device, Config, bool] | None:
    """Устройство, его конфигурация и первое ли это устройство (выдано сейчас или повтором)."""
    try:
        boot = cast(people_api.Api, agentcli.of(people_api.Api, "people", link)).admin_bootstrap()
    except RemoteError as e:
        if not _failed(e, _SHOWN_ELSEWHERE):
            raise
        got = _admin_device(link)
        return None if got is None else (got[0], got[1], False)
    cfg = cast(configs_api.Api, agentcli.of(configs_api.Api, "configs", link)).of_device(boot.device.id)
    return boot.device, cfg, True


def save(path: Path, text: str) -> bool:
    """Файл с ключами — 0600 с рождения. Пишется во временное имя без следования ссылке и переименовывается: ссылка
    на месте файла заменяется, а не проходится, и чужой файл под ней не перезаписывается."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        return False
    return True


def _terminal_width() -> int:
    try:
        return shutil.get_terminal_size((80, 24)).columns
    except OSError:
        return 80


def print_qr(link: str, width: int) -> bool:
    """QR полублоками: две строки модулей на строку терминала. Ложь — не поместился в `width` или библиотеки нет;
    ссылка всё равно печатается."""
    try:
        qrcode = importlib.import_module("qrcode")
    except ImportError:
        return False
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, border=1)
    qr.add_data(link)
    qr.make(fit=True)
    rows = [list(r) for r in qr.get_matrix()]
    if len(rows) + 2 > width:
        return False
    if len(rows) % 2:
        rows.append([False] * len(rows[0]))
    # Цвета заданы явно (чёрное на белом), а не по теме терминала: на тёмной теме код вышел бы инвертированным,
    # а это уже лотерея сканера.
    for top, bottom in zip(rows[0::2], rows[1::2]):
        line = "".join(" ▄▀█"[(2 if t else 0) + (1 if b else 0)] for t, b in zip(top, bottom))
        print("\033[47;30m" + line + "\033[0m")
    return True


def _show(dev: Device, cfg: Config, first: bool, *, qr: bool, width: int, out: Path) -> None:
    saved = save(out, cfg.conf)
    who = "Первое устройство администратора" if first else "Устройство администратора"
    name = f" «{dev.name}»" if dev.name else ""
    print()
    print(f"  {who}{name} ({dev.address})")
    print()
    if qr and print_qr(cfg.vpn, width):
        print()
    else:
        print("  (QR не помещается в это окно — используй ссылку ниже)")
        print()
    print("  Ссылка для AmneziaVPN (импорт из буфера обмена):")
    print()
    print(f"  {cfg.vpn}")
    print()
    if saved:
        print(f"  Файл конфигурации: {out} (права 600, внутри ключи — удали после импорта)")
    print("  То же самое всегда доступно в боте: меню → устройства → карточка")
    print()


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None, width: int | None = None,
         out: Path = OUT) -> int:
    """`caller` — связь с агентом (тесты); не названа — сокет агента. `width` — ширина окна (тесты), `out` — куда
    положить файл конфигурации."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    if args not in ([], ["--no-qr"]):
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    link = caller
    try:
        link = link if link is not None else agentcli.connect()
        found = _found(link)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(agentcli.refusal("first-device", e, caller=link))
        return agentcli.RC_REFUSED
    if found is None:
        agentcli.say(NONE_LEFT)
        return agentcli.RC_REFUSED
    dev, cfg, first = found
    _show(dev, cfg, first, qr=not args, width=_terminal_width() if width is None else width, out=out)
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
