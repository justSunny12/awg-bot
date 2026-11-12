"""
Облегчённый визард установки: один вопрос, опознание админа кодом, файервол
одной строкой, конфигурация первого устройства в терминал (ROADMAP п.8).

Установщик запускают ровно один раз, на чужом хосте, и ошибка в нём видна
только там. Проверяем чтением то, что чтением проверяется.
"""
from __future__ import annotations

import pathlib
import re
from pathlib import Path

import pytest

from tests.botscript import flat

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


# ── вопросы визарда ──────────────────────────────────────────────────────────

def test_fresh_install_asks_nothing_about_topology(script):
    """Адрес, имя сервера и таймзона берутся сами: порт с подсетью уже записал
    ensure_awg_server, остальное правится в боте. --advanced возвращает старый
    визард целиком."""
    first = script.split('if [[ "$first_run" -eq 1 ]]; then', 1)[1].split("setup_secrets", 1)[0]
    assert "configure_topology_auto" in first and 'ADVANCED" == "1"' in first
    auto = script.split("configure_topology_auto() {", 1)[1].split("\n}\n", 1)[0]
    assert "ask " not in auto, "в автоматическом пути не должно быть вопросов"
    assert "ip route get" in auto and "timedatectl" in auto


def test_backup_encryption_is_not_asked_in_the_wizard(script):
    """Экран шифрования бэкапов есть в боте. В визарде это был бы вопрос ровно
    там, где человек ещё не знает, что такое бэкап этого бота."""
    body = script.split("setup_secrets() {", 1)[1].split("\n}\n", 1)[0]
    questions = [m.group(0) for m in re.finditer(r'(?:confirm|ask \w+) "[^"]+"', body)]
    assert questions, "секреты без единого вопроса — визард сломан"
    assert all(("BOT_TOKEN" in q) or ("ADMIN_ID" in q) or ("Telegram ID" in q) for q in questions), \
        f"в setup_secrets лишние вопросы: {questions}"


def test_admin_is_identified_by_a_code_with_a_manual_fallback(script):
    """Числовой Telegram ID у человека под рукой не лежит — за ним идут к
    стороннему боту. На основном пути визард ID не спрашивает: опознание кодом
    через самого Telegram. Ручной вопрос остаётся запасным — под --advanced и
    когда код не дождались (Ctrl+C, нет сети)."""
    body = script.split("setup_secrets() {", 1)[1].split("\n}\n", 1)[0]
    assert "pair_admin" in body
    assert "@userinfobot" in body, "ручной запасной путь убирать нельзя"
    assert body.index('ADVANCED" != "1"') < body.index("pair_admin") < body.index("@userinfobot")
    pair = script.split("pair_admin() {", 1)[1].split("\n}\n", 1)[0]
    assert "BOT_TOKEN=" in pair and "tools.pair" in pair
    assert 'sed -nE' in pair and "ADMIN_ID=" in pair


def test_firewall_is_one_question_with_three_answers(script):
    """«y / свой список / N», и ответ уже подставлен: адрес подключения система
    знает сама."""
    body = script.split("optional_steps() {", 1)[1].split("\n}\n", 1)[0]
    assert "SSH_CONNECTION" in body
    assert "[y / свой список адресов / N]" in body
    assert "--allow" in body and "--yes" in body, "мастер не должен переспрашивать"
    assert "--rollback-seconds 900" in body, "во время установки трёх минут мало"
    assert "read -r -p" in body and "/dev/tty" in body, "вопрос должен работать и в пайпе"


def test_first_device_is_printed_after_a_successful_start(script):
    """Telegram у человека может не открываться — он ровно за этим ставит VPN.
    Установка, кончающаяся словами «остальное в боте», оставляла бы его без
    способа туда попасть."""
    first = script.split('if [[ "$first_run" -eq 1 ]]; then', 1)[1].split("\n    else\n", 1)[0]
    assert "cmd_first_device" in first
    assert first.index('svc_state" == "active"') < first.index("cmd_first_device")
    assert "first-device) cmd_first_device" in script, "глагол не диспетчеризован"


