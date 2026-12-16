"""
Проверки awg-bot.sh — управляющего скрипта установки.

Скрипт не покрыт обычными тестами: он запускает systemd и правит /etc, и гонять
его в CI негде. Но часть ошибок в нём — чисто текстовая и ловится чтением, а
цена у них высокая: команда доезжает до боевого сервера и падает там. Здесь
именно такие проверки — по исходнику, без запуска.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_globals, core_value, etc_globals, flat, put_core_env, parts_life

SCRIPT = Path(__file__).resolve().parents[3] / "awg-bot.sh"


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def test_python_is_run_from_the_install_dir(script):
    """Пакет awgbot лежит в $INSTALL_DIR, а не в site-packages, поэтому запуск
    из чужого каталога даёт ModuleNotFoundError уже на боевом сервере. Каждый
    вызов интерпретатора обязан либо делать cd, либо быть его частью.
    """
    lines = script.splitlines()
    bad = []
    for i, ln in enumerate(lines):
        if "venv/bin/python" not in ln or "-x " in ln or "[[" in ln:
            continue
        if ln.strip().startswith("ExecStart="):
            continue                    # у юнита каталог задаёт WorkingDirectory
        # cd может стоять на этой же строке или на предыдущей (перенос строки)
        window = " ".join(lines[max(0, i - 2):i + 1])
        if "systemd-run" in window and '"${props[@]}"' in window:
            continue                    # временный юнит в песочнице агента: каталог — её WorkingDirectory
        if 'cd "$INSTALL_DIR"' not in window:
            bad.append(ln.strip())
    assert not bad, "запуск python вне $INSTALL_DIR:\n" + "\n".join(bad)
    # исключение для ExecStart законно ровно до тех пор, пока юнит задаёт каталог
    assert "WorkingDirectory=$INSTALL_DIR" in script
    assert '"WorkingDirectory=$INSTALL_DIR"' in _extract_func(script, "agent_sandbox")


def test_conf_dir_env_var_is_spelled_the_way_config_reads_it(script):
    """Имя переменной должно совпадать с тем, что читает config.py. Опечатка не
    падает, а тихо уводит команду на дефолтный конфиг — то есть диагностика
    посмотрит не ту установку и соврёт, ничего не сообщив.
    """
    from awgbot.common import config          # noqa: F401  (нужен как источник имён)
    src = (Path(config.__file__)).read_text(encoding="utf-8")
    known = set(re.findall(r'_resolve_dir\("([A-Z_]+)"', src))
    assert known, "не нашли имён переменных в config.py — тест устарел"

    used = set(re.findall(r"\b(AWG[A-Z_]*_(?:ETC|DATA)_DIR)\b", script))
    unknown = used - known
    assert not unknown, (
        f"awg-bot.sh задаёт переменные, которых config.py не читает: {sorted(unknown)}. "
        f"Читаются: {sorted(known)}")


def test_every_dispatched_verb_has_a_handler(script):
    """Глагол в case без функции — «команда не найдена» у пользователя."""
    verbs = re.findall(r"^\s{4}([a-z][a-z-]*)\)\s+(cmd_[a-z_]+)", script, re.M)
    assert verbs, "не разобрали case-блок — тест устарел"
    for verb, fn in verbs:
        assert f"{fn}()" in script, f"глагол {verb!r} зовёт несуществующую {fn}()"


def test_every_public_verb_is_documented_in_usage(script):
    """Команду, о которой не написано в usage, никто не найдёт в момент отказа —
    а нужна она именно тогда. Служебные глаголы (__post_*) — исключение: их
    зовёт сам скрипт."""
    verbs = {v for v, _ in re.findall(r"^\s{4}([a-z][a-z-]*)\)\s+(cmd_[a-z_]+)", script, re.M)}
    usage = _extract_func(script, "usage")
    documented = set(re.findall(r"^\s+awg-bot ([a-z][a-z-]*)", usage, re.M))
    assert verbs, "не разобрали case-блок — тест устарел"
    assert verbs <= documented, f"нет в usage(): {sorted(verbs - documented)}"


# ── shell-скрипты: ссылки на несуществующие переменные ───────────────────────

_SHELL_ENV = {
    # приходят из окружения/оболочки, а не присваиваются в скрипте
    "PATH", "HOME", "PWD", "OLDPWD", "IFS", "LINENO", "SHELL", "USER", "TERM",
    "EUID", "UID", "HOSTNAME", "BASH_SOURCE", "BASH_SUBSHELL", "FUNCNAME", "PIPESTATUS", "RANDOM",
    "LANG", "LC_ALL", "SUDO_USER", "TMPDIR", "EDITOR", "COLUMNS", "PS1",
}
_SCRIPTS = (sorted((SCRIPT.parent / "install").glob("*.sh"))
            + [SCRIPT])


@pytest.mark.parametrize("path", _SCRIPTS, ids=lambda p: p.name)
def test_shell_scripts_reference_only_defined_variables(path: Path):
    """Ссылка на неприсвоенную переменную в sh не падает, а подставляет пустую
    строку: `iptables -s "" -o eth0` — это уже другая команда, и ломается она на
    боевом сервере. Ровно так уехала правка MASQUERADE для линк-подсети.
    """
    text = flat() if path == SCRIPT else path.read_text(encoding="utf-8")   # awg-bot.sh — с частями install/lib
    # присваивание может стоять не в начале строки: `A=1; B=2` — обычный приём
    # Имя целиком и хотя бы одна заглавная: иначе регулярка откусывает префикс
    # от локальных вроде __verbose и «находит» переменную __.
    name = r"[A-Z_]*[A-Z][A-Z0-9_]*"
    tail = r"(?![A-Za-z0-9_])"
    assigned = set(re.findall(rf"(?<![-\w$])({name})=", text))
    assigned |= set(re.findall(rf"\bfor\s+({name})\s+in\b", text))
    # read -r A B C присваивает ВСЕ перечисленные имена, а не только первое:
    # разбор «одного имени» объявлял бы неприсвоенными вполне живые переменные
    for rd in re.findall(r"\bread\b((?:\s+-\w+)*(?:\s+[A-Za-z_][A-Za-z0-9_]*)+)", text):
        assigned |= {w for w in rd.split() if not w.startswith("-") and re.fullmatch(name, w)}
    # ${VAR:-default} — осознанная необязательность, а не забытая переменная
    used = {m.group(1) for m in re.finditer(rf"\$\{{({name})\}}", text)}
    used |= set(re.findall(rf"\$({name}){tail}", text))
    dangling = sorted(used - assigned - _SHELL_ENV)
    assert not dangling, (
        f"{path.name}: используются неприсвоенные переменные {dangling} — "
        f"в sh это молча подставит пустую строку")


# ── проактивные сообщения админу должны убираться ────────────────────────────

def test_startup_messages_to_admin_are_dismissible():
    """Сообщения, которых админ не заказывал, обязаны иметь чем закрыться.

    В проекте это соглашение: notifier подставляет «Скрыть» сам. Но
    bot.send_message идёт мимо него — и предупреждения preflight приходили без
    единой кнопки и висели в чате навсегда.
    """
    main = "".join(p.read_text(encoding="utf-8")
                   for p in sorted((SCRIPT.parent / "awgbot" / "runtime" / "main").glob("*.py")))
    calls = re.findall(r"bot\.send_message\((.*?)\)\n", main, re.S)
    naked = [c for c in calls if "reply_markup" not in c]
    assert not naked, (
        "прямая отправка админу без клавиатуры — такое сообщение нечем убрать:\n"
        + "\n".join(c.strip()[:90] for c in naked)
        + "\nИспользуй notifier.notify_one — он подставит «Скрыть» сам.")


# ── systemd-юнит ──────────────────────────────────────────────────────────────

def return_part(script: str, tmp_path: Path) -> str:
    """Журнал возврата (install/lib/prevreturn.sh), на который опираются restore_prev_code и ловушки
    возврата, — целиком, с каталогом состояния во временном; плюс его опоры из скрипта."""
    lib = (Path(__file__).resolve().parents[3] / "install" / "lib" / "prevreturn.sh").read_text(encoding="utf-8")
    return "\n".join([f'UPDATE_ROOT_DIR="{tmp_path}/state"; mkdir -p "$UPDATE_ROOT_DIR"', lib,
                      _extract_func(script, "tree_version"), _extract_func(script, "restore_sync")])


def update_plan() -> str:
    """План первой половины обновления (вид update) к моменту копирования нового кода: прежний код уже в
    $UPDATE_PREV, строка step moved легла — ловушка первой половины возвращает по нему (с return_part)."""
    return ('PREV_RETURN="${PREV_RETURN:-$UPDATE_ROOT_DIR/prev-return}"; PD_LINK=""; '
            'prev_return_head_put update "$(tree_version "$INSTALL_DIR")" "$(tree_version "$UPDATE_PREV")" '
            '"$UPDATE_PREV" "" 0 "" && prev_return_step step moved; PR_FIRST=1')


def _extract_func(text: str, name: str) -> str:
    """Тело bash-функции из скрипта: от `name() {` до `}` в первой колонке."""
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    assert m, f"в awg-bot.sh нет функции {name}()"
    return m.group(0)


def _render_unit(tmp_path, script: str, role: str = "server", which: str = "UNIT_PATH") -> str:
    """Прогоняет НАСТОЯЩУЮ install_unit из awg-bot.sh и возвращает юнит (`which` — глобальная его пути).

    Не грепаем исходник, а рендерим: проверять надо то, что доедет до systemd,
    вместе с подстановками и heredoc'ом.
    """
    import subprocess

    put_core_env(tmp_path / "etc", role)
    unit = tmp_path / "awg-bot.service"

    harness = "\n".join([
        "set -euo pipefail",
        f'UNIT_PATH="{unit}"', core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        'INSTALL_DIR="/opt/awg-bot"', 'SELF_LINK="/usr/local/bin/awg-bot"',
        'DATA_DIR="/var/lib/awg-bot"',
        "log() { :; }", "warn() { :; }", "systemctl() { :; }",
        core_funcs(script),
        _extract_func(script, "install_role"),
        _extract_func(script, "is_gateway_role"),
        _extract_func(script, "agent_env"),
        _extract_func(script, "agent_sandbox"),
        _extract_func(script, "install_unit"),
        _extract_func(script, "guard_unit"),
        _extract_func(script, "guard_include_drop"),
        _extract_func(script, "gw_guard_unit"),
        "install_unit",
    ])
    r = subprocess.run(["bash", "-c", harness], capture_output=True,
                       text=True, errors="replace")
    assert r.returncode == 0, r.stderr
    if which == "UNIT_PATH":
        return unit.read_text(encoding="utf-8")
    return (tmp_path / core_value(which).lstrip("/")).read_text(encoding="utf-8")


def test_unit_requires_no_foreign_service(tmp_path, script):
    """Жёсткая зависимость от чужого сервиса вредна дважды: его нельзя удалить
    (юнит перестанет стартовать) и его падение утащит за собой бота. Юнит
    переписывается на каждом update — значит правка руками не живёт, чинить
    надо здесь."""
    unit = _render_unit(tmp_path, script)
    assert not [ln for ln in unit.splitlines() if ln.startswith(("Requires=", "BindsTo="))], unit
    # остальное на месте — не сломали шаблон, вырезая строки
    assert "After=network-online.target" in unit
    assert "Wants=network-online.target" in unit
    assert 'ExecStart="/opt/awg-bot/venv/bin/python" -m awgbot bot' in unit
    assert "WantedBy=multi-user.target" in unit


def test_gateway_host_service_wants_the_plumbing_unit_without_waiting_for_it(tmp_path, script):
    """Таблицу awg_gw_guard ставит юнит обвязки, и живёт она только в ядре:
    после ребута её восстанавливает он же, теперь ещё и дождавшись аплинка.
    Порядка за обвязкой нет: попытка идёт до четверти часа, и служба хоста, агент
    и бот стояли бы за ней в очереди — а через них её и чинят; первую проверку
    до таблицы («таблицы нет, шлюз открыт пользователям туннеля») не даёт агент,
    дожидаясь обвязки первым тактом монитора. Requires не ставим: не отработавшая
    обвязка не должна уносить службу хоста. Агент — после службы хоста."""
    unit = _render_unit(tmp_path, script, role="gateway", which="CORE_UNIT_PATH")
    assert "After=network-online.target\n" in unit + "\n"
    assert "awg-link-gw.service" not in next(ln for ln in unit.splitlines() if ln.startswith("After=")).split()
    assert "Wants=network-online.target awg-link-gw.service" in unit
    assert "Requires=awg-link-gw.service" not in unit
    agent = _render_unit(tmp_path, script, role="gateway", which="AGENT_UNIT_PATH")
    assert "awg-core.service" in next(ln for ln in agent.splitlines() if ln.startswith("After=")).split()


def test_main_bot_unit_knows_nothing_about_gateway_plumbing(tmp_path, script):
    assert "awg-link-gw" not in _render_unit(tmp_path, script)


# ── обновление: вторая половина обязана идти новым кодом ─────────────────────

_POST_UPDATE_STEPS = ("build_venv", "install_unit", "seed_conf")


def test_update_hands_off_to_the_new_script(script):
    """Шаги, зависящие от версии, должны исполняться НОВЫМ скриптом.

    Bash держит функции в памяти с момента разбора файла. cmd_update подменяет
    awg-bot.sh на диске, но в своём процессе продолжает звать старые
    install_unit/seed_conf — правка этих функций не может применить сама себя и
    молчит ещё одно обновление. Так юнит однажды остался с устаревшей зависимостью на
    сервере, уже переехавшем на host-режим: фикс уехал, а файл не изменился.
    """
    upd = _extract_func(script, "cmd_update")
    # шаги окружения — общей функцией второй половины
    post = _extract_func(script, "cmd_post_update") + _extract_func(script, "update_env_steps")
    assert re.search(r"^\s*update_env_steps\s*$", _extract_func(script, "cmd_post_update"), re.M)

    for step in _POST_UPDATE_STEPS:
        assert re.search(rf"^\s*{step}\b", post, re.M), \
            f"{step} должен вызываться в cmd_post_update"
        assert not re.search(rf"^\s*{step}\b", upd, re.M), (
            f"{step} вызывается в cmd_update — то есть СТАРОЙ версией. "
            f"Перенеси после передачи управления новому скрипту.")

    assert re.search(r'^\s*(?:AWG_UPDATE_THEN_JOIN="[^"]*" )?exec "\$INSTALL_DIR/awg-bot\.sh" __post_update', upd, re.M), \
        "cmd_update обязан передать управление новому скрипту через exec"


def test_post_update_verb_is_dispatched(script):
    """Скрытый глагол без ветки в case → обновление обрывается на полпути:
    код уже подменён, сервис остановлен, а вторая половина не выполнится."""
    assert re.search(r"^\s*__post_update\)\s+then_join_hold;\s+cmd_post_update", script, re.M)


# ── поставка: скрипты обязаны быть исполняемыми ──────────────────────────────

@pytest.mark.parametrize("path", _SCRIPTS, ids=lambda p: p.name)
def test_shell_scripts_are_executable(path: Path):
    """Скрипт без бита исполнения доезжает до сервера и отвечает «command not
    found» — в момент, когда его запускают.

    Проверяем режим в ИНДЕКСЕ git, а не на диске: именно он определяет, что
    получит человек после клона, и именно он разъехался у harden_firewall.sh
    (100644 против 100755 у соседей). Дерево не под git (выгрузка `git archive` на
    стенде) — режим на диске: архив несёт режимы дерева.
    """
    import subprocess

    rel = path.relative_to(SCRIPT.parent)
    if not (SCRIPT.parent / ".git").exists():
        assert path.stat().st_mode & 0o111 == 0o111, f"{rel}: нет бита исполнения"
        return
    out = subprocess.run(["git", "ls-files", "-s", str(rel)],
                         cwd=SCRIPT.parent, capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.strip(), f"{rel} не в индексе git"
    mode = out.stdout.split()[0]
    assert mode == "100755", f"{rel}: режим {mode}, нужен 100755 (chmod +x и закоммить)"


# ── обновление: копии обвязки в /usr/local/sbin ──────────────────────────────

_DELIVERY_GW = "#!/bin/sh\n# обвязка шлюза из поставки\n"
_DELIVERY_HOST = "#!/bin/sh\n# обвязка ВПС из поставки\n"
_OLD = 1_600_000_000            # заведомо прошлое время правки копии


_SBIN_COPIES = {"gateway": ("routing-gw-setup.sh",),
                "server": ("routing-host-setup.sh", "routing-link-setup.sh")}


def _delivery(name: str) -> str:
    return {"routing-gw-setup.sh": _DELIVERY_GW,
            "routing-host-setup.sh": _DELIVERY_HOST}.get(name, f"#!/bin/sh\n# {name} из поставки\n")


def _run_autostart(tmp_path, script: str, *, role: str,
                   gw_copy: str | None = None, host_copy: str | None = None,
                   copies: dict[str, str] | None = None, mode: int = 0o755):
    """Прогоняет НАСТОЯЩУЮ ensure_host_autostart и отдаёт (вывод, каталог sbin).

    Пути /usr/local/sbin и /etc/systemd/system в теле функции абсолютные —
    подменяем их временными каталогами, иначе тест правил бы машину, на которой
    идёт прогон. Всё остальное настоящее: и сравнение cmp, и install.
    copies — прочие копии в sbin (имя → текст).
    """
    import os
    import subprocess

    tmp_path.mkdir(parents=True, exist_ok=True)
    sbin = tmp_path / "sbin"; sbin.mkdir()
    units = tmp_path / "units"; units.mkdir()
    inst = tmp_path / "opt"; (inst / "install").mkdir(parents=True)
    for name in {n for names in _SBIN_COPIES.values() for n in names}:
        (inst / "install" / name).write_text(_delivery(name), encoding="utf-8")
    have = {"routing-gw-setup.sh": gw_copy, "routing-host-setup.sh": host_copy, **(copies or {})}
    for name, body in have.items():
        if body is None:
            continue
        p = sbin / name
        p.write_text(body, encoding="utf-8"); p.chmod(mode)
        os.utime(p, (_OLD, _OLD))
    put_core_env(tmp_path / "etc", role)
    (tmp_path / "etc" / "agent").mkdir(parents=True)
    (tmp_path / "etc" / "agent" / "network.yaml").write_text('awg:\n  interface: "awg0"\n', encoding="utf-8")

    body = ("\n".join(_extract_func(script, f) for f in ("sbin_copies", "sbin_copy_sync", "ensure_host_autostart"))
            .replace("/usr/local/sbin", str(sbin))
            .replace("/etc/systemd/system", str(units)))
    harness = "\n".join([
        "set -uo pipefail",
        etc_globals(tmp_path, etc=tmp_path / "etc"), f'INSTALL_DIR="{inst}"', core_globals(tmp_path),
        "ok() { echo \"ok: $*\"; }", "warn() { echo \"warn: $*\"; }",
        # реальный systemctl тут нечего делать: юниты этой ветки не трогаются
        "systemctl() { case \"$1\" in is-enabled) echo enabled ;; esac; return 0; }",
        _extract_func(script, "part_owner"), _extract_func(script, "part_run"), _extract_func(script, "part_read"),
        _extract_func(script, "yaml_get_in"), core_funcs(script),
        _extract_func(script, "install_role"),
        _extract_func(script, "is_gateway_role"),
        body,
        "ensure_host_autostart",
    ])
    r = subprocess.run(["bash", "-c", harness], capture_output=True, text=True,
                       errors="replace")
    assert r.returncode == 0, r.stderr
    return r.stdout, sbin


def test_update_on_the_gateway_refreshes_the_plumbing_copy(tmp_path, script):
    """Копию routing-gw-setup.sh в /usr/local/sbin выполняет awg-link-gw.service
    при каждой загрузке, а кладёт её бандл с ВПС. Пока обновление агента её не
    трогало, исправление обвязки, приехавшее в поставке, доезжало до шлюза
    только перевыпуском конфигурации — то есть походом к шлюзе.
    """
    out, sbin = _run_autostart(tmp_path, script, role="gateway",
                               gw_copy="#!/bin/sh\n# версия времён бандла\n")
    copy = sbin / "routing-gw-setup.sh"
    assert copy.read_text(encoding="utf-8") == _DELIVERY_GW, "копия осталась старой"
    assert copy.stat().st_mode & 0o777 == 0o755, "копию запускает юнит — нужен бит исполнения"
    assert "routing-gw-setup.sh" in out and "ok:" in out, "молчаливое обновление не найти в журнале"


def test_gateway_without_a_plumbing_copy_gets_none(tmp_path, script):
    """Нет копии — значит обвязку на этой машине не разворачивали (агент стоит,
    бандл не применяли). Положить файл сейчас значит оставить в /usr/local/sbin
    скрипт, который никто не звал и который расходится с тем, что применит
    первый же бандл."""
    out, sbin = _run_autostart(tmp_path, script, role="gateway")
    assert not (sbin / "routing-gw-setup.sh").exists(), "обвязка появилась там, где её не ставили"


def test_matching_plumbing_copy_is_left_alone(tmp_path, script):
    """Совпала — не трогаем: переустановка на каждом обновлении меняла бы время
    файла и мешала понять, когда обвязка действительно менялась."""
    out, sbin = _run_autostart(tmp_path, script, role="gateway", gw_copy=_DELIVERY_GW)
    copy = sbin / "routing-gw-setup.sh"
    assert int(copy.stat().st_mtime) == _OLD, "файл переписали без нужды"
    assert "routing-gw-setup.sh" not in out, "сообщили об обновлении, которого не было"


@pytest.mark.parametrize("mode", [0o644, 0o777, 0o4755])
def test_a_matching_copy_with_a_broken_mode_gets_0755_without_a_rewrite(tmp_path, script, mode):
    """Содержимое совпало, а режим сбит: без бита исполнения юнит при загрузке
    копию не запустит (обвязка не встанет после ребута), 0777 — копию, которую
    выполняет root, правит кто угодно. Совпавшее содержимое прежде значило
    «менять нечего» — режим оставался сбитым навсегда."""
    out, sbin = _run_autostart(tmp_path, script, role="gateway", gw_copy=_DELIVERY_GW, mode=mode)
    copy = sbin / "routing-gw-setup.sh"
    assert copy.stat().st_mode & 0o7777 == 0o755, oct(copy.stat().st_mode)
    assert int(copy.stat().st_mtime) == _OLD and copy.read_text(encoding="utf-8") == _DELIVERY_GW, "файл переписан"
    assert "права копии" in out and "routing-gw-setup.sh" in out, out
    assert "обновлена копия /usr/local/sbin/routing-gw-setup.sh" not in out, out


def test_roles_do_not_touch_each_others_plumbing(tmp_path, script):
    """У ВПС своя копия обвязки, у шлюза своя. Роль main обязана обновлять
    routing-host-setup.sh и не лезть в шлюзовую — иначе на сервере появляется
    скрипт чужой стороны, который однажды кто-нибудь запустит."""
    out, sbin = _run_autostart(tmp_path, script, role="server",
                               gw_copy="#!/bin/sh\n# чужая версия\n",
                               host_copy="#!/bin/sh\n# версия времён установки\n")
    assert (sbin / "routing-host-setup.sh").read_text(encoding="utf-8") == _DELIVERY_HOST
    assert (sbin / "routing-gw-setup.sh").read_text(encoding="utf-8") == "#!/bin/sh\n# чужая версия\n"
    # и наоборот: шлюз не переустанавливает обвязку ВПС
    out, sbin = _run_autostart(tmp_path / "gw", script, role="gateway",
                               gw_copy=_DELIVERY_GW,
                               host_copy="#!/bin/sh\n# версия времён установки\n")
    assert (sbin / "routing-host-setup.sh").read_text(encoding="utf-8") == "#!/bin/sh\n# версия времён установки\n"


@pytest.mark.parametrize("role", ["gateway", "server"])
def test_update_refreshes_every_script_copy_of_the_role(tmp_path, script, role):
    """Копии скриптов обвязки роли в sbin выполняют юниты после загрузки, а кладёт
    их развёртывание. Обновление, которое их не трогает, оставляет после ребута
    старую копию; освежаются все копии роли, что уже лежат в sbin."""
    stale = "#!/bin/sh\n# копия времён развёртывания\n"
    out, sbin = _run_autostart(tmp_path, script, role=role,
                               copies={n: stale for n in _SBIN_COPIES[role]})
    for name in _SBIN_COPIES[role]:
        copy = sbin / name
        assert copy.read_text(encoding="utf-8") == _delivery(name), f"{name}: копия осталась старой"
        assert copy.stat().st_mode & 0o777 == 0o755, f"{name}: копию запускает юнит — нужен бит исполнения"
        assert f"ok: обновлена копия {sbin}/{name}" in out, out


@pytest.mark.parametrize("role", ["gateway", "server"])
def test_update_puts_no_script_copy_that_was_never_deployed(tmp_path, script, role):
    """Обвязку роли тут не разворачивали — в sbin её копий нет, и обновление
    их не создаёт."""
    out, sbin = _run_autostart(tmp_path, script, role=role)
    assert not any((sbin / n).exists() for n in _SBIN_COPIES[role]), sorted(p.name for p in sbin.iterdir())


def test_script_copies_are_the_ones_uninstall_and_wipe_take_down(script):
    """Набор копий для обновления и отката (sbin_copies) — тот же, что снимают
    хвост uninstall и снос установщиком: каждый скрипт поставки, чью копию в
    /usr/local/sbin они убирают, освежается и возвращается вместе с кодом.
    Скрипт, забытый в одном из списков, после обновления жил бы старой копией
    до ребута и дальше."""
    from tests5.scripts._parts import CLI, INSTALLER, _func
    install = SCRIPT.parent / "install"
    listed = set()
    for role in ("gateway", "server"):
        listed |= set(_SBIN_COPIES[role])
    body = _extract_func(script, "sbin_copies")
    assert all(n in body for n in listed), body
    for where in (_func(CLI, "cmd_post_uninstall"), _func(INSTALLER, "wipe_previous")):
        removed = set(re.findall(r"/usr/local/sbin/([\w.-]+\.sh)", where))
        ours = {n for n in removed if (install / n).is_file()}
        assert ours == listed, f"расходятся: {sorted(ours ^ listed)}"


def test_script_copies_follow_the_config_check(script):
    """Автозагрузка и копии скриптов — последним шагом окружения, после досева настроек:
    отказ любого шага раньше откатывает код, и копии новой версии, положенные раньше, были
    бы лишней работой отката (а прежде откат возвращал только одну из них)."""
    steps = _extract_func(script, "update_env_steps")
    assert steps.index("seed_conf") < steps.index("ensure_host_autostart")
    assert steps.rstrip("}\n ").endswith("ensure_host_autostart"), steps


def test_update_stops_the_service_only_when_nothing_can_fail_anymore(script):
    """Распаковка, проверка состава и сборка ядра — до systemctl stop: отказ
    там раньше оставлял сервис остановленным. Ловушка — сразу за планом возврата, до останова: выход
    посреди останова тоже возвращает по плану; прежний код в стороне, а не под ножом: отказ
    копирования возвращает его."""
    upd = _extract_func(script, "cmd_update")
    stop = upd.index("parts_stop")
    assert upd.index("tar xzf") < stop and upd.index("awg-kernel-install.sh") < stop
    assert "--no-same-owner" in upd and 'chown -R root:root "$src"' in upd, "владелец из архива — uid сборочной машины"
    assert upd.index("prev_return_head_put update") < upd.index("rescue_arm update_rescue") < stop \
        < upd.index('cp -a "$src"/.')
    assert upd.index("trap - EXIT") < upd.index('exec "$INSTALL_DIR/awg-bot.sh" __post_update')
    assert "systemctl start" not in upd, "поднимать сервис после отказа — дело ловушки"


def test_update_rescue_puts_the_previous_code_back_and_starts_the_service(script, tmp_path):
    import subprocess
    inst = tmp_path / "opt"; inst.mkdir()
    (inst / "venv").mkdir(); (inst / "venv" / "keep").write_text("", encoding="utf-8")
    prev = inst / ".prev-code"; prev.mkdir()
    (prev / "awg-bot.sh").write_text("old", encoding="utf-8")
    (prev / "awgbot").mkdir(); (prev / "awgbot" / "__main__.py").write_text("# old\n", encoding="utf-8")
    (prev / ".env.example").write_text("old", encoding="utf-8")
    (inst / "awg-bot.sh").write_text("new-half", encoding="utf-8")
    upd_tmp = tmp_path / "upd"; upd_tmp.mkdir()
    log = tmp_path / "log"
    prog = (
        f'INSTALL_DIR="{inst}"; UPDATE_PREV="{prev}"; UPDATE_TMP="{upd_tmp}"\n'
        'warn() { echo "WARN $*"; }\n'
        f'systemctl() {{ echo "systemctl $*" >> "{log}"; }}\n'
        + parts_life(script) + "\n" + return_part(script, tmp_path) + "\n"
        + _extract_func(script, "restore_prev_code") + "\n"
        + _extract_func(script, "update_rescue")
        + "\n" + update_plan() + "\nfalse; update_rescue; echo RC=$?\n"
    )
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    assert (inst / "awg-bot.sh").read_text(encoding="utf-8") == "old", "прежний код не вернулся"
    assert (inst / ".env.example").exists() and (inst / "venv" / "keep").exists()
    assert not prev.exists() and not upd_tmp.exists()
    assert log.read_text(encoding="utf-8").splitlines() == ["systemctl start awg-agent", "systemctl is-enabled --quiet awg-bot",
                                                            "systemctl start awg-bot"]


# ── окружение рядом с рабочим и откат обновления целиком ─────────────────────

def _venv_prog(script: str, inst, body: str) -> str:
    """Функции окружения из НАСТОЯЩЕГО awg-bot.sh; python — заглушка: «создать
    venv» — каталог с bin/python, «pip» — запись в журнал или отказ по FAIL_PIP."""
    return "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; PYBIN="$INSTALL_DIR/sys-python"',
        "log() { :; }; warn() { :; }; die() { echo \"DIE $*\"; exit 1; }",
        _extract_func(script, "venv_build_next"), _extract_func(script, "venv_switch"),
        _extract_func(script, "venv_path_ok"), _extract_func(script, "venv_rollback"),
        _extract_func(script, "venv_prune"), _extract_func(script, "build_venv"),
        body,
    ])


def _fake_python(path, log):
    """Интерпретатор-заглушка: -m venv DIR создаёт каталог с собой же внутри,
    -m pip пишет в журнал (или падает, если есть FAIL_PIP), -c — версия."""
    path.write_text(
        "#!/bin/bash\n"
        'if [[ "$1" == "-m" && "$2" == "venv" ]]; then mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; exit 0; fi\n'
        'if [[ "$1" == "-m" && "$2" == "pip" ]]; then [[ -e "${FAIL_PIP:-/nonexistent}" ]] && exit 1; '
        f'echo "pip $(dirname $(dirname $0))" >> "{log}"; exit 0; fi\n'
        'if [[ "$1" == "-c" ]]; then echo "(3, 12)"; exit 0; fi\n', encoding="utf-8")
    path.chmod(0o755)


def test_a_failed_pip_leaves_the_working_environment_untouched(script, tmp_path):
    """pip отказал — рабочее окружение как было: ссылка не тронута, новый
    каталог убран. Раньше pip апгрейдил живой venv на месте."""
    import subprocess
    inst = tmp_path / "opt"; inst.mkdir(); log = tmp_path / "pip.log"
    _fake_python(inst / "sys-python", log)
    (inst / "venv" / "bin").mkdir(parents=True); _fake_python(inst / "venv" / "bin" / "python", log)
    (inst / "venv" / "marker").write_text("old", encoding="utf-8")
    flag = tmp_path / "fail"; flag.write_text("", encoding="utf-8")
    r = subprocess.run(["bash", "-c", _venv_prog(script, inst, "build_venv")], capture_output=True, text=True,
                       timeout=20, env={"PATH": "/usr/bin:/bin", "FAIL_PIP": str(flag)})
    assert "DIE" in r.stdout and r.returncode != 0
    assert (inst / "venv").is_dir() and not (inst / "venv").is_symlink(), "рабочее окружение отодвинуто при отказе"
    assert (inst / "venv" / "marker").read_text(encoding="utf-8") == "old"
    assert not any((inst / ".venvs").glob("2*")), "полусобранный каталог остался"


def test_an_update_switches_by_link_and_rolls_back_to_the_previous_environment(script, tmp_path):
    """Обновление: ссылка venv — на новый каталог рядом; откат возвращает её на
    прежний; доведённое обновление оставляет одно окружение."""
    import subprocess
    inst = tmp_path / "opt"; inst.mkdir(); log = tmp_path / "pip.log"
    _fake_python(inst / "sys-python", log)
    old = inst / ".venvs" / "A"; (old / "bin").mkdir(parents=True); _fake_python(old / "bin" / "python", log)
    (old / "marker").write_text("old", encoding="utf-8")
    (inst / "venv").symlink_to(old)
    env = {"PATH": "/usr/bin:/bin", "AWG_IN_UPDATE": "1"}
    r = subprocess.run(["bash", "-c", _venv_prog(script, inst, "build_venv; venv_rollback")],
                       capture_output=True, text=True, timeout=20, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (inst / "venv").resolve() == old.resolve(), "откат не вернул ссылку на прежнее окружение"
    assert "pip " + str(inst / ".venvs") in log.read_text(encoding="utf-8"), "pip шёл не в новый каталог"
    r = subprocess.run(["bash", "-c", _venv_prog(script, inst, "build_venv; venv_prune")],
                       capture_output=True, text=True, timeout=20, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (inst / "venv").is_symlink() and (inst / "venv").resolve() != old.resolve()
    left = [d for d in (inst / ".venvs").iterdir() if d.name != ".prev"]
    assert left == [(inst / "venv").resolve()], left


def test_an_environment_directory_instead_of_the_link_is_refused_untouched(script, tmp_path):
    """venv — каталог, а не ссылка: ln -sfn положил бы ссылку внутрь него. Отказ
    до любой правки — каталог как был, прежней цели не записано."""
    import subprocess
    inst = tmp_path / "opt"; inst.mkdir(); log = tmp_path / "pip.log"
    _fake_python(inst / "sys-python", log)
    (inst / "venv" / "bin").mkdir(parents=True); _fake_python(inst / "venv" / "bin" / "python", log)
    (inst / "venv" / "marker").write_text("old", encoding="utf-8")
    before = sorted(p.relative_to(inst / "venv") for p in (inst / "venv").rglob("*"))
    r = subprocess.run(["bash", "-c", _venv_prog(script, inst, "build_venv")], capture_output=True, text=True,
                       timeout=20, env={"PATH": "/usr/bin:/bin", "AWG_IN_UPDATE": "1"})
    assert r.returncode != 0
    assert f"DIE {inst}/venv — каталог, а не ссылка на окружение: такую установку обновление не ведёт" in r.stdout, \
        r.stdout + r.stderr
    assert (inst / "venv").is_dir() and not (inst / "venv").is_symlink()
    assert sorted(p.relative_to(inst / "venv") for p in (inst / "venv").rglob("*")) == before
    assert (inst / "venv" / "marker").read_text(encoding="utf-8") == "old"
    assert not (inst / ".venvs" / ".prev").exists()


def _rescue(script, tmp_path, before: str):
    """Настоящая post_update_rescue после команды `before` (её код — код ловушки):
    прежний код в .prev-code, прежнее окружение в .venvs/.prev; systemctl и
    core_stop пишут журнал с отметкой, чей код лежит в каталоге установки в
    момент вызова; метка итога — в каталог данных теста."""
    import subprocess
    inst = tmp_path / "opt"; inst.mkdir()
    data = tmp_path / "data"; data.mkdir()
    old_env = inst / ".venvs" / "A"; old_env.mkdir(parents=True)
    new_env = inst / ".venvs" / "B"; new_env.mkdir()
    (inst / "venv").symlink_to(new_env)
    (inst / ".venvs" / ".prev").write_text(str(old_env) + "\n", encoding="utf-8")
    prev = inst / ".prev-code"; prev.mkdir(); (prev / "awg-bot.sh").write_text("old", encoding="utf-8")
    (prev / "awgbot").mkdir(); (prev / "awgbot" / "__main__.py").write_text("# old\n", encoding="utf-8")
    (inst / "awg-bot.sh").write_text("new", encoding="utf-8")
    log = tmp_path / "log"
    whose = f'[$(cat "{inst}/awg-bot.sh")]'
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; AWG_UPDATE_PREV="{prev}"', parts_life(script), return_part(script, tmp_path),
        f'DATA_DIR="{data}"; UPDATE_ABORTED="{data}/update-aborted"',
        'warn() { echo "WARN $*"; }',
        # остановленные части стоят: вопросы о состоянии — «не работает», в журнал не идут
        f'systemctl() {{ case "$1" in is-active) return 3 ;; show) return 0 ;; esac; echo "systemctl $* {whose}" >> "{log}"; }}',
        f'core_stop() {{ echo "core_stop {whose}" >> "{log}"; }}',
        _extract_func(script, "venv_path_ok"), _extract_func(script, "venv_rollback"),
        _extract_func(script, "restore_prev_code"), _extract_func(script, "update_work_drop"),
        _extract_func(script, "post_update_rescue"), _extract_func(script, "update_aborted_mark"),
        f"{before}; post_update_rescue",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10,
                       env={"PATH": "/usr/bin:/bin"})
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, inst, prev, old_env, calls


def test_post_update_rescue_brings_back_the_old_code_and_environment(script, tmp_path):
    """Отказ во второй половине: прежний код из .prev-code и прежнее
    окружение — на место, сервис поднят. Сбой мог случиться и после запуска
    сервиса (последние шаги второй половины): бот и core останавливаются ДО
    смены кода. Иначе живой core работал бы образом нового кода в памяти поверх
    откаченного, а бот — новым кодом поверх прежнего."""
    r, inst, prev, old_env, calls = _rescue(script, tmp_path, "false")
    assert "возвращаю прежнюю версию" in r.stdout, r.stdout + r.stderr
    assert (inst / "awg-bot.sh").read_text(encoding="utf-8") == "old" and not prev.exists()
    assert (inst / "venv").resolve() == old_env.resolve(), "окружение не вернулось"
    assert calls == ["systemctl stop awg-bot [new]", "systemctl stop awg-agent [new]", "core_stop [new]",
                     "systemctl start awg-agent [old]", "systemctl is-enabled --quiet awg-bot [old]",
                     "systemctl start awg-bot [old]"], \
        f"порядок ловушки: стоп бота, агента и core на новом коде, старт агента и бота на прежнем: {calls}"


def test_a_clean_second_half_takes_its_trap_off_itself(script):
    """Ловушка по коду выхода не решает (сигнал без обработчика давал ей 0): удачный конец второй половины
    снимает её сам — иначе каждое удачное обновление роняло бы core и бота. Выход с успехом под взведённой
    ловушкой — только эти два конца."""
    body = _extract_func(script, "cmd_post_update")
    armed = body.index("rescue_arm post_update_rescue")
    assert armed < body.index("update_post_mark")
    assert body.count("trap - EXIT") == 2
    assert body.index("trap - EXIT") < body.index('die "запусти: sudo awg-bot reconfigure"')
    assert body.rindex("trap - EXIT") < body.index('ok "Обновление завершено."')
    assert not re.search(r"\bexit 0\b", body[armed:body.rindex("trap - EXIT")])


# ── откат ниже 3.3.0: таблица адресов в туннеле ──────────────────────────────

def test_the_tunnel_address_table_goes_on_uninstall(script):
    assert "nft delete table inet awg_lan_map" in _extract_func(script, "cmd_post_uninstall")
