"""
configgen.py — прежние имена сборки конфигов устройств и разбора vpn://.

Сборка живёт в модуле агента (`awgbot/agent/configs/build.py`); здесь — те же
функции с прежними сигнатурами для прежнего слоя и тестов: каждый вызов
собирает снимок настроек установки `Site` из config и settings в момент
выдачи и зовёт сборщик. Подмены `config.*` и `settings.get` в тестах поэтому
действуют, как прежде.

Обфускация/pubkey/psk/порт приходят ЖИВЫМИ из awg.read_server_params().
"""

from __future__ import annotations

from awgbot.agent.configs import build
from awgbot.common import config
from awgbot.common.awgconf import gateway_uplink_conf

# порядок и необязательные ключи обфускации — у сборщика; прежние имена для тестов
_OBF_ORDER = build.OBF_ORDER
_OBF_OPTIONAL = build.OBF_OPTIONAL

encode_vpn = build.encode_vpn
decode_vpn = build.decode_vpn


def _live(key: str, default):
    """Деплой-значение, читаемое В МОМЕНТ выдачи, а не при старте процесса.

    Адрес сервера, имя в ссылках, DNS и MTU правятся из чата (⚙️ Настройки →
    🖥 Сервер). Читай мы их из констант config, правка применялась бы только
    после рестарта — то есть экран показывал бы одно, а выданная через минуту
    ссылка несла другое. Константа остаётся значением по умолчанию: settings
    её же и прочитал при старте.
    """
    from awgbot.common import settings
    val = settings.get(key, None)
    return default if val in (None, "") else val


def site() -> build.Site:
    """Настройки установки для сборщика — в момент вызова. Значения адреса
    сервера и имени в ссылке передаются как заданы: они уходят в JSON ссылки
    своим типом. Идентификатор протокола интерфейса переезда читается из
    манифеста поставки, только пока переезд задан."""
    mig_iface = config.MIGRATION_INTERFACE or ""
    mig_proto = ""
    if mig_iface:
        from awgbot.infra import awglock
        mig_proto = awglock.protocol_id() or ""
    return build.Site(
        host=_live("app.network.server_host", config.SERVER_HOST),
        server_name=_live("app.client_config.server_name", config.SERVER_NAME),
        dns1=str(_live("app.client_config.dns1", config.DNS1)),
        dns2=str(_live("app.client_config.dns2", config.DNS2)),
        mtu=str(_live("app.client_config.mtu", config.MTU)),
        keepalive=str(_live("app.client_config.keepalive_seconds", config.KEEPALIVE_SECONDS)),
        allowed_ips=str(config.CLIENT_ALLOWED_IPS),
        protocol_id=config.PROTOCOL_ID,
        migration_iface=mig_iface,
        migration_dns=str(_live("app.awg.migration_dns", config.MIGRATION_DNS) or "").strip() if mig_iface else "",
        migration_protocol_id=mig_proto,
    )


def iface_params(server_params: dict) -> build.Iface:
    """Ответ awg.read_server_params() → параметры интерфейса для сборщика:
    {obfuscation: {...}, listen_port: int, server_pubkey: str, psk: str}."""
    return build.Iface(obfuscation=server_params["obfuscation"], port=server_params["listen_port"],
                       server_pubkey=server_params["server_pubkey"], psk=server_params["psk"])


def split_tunnel() -> bool:
    """Конфиги сервера с раздельным туннелем: client_config.allowed_ips не
    покрывает весь IPv4 одной строкой (0.0.0.0/0)."""
    return build.split_tunnel(str(config.CLIENT_ALLOWED_IPS))


def extra_needed(extra_nets) -> list[str]:
    """Какие из extra_nets база client_config.allowed_ips не покрывает."""
    return build.extra_needed(str(config.CLIENT_ALLOWED_IPS), extra_nets)


def allowed_ips_for(admin_dns: str = "", extra_nets=()) -> str:
    """Строка AllowedIPs конфига устройства (build.allowed_ips_for)."""
    return build.allowed_ips_for(str(config.CLIENT_ALLOWED_IPS), admin_dns, extra_nets)


def dns_for(iface: str = "") -> tuple[str, str]:
    """DNS конфига устройства — по ИНТЕРФЕЙСУ пира (build.dns_for)."""
    return build.dns_for(site(), iface)


def protocol_id_for(iface: str = "") -> str:
    """Идентификатор протокола для приложения — по ИНТЕРФЕЙСУ пира (build.protocol_id_for)."""
    return build.protocol_id_for(site(), iface)


def generate(
    private_key: str,
    public_key: str,
    address: str,
    server_params: dict,
    iface: str = "",
    admin_dns: str = "",
    extra_nets=(),
) -> dict:
    """Собирает конфиг устройства (build.generate).

    server_params — из awg.read_server_params():
        {obfuscation: {...}, listen_port: int, server_pubkey: str, psk: str}

    Возвращает {"conf": <.conf текст с MTU>, "vpn": <vpn:// строка>}.
    """
    params = iface_params(server_params)
    return build.generate(site(), private_key, public_key, address, params, iface=iface,
                          admin_dns=admin_dns, extra_nets=extra_nets)


__all__ = [
    "encode_vpn", "decode_vpn", "generate", "gateway_uplink_conf",
]