# ── применение правил файервола: подтверждение в чате, а не в SSH ────────────

# Поведение таймера и отката проверяется вызовами — tests/unit/test_firewall_cli.py.

def test_chat_buttons_match_what_the_bot_handles():
    """Кнопка из другого процесса обязана попасть в тот же обработчик, что и
    кнопка, нарисованная ботом: разойдись формат — нажатие уходит в никуда."""
    from awgbot.bot.callbacks import SetCB
    from awgbot.runtime.fwterm import fw_cb as _fw_cb
    # Бот эти кнопки больше не рисует (из чата таймера нет), но их колбэки
    # по-прежнему ведёт _firewall_action по ключам confirm / rollback.
    assert _fw_cb("confirm") == SetCB(sec="fw", act="do", key="confirm").pack()
    assert _fw_cb("rollback") == SetCB(sec="fw", act="do", key="rollback").pack()


def test_tgsend_sends_html_with_one_button_per_row(monkeypatch):
    """Сломайся сериализация кнопок — сообщение про откат придёт БЕЗ них, когда
    SSH уже отрезан, и подтверждать будет нечем."""
    import json
    import urllib.parse
    import urllib.request
    from awgbot.common import config
    from awgbot.infra import tgsend
    seen: dict = {}

    class Resp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            # ответ Bot API на sendMessage — отправленное сообщение с его номером
            return b'{"ok": true, "result": {"message_id": 42, "chat": {"id": 777}}}'

    def fake_urlopen(req, timeout=None, data=None):
        seen["url"] = req.full_url
        seen["params"] = dict(urllib.parse.parse_qsl(req.data.decode()))
        return Resp()

    monkeypatch.setattr(config, "BOT_TOKEN", "123:abc")
    monkeypatch.setattr(config, "ADMIN_ID", 777)
    monkeypatch.setattr(tgsend.net4, "urlopen", fake_urlopen)
    assert tgsend.send("<b>тест</b>", buttons=[("Да", "set:fw:do:confirm:"),
                                               ("Нет", "set:fw:do:rollback:")]) is True
    assert seen["url"].endswith("/bot123:abc/sendMessage")
    p = seen["params"]
    assert p["chat_id"] == "777" and p["parse_mode"] == "HTML" and p["text"] == "<b>тест</b>"
    rows = json.loads(p["reply_markup"])["inline_keyboard"]
    assert rows == [[{"text": "Да", "callback_data": "set:fw:do:confirm:"}],
                    [{"text": "Нет", "callback_data": "set:fw:do:rollback:"}]]


def test_tgsend_swallows_network_errors(monkeypatch):
    """Отправка из установщика не должна ронять установку."""
    import urllib.error
    import urllib.request
    from awgbot.common import config
    from awgbot.infra import tgsend

    def boom(req, timeout=None, data=None):
        raise urllib.error.URLError("нет сети")

    monkeypatch.setattr(config, "BOT_TOKEN", "123:abc")
    monkeypatch.setattr(config, "ADMIN_ID", 777)
    monkeypatch.setattr(tgsend.net4, "urlopen", boom)
    assert tgsend.send("что-то") is False


def test_tgsend_never_raises_without_a_token(monkeypatch):
    """Отправка из установщика не должна ронять установку."""
    from awgbot.common import config
    from awgbot.infra import tgsend
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    assert tgsend.send("что-то") is False
    monkeypatch.setattr(config, "BOT_TOKEN", "x:y")
    monkeypatch.setattr(config, "ADMIN_ID", 0)
    assert tgsend.send("что-то") is False


# ── поставка одним архивом ───────────────────────────────────────────────────

@pytest.fixture(scope="module")
def bootstrap() -> str:
    return (ROOT / "install" / "awg-bot-install.sh").read_text(encoding="utf-8")


