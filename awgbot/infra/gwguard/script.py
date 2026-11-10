"""script.py — скрипт обвязки шлюза под core: конфиг линка, транзакция аплинка,
сопряжение. Агент отдаёт core конфиг параметрами (строки по белому списку
`common/wgconf`), а не файлом или текстом; окружение скрипта core собирает из
строк юнита обвязки сам. Итог — прежняя пара `(ok, вывод)`: вызывающие
читают строку-итог `link: …` / `uplink: …` из вывода.

Замок обвязки на транзакцию аплинка (`--uplink` … `--uplink-commit|revert`)
теперь держит core (`gw_uplink_begin` … `gw_uplink_end`), агент его не берёт;
занято — `GwGuardError` со словом «занята».
"""
from __future__ import annotations

from typing import Callable, Mapping, Sequence, TypeVar

from awgbot.common import config, wgconf
from awgbot.infra import gwguard as pkg
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

GUEST_REFUSED = "гостевой экземпляр обвязкой шлюза не управляет"


def _core(what: str, call: Callable[[], T]) -> T:
    try:
        return call()
    except RemoteError as e:
        why = e.data.get("why")
        if e.name == "busy":
            raise pkg.GwGuardLater(f"обвязка занята другим прогоном ({why or 'script'})") from None
        text = f"{what}: core отказал ({e.name}{', ' + str(why) if why else ''})"
        if e.data.get("want"):
            text += f" — {e.data.get('want')}"
        if e.name == "unavailable" and why in ("absent", "connect", "unsent"):
            raise pkg.GwGuardLater(text) from None   # core не запущен: вызов до него не дошёл
        err = pkg.GwGuardError(text)
        err.code, err.why = e.name, str(why or "")
        raise err from None
    except ValueError as e:
        raise pkg.GwGuardError(f"{what}: {e}") from None


def _link():
    from awgbot.infra import coreclient
    return coreclient.link()


def conf_lines(text: str, kind: str):
    """Строки конфига параметрами для core: разбор тем же белым списком, что
    у второго рубежа скрипта; не по форме — `GwGuardError`."""
    from awgbot.core.link.model import Conf, ConfLine
    try:
        parsed = wgconf.parse(text)
        wgconf.check_keys(parsed, kind)
    except wgconf.WgConfError as e:
        raise pkg.GwGuardError(f"конфиг {kind}: {e}") from None
    lines = []
    counts: dict[str, int] = {}
    for section, items in parsed.sections:
        idx = counts.get(section, 0)
        counts[section] = idx + 1
        for key, value in items:
            lines.append(ConfLine(section, idx, key, value))
    return Conf(kind, tuple(lines), parsed.stamp or "")   # type: ignore[arg-type]


def _env_lines(extra: Mapping[str, str] | None):
    from awgbot.core.link.model import EnvLine
    return tuple(EnvLine(str(k), str(v)) for k, v in (extra or {}).items() if v)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _result(got) -> tuple[bool, str]:
    return bool(got.ok), str(got.out)


def link_apply(path: str, timeout: int = 0, iface_nets: Sequence[str] = (), env_extra: dict | None = None) -> tuple[bool, str]:
    """Поставить конфиг линка из файла агента режимом обвязки `--link-apply` у
    core: файл читается здесь, core получает строки по белому списку и ставит
    (`syncconf` без перезапуска или down/up). (ok, вывод): в выводе строка
    `link: unchanged|syncconf|restarted`. `timeout` — прежний параметр, срок
    держит core."""
    if config.GUEST:
        return False, GUEST_REFUSED
    try:
        conf = conf_lines(_read(path), "link")
    except OSError as e:
        return False, f"конфиг линка не прочитан: {e}"
    except pkg.GwGuardError as e:
        return False, str(e)
    nets = tuple(str(n) for n in iface_nets)
    try:
        return _result(_core("конфиг линка", lambda: _link().gw_link_apply(conf, nets, _env_lines(env_extra))))
    except pkg.GwGuardError as e:
        return False, str(e)


def uplink_begin(path: str, uplink_if: str, keys: Mapping[str, str], wait: float) -> tuple[bool, str]:
    """Начать транзакцию аплинка у core: ключи признания — в юнит обвязки,
    конфиг из файла агента — скриптом `--uplink`; замок обвязки остаётся у
    core до `uplink_finish`. Занято дольше `wait` с — `GwGuardError` («занята»);
    конфиг не по форме — `GwGuardError`. (ok, вывод): `uplink: unchanged|installed|refused`."""
    from awgbot.core.unit.model import UnitEnvLine
    if config.GUEST:
        raise pkg.GwGuardError(GUEST_REFUSED)
    conf = conf_lines(_read(path), "uplink")
    lines = tuple(UnitEnvLine(k, str(v), True) for k, v in keys.items())
    return _result(_core("конфиг аплинка", lambda: _link().gw_uplink_begin(conf, uplink_if, lines, int(max(0, wait)))))


