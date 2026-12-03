"""local.py — локальные настройки файервола шлюза: `/etc/awg-gw/firewall.env`.

Файл читает юнит обвязки (`EnvironmentFile`) и скрипт обвязки (значениями, по
строкам — как данные, не подключением); юнит разбирает его как окружение, и
каждое значение — строгий набор символов: служба хоста проверяет его до записи.
Ключи закрытым перечнем — по полю `GwLocal` на ключ: `ADMIN_IPS_EXTRA`
(доверенные из туннеля сверх присланных), `SSH_PORT` (факт: порт, который
слушает sshd), `SSH_FILTER`, `SSH_ALLOW`, `SSH_ALLOW_RESOLVED` (SSH снаружи).
Запись — целиком, атомарно, с сохранением прочих строк файла; то же
содержимое — файл не трогается.
"""
from __future__ import annotations

import ipaddress
import re
import threading
from dataclasses import fields
from typing import Final

from awgbot.core.fw._res import GW_LOCAL
from awgbot.core.fw.model import GwLocal
from awgbot.core.os.host import Host, read_failed, write_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Port

# поле `GwLocal` → ключ файла; порядок — порядок строк в файле
KEYS: Final = {"admin_ips_extra": "ADMIN_IPS_EXTRA", "ssh_port": "SSH_PORT", "ssh_filter": "SSH_FILTER",
               "ssh_allow": "SSH_ALLOW", "ssh_allow_resolved": "SSH_ALLOW_RESOLVED"}
ENV_KEYS: Final = tuple(KEYS.values())
HEAD: Final = ("# awg-bot (шлюз): локальное состояние файервола. Правится из бота\n"
               "# («🛡 SSH-доступ»); читают юнит awg-link-gw и скрипт обвязки. ADMIN_IPS_EXTRA —\n"
               "# доверенные из туннеля сверх бандла; SSH_PORT — порт, который слушает sshd;\n"
               "# SSH_FILTER/SSH_ALLOW/SSH_ALLOW_RESOLVED — SSH снаружи.\n")
LINE: Final = re.compile(r'^([A-Z_][A-Z0-9_]*)="([^"\n]*)"$', re.M)
_HOST: Final = re.compile(r"[A-Za-z0-9.-]{1,253}")
_ADDR_CHARS: Final = re.compile(r"[0-9A-Fa-f:./]+")   # ipaddress пускает scope id (%…) — sh нет
READ_MAX: Final = 64 << 10
# пределы ответа чтения — те же, что у полей `GwLocal`
LIMITS: Final = {"ADMIN_IPS_EXTRA": 256, "SSH_ALLOW": 256, "SSH_ALLOW_RESOLVED": 4096}


def check_value(key: str, value: str) -> str:
    """Значение по форме ключа: списки адресов — IP/CIDR (у `SSH_ALLOW` — и
    имена) через пробел, порт — число, флаг — 0/1. Не так — `ValueError`."""
    v = " ".join(str(value).split())
    if key == "SSH_PORT":
        if v and not (v.isascii() and v.isdigit() and 1 <= int(v) <= 65535):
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
        # имя — как у классификатора списка входа: с точкой, не с цифры, допустимые символы
        if key == "SSH_ALLOW" and _HOST.fullmatch(tok) and "." in tok and not tok[0].isdigit():
            continue
        raise ValueError(f"{key}: {tok!r} не адрес" + (", не подсеть и не имя" if key == "SSH_ALLOW" else ""))
    return v


def parse(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in LINE.finditer(text)}


def render(values: dict[str, str]) -> str:
    return (HEAD + "".join(f'{k}="{values[k]}"\n' for k in ENV_KEYS if k in values)
            + "".join(f'{k}="{v}"\n' for k, v in values.items() if k not in ENV_KEYS))


def text_of(field: str, value: object) -> str:
    """Значение поля правки — строкой файла (до проверки по форме ключа)."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, tuple):
        return " ".join(str(x) for x in value)
    return str(value)


def local_of(values: dict[str, str]) -> GwLocal:
    """Записанное — полями; ключа нет — `None`. Значение не по форме ключа — `ValueError`."""
    def items(key: str) -> tuple[str, ...] | None:
        if key not in values:
            return None
        got = tuple(check_value(key, values[key]).split())
        if len(got) > LIMITS[key]:
            raise ValueError(f"{key}: больше {LIMITS[key]}")
        return got

    port = check_value("SSH_PORT", values["SSH_PORT"]) if "SSH_PORT" in values else ""
    flag = check_value("SSH_FILTER", values["SSH_FILTER"]) if "SSH_FILTER" in values else None
    return GwLocal(admin_ips_extra=items("ADMIN_IPS_EXTRA"), ssh_port=Port(int(port)) if port else None,
                   ssh_filter=None if flag is None else flag == "1", ssh_allow=items("SSH_ALLOW"),
                   ssh_allow_resolved=items("SSH_ALLOW_RESOLVED"))


class GwLocalFile:
    def __init__(self, host: Host, *, path: str = GW_LOCAL) -> None:
        self._host: Final = host
        self._path: Final = path
        self._edit: Final = threading.Lock()

    def get(self) -> GwLocal:
        text = self._text()
        if text is None:
            return GwLocal()
        try:
            return local_of(parse(text))
        except ValueError:
            raise ApiError("failed", {"why": "read", "path": self._path}) from None

    def put(self, patch: GwLocal) -> bool:
        """Записать названные поля, остальное сохранить. True — файл переписан. Файл не прочитан —
        отказ, как у чтения: запись «поверх пустого» стёрла бы неназванные ключи. Правки — по одной:
        две правки разных полей иначе прочли бы один текст, и вторая запись стёрла бы первую."""
        with self._edit:
            return self._put(patch)

    def _put(self, patch: GwLocal) -> bool:
        old = self._text()
        cur = parse(old or "")
        for f in fields(GwLocal):
            value = getattr(patch, f.name)
            if value is None:
                continue
            key = KEYS[f.name]
            try:
                cur[key] = check_value(key, text_of(f.name, value))
            except ValueError:
                raise invalid(f"patch.{f.name}", "shape") from None
        text = render(cur)
        if text == old:
            return False
        try:
            self._host.mkdir(self._path.rsplit("/", 1)[0], mode=0o755)
            self._host.write(self._path, text.encode("utf-8"), mode=0o644)
        except OSError as e:
            raise write_failed(self._path, e) from None
        return True

    def _text(self) -> str | None:
        """Текст файла; нет — `None`; не прочитан (и файл на месте каталога — `ENOTDIR`) —
        `failed{why: read, path}`, одинаково для чтения и записи."""
        try:
            return self._host.read(self._path, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(self._path, e) from None
        except ApiError:                                    # длиннее предела — не наш файл
            raise ApiError("failed", {"why": "read", "path": self._path}) from None