def test_bootstrap_runs_from_an_unpacked_delivery(bootstrap):
    """Основной путь: архив распакован во временный каталог, установщик лежит
    внутри него. Распаковывать ещё раз нечего — код берём вокруг себя."""
    assert 'UNPACK_ROOT="$(cd "$SELF_DIR/.." && pwd)"' in bootstrap
    assert '-f "$UNPACK_ROOT/awgbot/__main__.py"' in bootstrap
    assert 'cp -a "$SRC_ROOT"/. "$INSTALL_DIR"/' in bootstrap
    assert 'rm -f "$INSTALL_DIR/install/awg-bot-install.sh"' not in bootstrap, \
        "установщик остаётся в /opt: из него бот собирает поставку для шлюза"


def test_bootstrap_still_accepts_a_plain_archive(bootstrap):
    """Скрипт могли вытащить отдельно — прежний путь обязан работать."""
    assert "tar xzf \"$TGZ\" -C \"$INSTALL_DIR\"" in bootstrap
    assert "не та поставка?" in bootstrap


def test_archive_integrity_is_checked_but_never_blocks_on_network(bootstrap):
    """GitHub не ответил — ставим и говорим об этом: целостность загрузки и так
    держит TLS. Не совпало — отказываемся, но подсказываем свой путь."""
    body = bootstrap.split("verify_archive() {", 1)[1].split("\n}\n", 1)[0]
    assert "GitHub не ответил" in body and "return 0" in body
    assert "die" in body and "--skip-verify" in body
    assert "releases/tags/v$ver" in body, "сверяем с релизом ИМЕННО этой версии"


def _run_cleanup(tmp_path, what, tgz=""):
    """Прогоняет cleanup_delivery настоящим bash: это rm -rf, и проверять его
    сверкой подстрок — ровно тот случай, когда тест зелёный, а каталог снесён."""
    import subprocess
    script = flat()
    body = script.split("cleanup_delivery() {", 1)[1].split("\n}\n", 1)[0]
    prog = (
        'log(){ printf "[log] %s\\n" "$*"; }\n'
        'cleanup_delivery() {' + body + '\n}\n'
        f'cleanup_delivery "{what}" "{tgz}"\n'
    )
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True)


def test_temp_directory_is_removed(tmp_path):
    """Поставка распакована во временный каталог — после установки от неё не
    должно остаться ничего: внутри и код, и установщик, и архив с ключами."""
    d = pathlib.Path("/tmp") / f"awg-bot-install.{tmp_path.name}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "awgbot").mkdir(exist_ok=True)
    tgz = d / "awg-bot.tgz"
    tgz.write_text("архив", encoding="utf-8")
    res = _run_cleanup(tmp_path, str(d), str(tgz))
    assert res.returncode == 0, res.stderr
    assert not d.exists(), "временный каталог остался"


def test_a_home_directory_is_never_removed(tmp_path):
    """Человек мог распаковать поставку и к себе домой — удалять её там мы не
    вправе, и молчать об этом тоже нельзя.

    Каталог — в $HOME, а не в tmp_path: на Linux tmp_path лежит в /tmp
    (или /var/tmp по TMPDIR) — ровно там, где уборка сносить вправе."""
    import shutil
    import tempfile
    home = tempfile.mkdtemp(prefix=".awg-bot-test-", dir=pathlib.Path.home())
    try:
        d = pathlib.Path(home) / "awg-bot-delivery"
        assert not str(d).startswith(("/tmp/", "/var/tmp/", "/private/tmp/")), d
        (d / "awgbot").mkdir(parents=True)
        res = _run_cleanup(tmp_path, str(d))
        assert res.returncode == 0, res.stderr
        assert d.exists(), "снесли каталог вне /tmp"
        assert "не временный" in res.stdout
    finally:
        shutil.rmtree(home, ignore_errors=True)


def test_cleanup_removes_the_installer_file_and_the_archive(tmp_path):
    """Старый путь: рядом лежат скачанный установщик и архив."""
    inst = tmp_path / "awg-bot-install.sh"
    inst.write_text("#!/bin/sh\n", encoding="utf-8")
    tgz = tmp_path / "awg-bot.tgz"
    tgz.write_text("архив", encoding="utf-8")
    res = _run_cleanup(tmp_path, str(inst), str(tgz))
    assert res.returncode == 0 and not inst.exists() and not tgz.exists()


