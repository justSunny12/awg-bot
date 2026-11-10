"""env.py — локальное состояние файервола шлюза: `/etc/awg-gw/firewall.env`.

Файл читает юнит обвязки (`EnvironmentFile`) и скрипт обвязки (значениями, по
строкам — как данные, не подключением); юнит разбирает его как окружение, и
каждое значение — строгий набор символов: проверяет его core до записи. Ключи закрытым перечнем: `ADMIN_IPS_EXTRA`
(доверенные из туннеля сверх бандла), `SSH_PORT` (факт: порт, который
слушает sshd), `SSH_FILTER`, `SSH_ALLOW`, `SSH_ALLOW_RESOLVED` (SSH снаружи).
Запись — целиком, атомарно, с сохранением прочих строк файла; тот же текст —
файл не трогается.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final

from awgbot.core.fw.model import EnvLine
from awgbot.core.os.host import Host, errno_word
from awgbot.proto.errors import ApiError, invalid

FW_ENV: Final = "/etc/awg-gw/firewall.env"
ENV_KEYS: Final = ("ADMIN_IPS_EXTRA", "SSH_PORT", "SSH_FILTER", "SSH_ALLOW", "SSH_ALLOW_RESOLVED")
HEAD: Final = ("# awg-bot (шлюз): локальное состояние файервола. Правится из чата агента и\n"
               "# командами awg-bot firewall / awg-bot ssh; читают юнит awg-link-gw и скрипт\n"
               "# обвязки. ADMIN_IPS_EXTRA — доверенные из туннеля сверх бандла; SSH_PORT —\n"
               "# порт, который слушает sshd; SSH_FILTER/SSH_ALLOW/SSH_ALLOW_RESOLVED — SSH снаружи.\n")
LINE: Final = re.compile(r'^([A-Z_][A-Z0-9_]*)="([^"\n]*)"$', re.M)
_HOST: Final = re.compile(r"[A-Za-z0-9.-]{1,253}")
_ADDR_CHARS: Final = re.compile(r"[0-9A-Fa-f:./]+")   # ipaddress пускает scope id (%…) — sh нет
READ_MAX: Final = 64 << 10


def check_value(key: str, value: str) -> str:
    """Значение по форме ключа: списки адресов — IP/CIDR (у `SSH_ALLOW` — и
    имена) через пробел, порт — число, флаг — 0/1. Не так — `ValueError`."""
    v = " ".join(str(value).split())
    if key == "SSH_PORT":
        if v and not (v.isdigit() and 1 <= int(v) <= 65535):
            raise ValueError(f"SSH_PORT: {v!r} не порт")
        return v
    if key == "SSH_FILTER":
        return "1" if v in ("1", "true", "True") else "0"
    for tok in v.split():
        try:
            ipaddress.ip_network(tok, strict=False)
            if _ADDR_CHARS.fullmatch(tok):
                continue
        except ValueError:
            pass
        # имя — как у классификатора вайтлиста: с точкой, не с цифры, допустимые символы
        if key == "SSH_ALLOW" and _HOST.fullmatch(tok) and "." in tok and not tok[0].isdigit():
            continue
        raise ValueError(f"{key}: {tok!r} не адрес" + (", не подсеть и не имя" if key == "SSH_ALLOW" else ""))
    return v


def parse(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in LINE.finditer(text)}


def render(values: dict[str, str]) -> str:
    return (HEAD + "".join(f'{k}="{values[k]}"\n' for k in ENV_KEYS if k in values)
            + "".join(f'{k}="{v}"\n' for k, v in values.items() if k not in ENV_KEYS))


class GwEnv:
    def __init__(self, host: Host, *, path: str = FW_ENV) -> None:
        self._host: Final = host
        self._path: Final = path

    def get(self) -> tuple[EnvLine, ...]:
        return tuple(EnvLine(k, v) for k, v in self._read().items())

    def put(self, lines: tuple[EnvLine, ...]) -> bool:
        """Обновить названные ключи, остальное сохранить. True — файл переписан."""
        cur = self._read()
        for line in lines:
            if line.key not in ENV_KEYS:
                raise invalid(f"lines.{line.key}", "unknown")
            try:
                cur[line.key] = check_value(line.key, line.value)
            except ValueError:
                raise invalid(f"lines.{line.key}", "shape") from None
        text = render(cur)
        if text == self._text():
            return False
        try:
            self._host.mkdir(self._path.rsplit("/", 1)[0], mode=0o755)
            self._host.write(self._path, text.encode("utf-8"), mode=0o644)
        except OSError as e:
            raise ApiError("failed", {"why": "write", "os": errno_word(e)}) from None
        return True

    def _text(self) -> str | None:
        try:
            return self._host.read(self._path, limit=READ_MAX).decode("utf-8", "replace")
        except (FileNotFoundError, OSError):
            return None

    def _read(self) -> dict[str, str]:
        return parse(self._text() or "")
