"""awg-bot.sh одним текстом: части из install/lib (их awg-bot.sh читает при
разборе строками `. "$SELF_DIR/install/lib/<имя>.sh"`) склеены на месте этих
строк. Тесты берут функции по тексту и гоняют копии скрипта во временных
каталогах — без каталога lib рядом; склейка повторяет то, что видит bash."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "awg-bot.sh"
LIB_DIR = ROOT / "install" / "lib"

_SOURCE = re.compile(r'^\. "\$SELF_DIR/install/lib/([a-z_]+\.sh)"\n', re.M)


def flat() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    out, n = _SOURCE.subn(lambda m: (LIB_DIR / m.group(1)).read_text(encoding="utf-8"), text)
    libs = sorted(p.name for p in LIB_DIR.glob("*.sh"))
    assert n == len(libs), f"awg-bot.sh читает не все части install/lib: {libs}"
    return out


# ── глобальные core ──────────────────────────────────────────────────────────
# Обвязки, которые берут функции по тексту, задают глобальные скрипта сами.
# Имена core (служба, метка в коде, таблицы блокировок и транзита) — дословно из
# awg-bot.sh (таблица перехвата DNS — тоже: откат на версию без core её снимает); пути (файл юнита, каталог принятого состояния) — под base, чтобы
# ни один тест не тронул настоящие /etc/systemd/system и /var/lib/awg-core.
CORE_NAMES = ("CORE_SERVICE", "CORE_MARK", "CORE_DROP_TABLE", "CORE_ROUTE_TABLE", "CORE_DNS_TABLE")
CORE_PATHS = ("CORE_UNIT_PATH", "CORE_STATE_DIR")
# Пути хоста вне каталогов установки, которые трогают снимок данных и возврат на
# прежнюю версию (каталог конфигов AWG по умолчанию, стороны шлюзов, каталог
# обвязки шлюза, /proc, каталоги файлов настроек хоста продукта, гостевая зона
# резерва): под base/host — отдельно от каталога настроек теста (он уходит в
# снимок целиком) и заведомо не настоящие /etc/amnezia, /root, /etc/awg-gw,
# /etc/dnsmasq.d, /run/netns и прочие.
HOST_PATHS = ("AWG_CONF_DEFAULT", "GW_SIDES_DIR", "GW_ETC_DIR", "PROC_DIR",
              "DNSMASQ_D_DIR", "DNSMASQ_DROPIN_DIR", "ADMIN_DNS_DIR", "SYSCTL_D_DIR", "NFT_D_DIR",
              "ZONE_NETNS", "GUEST_UNIT_PATH", "GUEST_DNS_UNIT_PATH", "GUEST_JOURNAL_CONF",
              "GUEST_RUN_DIR", "GUEST_VAR_DIR", "GUEST_STATE_DIR")


def host_path(base, name: str) -> str:
    return f"{base}/host{core_value(name)}"


def core_value(name: str) -> str:
    """Значение глобальной core из awg-bot.sh, как оно записано."""
    m = re.search(rf'^{name}="([^"]*)"', SCRIPT.read_text(encoding="utf-8"), re.M)
    assert m, f"в awg-bot.sh нет глобальной {name}"
    return m.group(1)


def core_globals(base) -> str:
    """Строка присваиваний глобальных core; пути — под base (каталог теста или
    `$R` временного корня). Для каталога каталоги путей создаются заранее:
    `cat > "$CORE_UNIT_PATH"` в несуществующий каталог упал бы."""
    if isinstance(base, Path):
        for name in CORE_PATHS:
            (base / core_value(name).lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
    out = [f'{n}="{core_value(n)}"' for n in CORE_NAMES]
    out += [f'{n}="{base}{core_value(n)}"' for n in CORE_PATHS]
    out += [f'{n}="{host_path(base, n)}"' for n in HOST_PATHS]
    return "; ".join(out)


def core_paths_into(src: str, base: Path) -> str:
    """Скрипт целиком: пути core — под base (имена — как есть)."""
    for name in CORE_PATHS:
        val = base / core_value(name).lstrip("/")
        val.parent.mkdir(parents=True, exist_ok=True)
        src, n = re.subn(rf'^{name}="[^"]*"', f'{name}="{val}"', src, count=1, flags=re.M)
        assert n == 1, name
    for name in HOST_PATHS:
        src, n = re.subn(rf'^{name}="[^"]*"', f'{name}="{host_path(base, name)}"', src, count=1, flags=re.M)
        assert n == 1, name
    return src