def test_cleanup_never_fails_the_installation(tmp_path):
    """Уборка идёт последним шагом уже успешной установки: её отказ не должен
    ронять результат под `set -e`."""
    res = _run_cleanup(tmp_path, str(tmp_path / "которого-нет"), str(tmp_path / "тоже-нет"))
    assert res.returncode == 0, res.stderr


# ── установка одной командой ─────────────────────────────────────────────────

def test_bootstrap_downloads_the_delivery_when_piped(bootstrap):
    """По ссылке едет не архив, а этот скрипт: curl отдаёт его в sudo bash, а
    поставку он качает себе сам. Иначе «одна команда» превращается в четыре."""
    assert "PIPED=1" in bootstrap and '-f "${BASH_SOURCE[0]:-}"' in bootstrap
    piped = bootstrap.split('if [[ "$PIPED" -eq 1', 1)[1].split("\nelif", 1)[0]
    assert "mktemp -d /tmp/awg-bot-install." in piped
    assert "curl -4 -fsSL" in piped and "tar xzf" in piped
    assert piped.count('rm -rf "$SRC_ROOT"') >= 3, "на каждом отказе временное убирается"
    assert "releases/latest/download/awg-bot.tgz" in bootstrap


def test_piped_bootstrap_hands_over_to_the_installer_from_the_delivery(bootstrap):
    """Логика установки принадлежит ПОСТАВКЕ и едет вместе с ней. Выполняйся
    на хосте установщик из ветки main, а код ставься из релиза — эти двое
    разъезжались бы молча, и отладка начиналась бы с вопроса «а чей это код?»."""
    piped = bootstrap.split('if [[ "$PIPED" -eq 1', 1)[1].split("\nelif", 1)[0]
    assert 'bash "$SRC_ROOT/install/awg-bot-install.sh"' in piped
    assert "--skip-verify" in piped, "второй запрос к API ни к чему: sha256 уже сверен"
    assert piped.index('verify_archive "$TGZ"') < piped.index('bash "$SRC_ROOT'), \
        "код из архива запускается до сверки целостности"
    assert 'PASS_ARGS[@]' in piped, "аргументы (--role gateway и прочее) обязаны доехать"
    assert '"$__a" == "$JOIN_TOKEN" ]] || PASS_ARGS+=' in bootstrap, "токен подключения уходит внутрь argv, не окружением"
    # каталог создали мы — мы и убираем, если установка сорвалась; через exec
    # ловушку не унести, а отказ бывает до того, как установщик что-то поймёт
    assert "exec bash" not in piped and "__rc" in piped
    assert piped.index("__rc=$?") < piped.index('rm -rf "$SRC_ROOT" && log')


def test_every_question_is_read_from_the_terminal():
    """stdin занят текстом скрипта: обычный read «прочитал» бы его вместо
    ответа и молча ушёл по умолчанию — с токеном бота из случайной строки кода."""
    for path in ((ROOT / "awg-bot.sh"), (ROOT / "install" / "awg-bot-install.sh")):
        src = path.read_text(encoding="utf-8")
        for line in src.splitlines():
            if not re.search(r"\bread\b.*-p ", line):
                continue
            assert "/dev/tty" in line, f"{path.name}: вопрос читает stdin, а не терминал: {line.strip()}"


def test_bootstrap_without_root_prints_the_whole_command(bootstrap):
    """Из трубы «$0» — это «bash», и совет «sudo bash» выглядел бы издевательством."""
    body = bootstrap.split('if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then', 1)[1].split("\nfi\n", 1)[0]
    assert "curl -fsSL" in body and "| sudo bash" in body
    assert 'die "нужен root: sudo $0 $*"' in body, "для файла остаётся короткий совет"


# ── шлюз: установка без единого вопроса ──────────────────────────────────────

def _gw_branch(script: str) -> str:
    return script.split('if [[ "$role" == "gateway" ]]; then', 1)[1].split("\n    fi\n", 1)[0]


