"""confparts.py — части настроек пакета (`conf.agent`, `conf.bot`, `app_guest`): сборка из файлов каталогов частей и
раскладка обратно — по таблице `conftable.MAP`.

Источник — содержимое файлов раскладки (`kernel.conf.Files.files()`: файл части → ключ «основа.путь» → значение);
по основам ключей собирается прежний вид каждого файла настроек (`subscription`, `app`, `reserve`…), и дальше всё
как прежде: файлы и разделы `app` в частях `conf.*` чистятся от путей и запрещённых ключей (файл и раздел целиком,
затем берётся ключ таблицы); ключи разделов хоста в `app_guest` — только скаляры без путей; цифры кворума и порт
ответчика — разбором известных ключей (числа, мусор — умолчание). Файл с ключами `app.network` не разобрался —
ключей хоста в пакете нет вовсе, даже цифр кворума: гость тогда берёт умолчания. Токен бота — только из
переданного источника (`bot/bot.env` агент сам не читает); источника нет — файла окружения в части нет.
"""
from __future__ import annotations

from typing import Any, Final, Mapping

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.package import conftable
from awgbot.common import conflayout

PARTS: Final[tuple[str, ...]] = (conftable.AGENT, conftable.BOT, conftable.GUEST)
FORBIDDEN: Final = ("awg", "network", "docker", "backup", "gateway", "updates", "reserve", "bot_identity",
                    "dnsmasq_conf", "dnsmasq_service", "conf_dir")
_MISS: Final = object()
# цифры кворума в порядке формы настроек: (ключ, поле `Timing`, множитель поля)
_DIGITS: Final = (("probe_seconds", "probe_s", 1), ("no_seconds", "no_s", 1), ("yes_window_seconds", "yes_window_s", 1),
                  ("down_seconds", "down_s", 1), ("up_seconds", "up_s", 1), ("unfence_seconds", "unfence_s", 1),
                  ("ask_repeat_seconds", "ask_repeat_s", 1), ("grace_seconds", "grace_s", 1),
                  ("pause_seconds", "pause_s", 1), ("tie_clear_seconds", "tie_clear_s", 1),
                  ("pledge_minutes", "pledge_s", 60), ("tie_minutes", "tie_s", 60))


def looks_like_path(v: object) -> bool:
    return isinstance(v, str) and v.startswith("/")


def clean(obj: Any) -> Any:
    """Снять пути и запрещённые ключи рекурсивно."""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if k not in FORBIDDEN and not looks_like_path(v)}
    if isinstance(obj, list):
        return [clean(v) for v in obj if not looks_like_path(v)]
    return obj


def _walk(obj: Any, key: str) -> Any:
    """Значение по пути точками; пусто — сам объект; нет — _MISS."""
    for k in key.split(".") if key else ():
        if not isinstance(obj, dict) or k not in obj:
            return _MISS
        obj = obj[k]
    return obj


def _put(into: dict[str, Any], key: str, value: Any) -> None:
    *head, last = key.split(".")
    for k in head:
        nxt = into.get(k)
        if not isinstance(nxt, dict):
            nxt = into[k] = {}
        into = nxt
    into[last] = value


def _scalar(v: Any) -> bool:
    return isinstance(v, (str, int, float, bool)) and not looks_like_path(v)