def uplink_finish(uplink_if: str, commit: bool, timeout: int = 0) -> tuple[bool, str]:
    """Итог транзакции у core: commit — копию прежнего прочь; иначе прежний назад
    байт в байт и подъём аплинка. Копии нет — «unchanged», не ошибка. Замок
    отпускается; начатой транзакции нет (перезапуск) — шаг под коротким замком."""
    if config.GUEST:
        return False, GUEST_REFUSED
    try:
        return _result(_core("итог аплинка", lambda: _link().gw_uplink_end(uplink_if, bool(commit))))
    except pkg.GwGuardError as e:
        return False, str(e)


def uplink_end(uplink_if: str, commit: bool, restore: Mapping[str, str | None] | None = None) -> tuple[str, str]:
    """Итог транзакции у core с возвратом прежних строк юнита под тем же замком
    (`restore` — {ключ: значение | None — строки не было}; при commit не нужны).
    Ответ — (исход, вывод): `ok`; `failed` — скрипт или юнит отказали по существу;
    `later` — повторить позже: core занят или недоступен (ничего не исполнено) либо
    вызов оборвался или не уложился в срок (исход неизвестен, но итог идемпотентен:
    копии прежнего нет — «unchanged», строки юнита возвращаются теми же)."""
    from awgbot.core.unit.model import UnitEnvLine
    if config.GUEST:
        return "failed", GUEST_REFUSED
    lines = tuple(UnitEnvLine(k, v or "", v is not None) for k, v in (restore or {}).items()) if not commit else ()
    try:
        got = _core("итог аплинка", lambda: _link().gw_uplink_end(uplink_if, bool(commit), lines))
    except pkg.GwGuardError as e:
        broken = e.code == "timeout" or (e.code == "unavailable" and e.why in ("io", "closed", "write"))
        return ("later" if e.later or broken else "failed"), str(e)
    return ("ok" if got.ok else "failed"), str(got.out)


JOIN_POLL_S = 50                 # один опрос задания core (предел `job.wait`)
JOIN_FINISH_TOTAL_S = 1260       # замок до 300 с и прогон до 900 с у core, с запасом на опрос


def join_link(conf_path: str, channel_port: int, script: str = "") -> tuple[bool, str]:
    """Линк по токену с карантином (`--join`) при подключении шлюза командой —
    у core. `script` — прежний параметр (путь скрипта поставки): скрипт теперь
    запускает core из своего каталога скриптов."""
    if config.GUEST:
        return False, GUEST_REFUSED
    try:
        conf = conf_lines(_read(conf_path), "link")
    except OSError as e:
        return False, f"конфиг линка не прочитан: {e}"
    except pkg.GwGuardError as e:
        return False, str(e)
    try:
        return _result(_core("сопряжение", lambda: _link().gw_join(conf, int(channel_port) or None)))
    except pkg.GwGuardError as e:
        return False, str(e)


def join_finish(channel_port: int) -> tuple[bool, str]:
    """Полная обвязка после сопряжения (`--apply` стоящего конфига линка) — заданием
    core (прогон с apt — минуты), итог ждём опросом; юнита ещё нет: подсеть пользователей, соседи и резолвер — из конфига
    линка, который поставила смена ключей после кода."""
    if config.GUEST:
        return False, GUEST_REFUSED
    from awgbot.domain import gwcfg
    try:
        vals = gwcfg.join_link_env(_read(config.GW_LINK_CONF))
    except OSError:
        vals = {}
    extra = {k: v for k, v in vals.items() if k != "LINK_CHECK_KIND" and v}
    import time
    from awgbot.infra import coreclient
    try:
        started = _core("обвязка после сопряжения",
                        lambda: _link().gw_join_finish(int(channel_port) or None, _env_lines(extra)))
        deadline = time.monotonic() + JOIN_FINISH_TOTAL_S
        while True:                   # факта `job.done` у агента пока нет — ждём опросом
            job = _core("обвязка после сопряжения", lambda: coreclient.job().wait(started.job, JOIN_POLL_S))
            if job.done:
                return bool(job.ok), str(job.out)
            if time.monotonic() >= deadline:
                return False, f"обвязка после сопряжения не закончилась за {JOIN_FINISH_TOTAL_S // 60} мин"
    except pkg.GwGuardError as e:
        return False, str(e)