def test_gateway_install_goes_through_the_join_command(script):
    """Шлюз ставится командой подключения из бота сервера: ядро, Python и
    venv, conf с ролью gateway, юнит — и `awg-bot join` (линк по токену,
    агент в режиме сопряжения, код в терминал). Токена бота и ADMIN_ID на
    шлюзе не спрашивают: их довезёт канал после кода."""
    gw = _gw_branch(script)
    join = gw.split('if [[ -n "${GW_JOIN:-}" ]]; then', 1)[1].split("\n        fi\n", 1)[0]
    for step in ("build_venv", "seed_conf", "configure_gateway", "install_unit", 'AWG_JOIN_TOKEN="$GW_JOIN" bot_tool tools.join'):
        assert step in join, step
    assert join.index("install_unit") < join.index("bot_tool tools.join"), "агент без юнита не стартует"
    # сопряжение (`--join`) исполняет core, а бот на свежем шлюзе ещё не запускался и core за собой
    # не поднимал: `install_unit` его только включает — перед инструментом core запускается явно
    assert join.index("install_unit") < join.index("core_start") < join.index("bot_tool tools.join"), \
        "сопряжение пошло бы к незапущенному core"
    assert "setup_secrets" not in join and "validate_config" not in join, "на шлюзе спрашивают секреты"
    assert gw.index("ensure_awg_kernel") < gw.index("ensure_python") < gw.index("ensure_venv_ready") \
        < gw.index('if [[ -n "${GW_JOIN:-}" ]]; then')
    assert 'GW_JOIN="${AWG_JOIN_TOKEN:-$GW_JOIN}"' in script, "токен из установщика не доходит окружением"


def test_gateway_install_without_a_command_says_exactly_what_to_do(script):
    """Тупик «нет команды» кончается путём в боте, а не советом почитать
    документацию; стоящий агент (токен в env) перенастраивается без него."""
    gw = _gw_branch(script)
    stop = gw.split('if [[ -z "$(env_get BOT_TOKEN)" ]]; then', 1)[1].split("fi", 1)[0]
    assert "нет команды подключения" in stop and "«🛰 Подключить шлюз»" in stop
    assert "Готово: бот шлюза напишет сам." in gw.split("cleanup_delivery", 2)[2]


def test_python_and_venv_are_ready_first_on_a_gateway(script):
    """Python и venv — первым делом: отказ venv (trixie без python3-venv,
    /tmp на tmpfs) — до того, как линк по токену поднят."""
    gw = _gw_branch(script)
    assert gw.index("ensure_python") < gw.index("ensure_venv_ready") < gw.index("bot_tool tools.join")
    fn = script.split("ensure_venv_ready() {", 1)[1].split("\n}\n", 1)[0]
    assert "import ensurepip" in fn and "python3-venv" in fn
    py = script.split("ensure_python() {", 1)[1].split("\n}\n", 1)[0]
    assert 'ID:-}")" == "ubuntu"' in py, "deadsnakes снова ставится на Debian"
    assert "DPkg::Lock::Timeout=120" in py


def test_update_does_not_build_twice_and_wipe_ends_cleanly(script):
    post = script.split("cmd_post_update() {", 1)[1].split("\n}\n", 1)[0]
    venv = script.split("build_venv() {", 1)[1].split("\n}\n", 1)[0]
    assert 'AWG_VENV_FRESH:-}" == "1"' in venv
    assert 'AWG_JOIN_TOKEN="$AWG_UPDATE_THEN_JOIN" exec "$SELF_PATH" join' in post, "подключение после обновления потеряно"
    wipe = post.split('warn "удаляю данные и настройки по твоему запросу…"', 1)[1].split("\n    fi\n", 1)[0]
    assert "trap - EXIT" in wipe, "«удалить данные» заканчивалось ловушкой «обновление прервалось»"


def test_the_link_script_copy_on_the_server_is_refreshed_by_updates(script):
    # копии скриптов — общим списком роли (sbin_copies); поведение — test_cli_script
    fn = script.split("ensure_host_autostart() {", 1)[1].split("\n}\n", 1)[0]
    roles = script.split("sbin_copies() {", 1)[1].split("\n}\n", 1)[0]
    assert "for _n in $(sbin_copies); do" in fn and 'sbin_copy_sync "$_n"' in fn
    assert "routing-link-setup.sh" in roles.split("else", 1)[1]
