"""interface.py — тексты событий интерфейса AWG: чужой пир в конфиге, конфиг
правили вручную (замечено; стёртые пиры возвращены), конфиг принят в параметры
службы хоста без строк вне них, служба AWG легла, не поднимается, снова в строю.

Слова те же, что у прежних строк (`domain/services/reconcile`,
`bot/texts/common`, `domain/services/health`): там они теперь берутся отсюда.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.units import plural_ru
from awgbot.render.words import esc, items, link, name_of, num, text

# Пир, которого нет в БД. Создавать пиры больше некому, кроме бота, — значит это
# либо ручная правка конфига, либо чужое вмешательство. Тревога, а не находка.
TXT_UNKNOWN_PEER = ("🚨 Чужой пир в конфиге сервера: <code>{ip}</code> — в карантине. Пиры создаёт "
                    "только бот: это ручная правка конфига или чужое вмешательство")

# Чужой пир с адресом устройства базы: в карантин не встаёт (адрес занят) — снят; тревога та же.
TXT_TAKEN_PEER = ("🚨 Чужой пир в конфиге сервера: <code>{ip}</code> — снят: адрес занят устройством {device}. "
                  "Пиры создаёт только бот: это ручная правка конфига или чужое вмешательство")

# Чужой пир, которого модель службы хоста не примет (адреса шире, вне подсети, только IPv6), — снят;
# тревога та же: пир чужой, как бы он ни был записан.
TXT_REMOVED_PEER = ("🚨 Чужой пир в конфиге сервера: <code>{ips}</code>{more} — снят с интерфейса "
                    "<code>{iface}</code>: в карантин встаёт только пир с одним адресом из подсети интерфейса. "
                    "Пиры создаёт только бот: это ручная правка конфига или чужое вмешательство")

# Адресов снятого пира в тексте — не больше `REMOVED_SHOWN`, каждый не длиннее `VALUE_CHARS`: значений у пира
# бывают сотни, и тревога длиннее сообщения Telegram не дошла бы вовсе. Выпуск уже обрезает поле, а сколько не
# вошло, называет числом `more` (`agent/peers/sweep.py`); здесь — предел показа и для поля длиннее.
REMOVED_SHOWN = 8
VALUE_CHARS = 48

HB_SERVER_DOWN = "🔴 Сервис AWG недоступен — <code>awg</code> не отвечает"
HB_SERVER_UP = "🟢 Сервис AWG снова в строю"


def service_stayed_down(minutes: int) -> str:
    return (f"🚨 VPN-сервис не поднимается уже более {minutes} мин. "
            "Требуется вмешательство")


def config_noted(iface: str) -> str:
    """Конфиг правили руками, пиры устройств на месте: правка живёт до ближайшей пересборки."""
    return (f"⚠️ Конфиг интерфейса <code>{esc(iface)}</code> правили вручную — пиры устройств на месте, но правка "
            "продержится только до ближайшей пересборки конфига")


def config_restored(iface: str, devices: list[str], count: int) -> str:
    """Правка стёрла пиры устройств — конфиг пересобран, пиры возвращены; `devices` — до 16 имён
    разметкой, `count` — сколько всего."""
    lines = [f"🔧 Конфиг интерфейса <code>{esc(iface)}</code> правили вручную и стёрли пиры устройств",
             "Конфиг пересобран заново: пиры возвращены, ручная правка снята целиком"]
    if devices:
        more = count - len(devices)
        lines[-1] += "."
        lines.append(f"Устройства: {', '.join(devices)}" + (f" и ещё {more}" if more > 0 else ""))
    return "\n".join(lines)


# хуки awg-quick: свои команды администратора — им место в отдельном юните; awg-quick читает ключи без учёта регистра
HOOKS = frozenset({"preup", "postup", "predown", "postdown"})


def config_left(iface: str, keys: list[str], comments: int, path: str, peer_keys: list[str] | None = None,
                peers: int = 0) -> str:
    """Конфиг принят в параметры службы хоста: строки вне них (`keys`, `peer_keys` — имена ключей `[Interface]` и
    `[Peer]` без значений, `comments` — число комментариев, `peers` — пиров не по правилу) уйдут из файла, когда
    служба хоста его соберёт; прежний файл — `path`. Про свои команды и маскарад — только при хуках в `keys`, про
    `PostDown` — только при нём: при остановке по собранному файлу он не исполнится."""
    gone = []
    if keys:
        gone.append(", ".join(f"<code>{esc(k)}</code>" for k in keys))
    if peer_keys:
        gone.append("в пирах — " + ", ".join(f"<code>{esc(k)}</code>" for k in peer_keys))
    if comments:
        gone.append(f"{comments} {plural_ru(comments, 'строка', 'строки', 'строк')} комментариев")
    if peers:
        gone.append(f"{peers} {plural_ru(peers, 'пир', 'пира', 'пиров')} не по правилу")
    body = [f"Прежний файл сохранён: <code>{esc(path)}</code>"]
    lowered = {k.lower() for k in keys}
    if lowered & HOOKS:
        body.append("Маскарад пользователей бот ведёт сам; переносить стоит остальное — свои команды в отдельный юнит "
                    "systemd: из собранного конфига они исполняться не будут")
    if "postdown" in lowered:
        body.append("PostDown прежнего конфига при остановке интерфейса не исполнится — его правила останутся до "
                    "перезагрузки")
    title = (f"⚠️ Конфиг интерфейса <code>{esc(iface)}</code> теперь собирается из параметров службы хоста — строки "
             f"вне них будут удалены при ближайшей сборке файла: {'; '.join(gone)}")
    return "\n".join([title, *(line + "." for line in body[:-1]), body[-1]])


@template(ev.evt_interface_config_edited, variants=["left"])
def _left(s: Shown) -> str:
    return config_left(text(s, "iface"), [str(k) for k in items(s, "keys")], num(s, "comments"), text(s, "path"),
                       [str(k) for k in items(s, "peer_keys")], num(s, "peers"))


@template(ev.evt_interface_config_edited, variants=["noted"])
def _noted(s: Shown) -> str:
    return config_noted(text(s, "iface"))


@template(ev.evt_interface_config_edited, variants=["restored"])
def _restored(s: Shown) -> str:
    shown = [link("device", d, esc(name_of(d))) for d in items(s, "devices")]
    return config_restored(text(s, "iface"), shown, num(s, "count"))


@template(ev.evt_interface_foreign_peer_found, variants=["quarantined"])
def _foreign(s: Shown) -> str:
    return TXT_UNKNOWN_PEER.format(ip=text(s, "address"))


@template(ev.evt_interface_foreign_peer_found, variants=["taken"])
def _foreign_taken(s: Shown) -> str:
    holder = s.get("device")
    return TXT_TAKEN_PEER.format(ip=text(s, "address"), device=link("device", holder, esc(name_of(holder))))


def removed_addresses(field: str, more: int) -> tuple[str, int]:
    """Адреса снятого пира для текста и сколько не показано: первые `REMOVED_SHOWN` значений поля, каждое в
    пределе `VALUE_CHARS`; прочие значения и `more` выпуска (сколько не вошло в поле) — в счёт «и ещё». Значения
    показываются как записаны, похожее на пометку числом не считается."""
    vals = [v for v in field.split(", ") if v]
    shown = [v if len(v) <= VALUE_CHARS else v[:VALUE_CHARS - 1] + "…" for v in vals[:REMOVED_SHOWN]]
    return ", ".join(shown), more + max(0, len(vals) - REMOVED_SHOWN)


@template(ev.evt_interface_foreign_peer_found, variants=["removed"])
def _foreign_removed(s: Shown) -> str:
    ips, more = removed_addresses(text(s, "addresses"), num(s, "more"))
    return TXT_REMOVED_PEER.format(ips=esc(ips), more=f" и ещё {more}" if more else "", iface=esc(text(s, "iface")))


@template(ev.evt_interface_service_down)
def _down(s: Shown) -> str:
    return HB_SERVER_DOWN


@template(ev.evt_interface_service_up)
def _up(s: Shown) -> str:
    return HB_SERVER_UP


@template(ev.evt_interface_service_stayed_down, variants=["loud", "calm"])     # звук — настройкой, слова одни
def _stayed_down(s: Shown) -> str:
    return service_stayed_down(num(s, "minutes"))
