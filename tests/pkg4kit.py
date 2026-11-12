"""Части пакета переезда (`pkg4`) для тестов и стенда — те же имена и раскладка по
файлам каталогов частей, что собирает основа (`agent/reserve/package/confparts`).

Настройки называются нынешним видом каталога: наборы по имени (`limits`), разделы
`app.yaml` (`app`), ключи разделов хоста (`app_guest`: `awg`, `network`, цифры кворума
`reserve`), токен бота. Номера администратора в пакете нет: он — участник реплики
(`with_admin`)."""
from __future__ import annotations

from typing import Any

from awgbot.agent.reserve.package import confparts, conftable

TOKEN = "12345:DUMMY-token"


def conf_parts(*, conf: dict[str, Any] | None = None, app_guest: dict[str, Any] | None = None,
               token: str = TOKEN) -> dict[str, dict[str, Any]]:
    """Части `conf.agent`, `conf.bot`, `app_guest` по нынешнему виду настроек."""
    src: dict[str, Any] = {conftable.ENV: {"BOT_TOKEN": token}}
    for name, vals in (conf or {}).items():
        src["app.yaml" if name == "app" else f"{name}.yaml"] = vals
    guest = dict(app_guest or {})
    rsv = guest.pop("reserve", None)
    return confparts.pack(src, {"app.yaml": guest, **({"reserve.yaml": rsv} if rsv is not None else {})})


def parts(vpn: Any, *, conf: dict[str, Any] | None = None, app_guest: dict[str, Any] | None = None,
          token: str = TOKEN, lists: dict[str, list[str]] | None = None, jrn: dict | None = None) -> dict[str, Any]:
    """Части-JSON пакета целиком (база — двоичной частью `db`, её кладёт `seal.seal(blobs=…)`)."""
    out: dict[str, Any] = {"vpn": vpn, **conf_parts(conf=conf, app_guest=app_guest, token=token),
                           "lists": dict(lists or {})}
    if jrn is not None:
        out["jrn"] = jrn
    return out


def with_admin(db: Any, tg: int) -> None:
    """Администратор реплики — участник с ролью и привязкой `telegram:<tg>`: по ней процесс
    открытия называет администратора гостя."""
    db.admin_sync(int(tg))
