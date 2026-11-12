"""
confparts.py — части настроек пакета (`conf.agent`, `conf.bot`, `app_guest`): сборка
из нынешнего каталога настроек и раскладка обратно — по таблице `conftable.MAP`.

Отсев — прежний: файлы и разделы `app.yaml` в частях `conf.*` чистятся от путей и
запрещённых ключей (`bot._clean`: файл и раздел целиком, затем берётся ключ); ключи
разделов хоста в `app_guest` — только скаляры без путей; цифры кворума — разбором
`bot.guest_reserve` (числа известных ключей). Основа без читаемого `app.yaml`
ключей хоста не кладёт вовсе, даже цифр кворума, — как прежде: гость тогда берёт
умолчания.
"""
from __future__ import annotations

import os
from typing import Any

from awgbot.agent.reserve.package import bot as pkgbot
from awgbot.agent.reserve.package import conftable

PARTS: tuple[str, ...] = (conftable.AGENT, conftable.BOT, conftable.GUEST)
_MISS = object()


def _walk(obj: Any, key: str) -> Any:
    """Значение по пути точками; пусто — сам объект; нет — _MISS."""
    for k in key.split(".") if key else ():
        if not isinstance(obj, dict) or k not in obj:
            return _MISS
        obj = obj[k]
    return obj


def _put(into: dict, key: str, value: Any) -> None:
    *head, last = key.split(".")
    for k in head:
        nxt = into.get(k)
        if not isinstance(nxt, dict):
            nxt = into[k] = {}
        into = nxt
    into[last] = value


def _yaml(path: str) -> Any:
    import yaml
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        return None


def _scalar(v: Any) -> bool:
    return isinstance(v, (str, int, float, bool)) and not pkgbot._looks_like_path(v)


def _sources(conf_dir: str, token: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(для частей `conf.*`, для `app_guest`) — {файл каталога: содержимое} после отсева."""
    conf: dict[str, Any] = {conftable.ENV: {"BOT_TOKEN": str(token or "")}}
    for sfile in {e[0] for e in conftable.MAP if e[0].endswith(".yaml") and e[0] not in ("app.yaml", "reserve.yaml")}:
        data = _yaml(os.path.join(conf_dir, sfile))
        if isinstance(data, dict):
            conf[sfile] = pkgbot._clean(data)
    app = _yaml(os.path.join(conf_dir, "app.yaml"))
    if isinstance(app, dict):
        conf["app.yaml"] = {k: pkgbot._clean(v) for k, v in app.items()}
    guest: dict[str, Any] = {}
    if app is not None:
        guest = {"app.yaml": app if isinstance(app, dict) else {}, "reserve.yaml": pkgbot.guest_reserve(conf_dir)}
    return conf, guest


def build(conf_dir: str, token: str) -> dict[str, dict[str, Any]]:
    """Части настроек пакета из каталога настроек: {часть: {файл части: содержимое}}."""
    return pack(*_sources(conf_dir, token))


def pack(conf: dict[str, Any], guest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Части настроек пакета из нынешнего вида после отсева: `conf` — {файл каталога:
    содержимое} для частей `conf.*`, `guest` — для `app_guest` (скаляры отбираются здесь)."""
    out: dict[str, dict[str, Any]] = {p: {} for p in PARTS}
    for sfile, skey, part, tfile, tkey in conftable.MAP:
        if part == conftable.GUEST:
            val = _walk(guest.get(sfile, _MISS), skey)
            if val is _MISS or (sfile == "app.yaml" and not _scalar(val)):
                continue
        else:
            val = _walk(conf.get(sfile, _MISS), skey)      # вид после отсева: путей и запрещённых ключей в нём нет
            if val is _MISS:
                continue
        files = out[part]
        if tkey:
            _put(files.setdefault(tfile, {}), tkey, val)
        else:
            files[tfile] = val
    return out


def back(parts: dict[str, Any], part: str) -> dict[str, Any]:
    """Часть настроек пакета — обратно в нынешний вид: {файл каталога: содержимое}. Только
    ключи таблицы; файл целиком — только словарём; чего в части нет — того нет."""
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