def guest_reserve(rsv: Mapping[str, Any]) -> dict[str, Any]:
    """{quorum: {…цифры, port}, rf_block_minutes} из раздела вида `reserve`: только известные ключи, числа; не
    число — умолчание поля."""
    d = Timing()
    q = rsv.get("quorum")
    q = q if isinstance(q, dict) else {}

    def num(v: object, default: int) -> int:
        if isinstance(v, (int, float)):                   # bool — тоже число, как у прежнего разбора
            return int(v)
        if isinstance(v, (str, bytes)):
            try:
                return int(v)
            except ValueError:
                return default
        return default
    digits: dict[str, Any] = {key: num(q.get(key, getattr(d, fld) // mult), getattr(d, fld) // mult)
                              for key, fld, mult in _DIGITS}
    rf = rsv.get("rf_block_minutes")
    rf_min = d.rf_block_s // 60 if rf is None else num(rf, d.rf_block_s // 60)
    return {"quorum": {**digits, "port": num(q.get("port", d.port), d.port)}, "rf_block_minutes": rf_min}


def by_stem(files: Mapping[str, Mapping[str, object]]) -> dict[str, dict[str, Any]]:
    """Прежний вид файлов настроек по основам ключей: «основа.путь» → {основа: {путь…}}."""
    out: dict[str, dict[str, Any]] = {}
    for content in files.values():
        for key, value in content.items():
            stem, _, path = str(key).partition(".")
            if stem and path:
                _put(out.setdefault(stem, {}), path, value)
    return out


def sources(files: Mapping[str, Mapping[str, object]], broken: Mapping[str, str],
            token: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(для частей `conf.*`, для `app_guest`) — {файл прежнего каталога: содержимое} после отсева."""
    stems = by_stem(files)
    conf: dict[str, Any] = {} if token is None else {conftable.ENV: {"BOT_TOKEN": str(token)}}
    for sfile in {e[0] for e in conftable.MAP if e[0].endswith(".yaml") and e[0] not in ("app.yaml", "reserve.yaml")}:
        stem = sfile[:-len(".yaml")]
        if stem in stems:
            conf[sfile] = clean(stems[stem])
    net_file = conflayout.place("app.yaml", "network")[0]
    guest: dict[str, Any] = {}
    if net_file in files and net_file not in broken:
        app = stems.get("app", {})
        conf["app.yaml"] = {k: clean(v) for k, v in app.items()}
        guest = {"app.yaml": app, "reserve.yaml": guest_reserve(stems.get("reserve", {}))}
    return conf, guest


def pack(conf: Mapping[str, Any], guest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Части настроек пакета из прежнего вида после отсева: {часть: {файл части: содержимое}}."""
    out: dict[str, dict[str, Any]] = {p: {} for p in PARTS}
    for sfile, skey, part, tfile, tkey in conftable.MAP:
        if part == conftable.GUEST:
            val = _walk(guest.get(sfile, _MISS), skey)
            if val is _MISS or (sfile == "app.yaml" and not _scalar(val)):
                continue
        else:
            val = _walk(conf.get(sfile, _MISS), skey)     # вид после отсева: путей и запрещённых ключей в нём нет
            if val is _MISS:
                continue
        files = out[part]
        if tkey:
            _put(files.setdefault(tfile, {}), tkey, val)
        else:
            files[tfile] = val
    return out


def build(files: Mapping[str, Mapping[str, object]], broken: Mapping[str, str],
          token: str | None) -> dict[str, dict[str, Any]]:
    """Части настроек пакета из файлов раскладки."""
    return pack(*sources(files, broken, token))


def back(parts: Mapping[str, Any], part: str) -> dict[str, Any]:
    """Часть настроек пакета — обратно в прежний вид: {файл прежнего каталога: содержимое}. Только ключи таблицы;
    файл целиком — только словарём; чего в части нет — того нет."""
    files = parts.get(part)
    out: dict[str, Any] = {}
    if not isinstance(files, dict):
        return out
    for sfile, skey, epart, tfile, tkey in conftable.MAP:
        if epart != part:
            continue
        val = _walk(files.get(tfile, _MISS), tkey)
        if val is _MISS:
            continue
        if skey:
            _put(out.setdefault(sfile, {}), skey, val)
        elif isinstance(val, dict):
            out[sfile] = val
    return out


__all__ = ["FORBIDDEN", "PARTS", "back", "build", "by_stem", "clean", "guest_reserve", "looks_like_path", "pack",
           "sources"]
