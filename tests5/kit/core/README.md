# Обвязка тестов службы хоста (`tests5/kit/core`)

Тесты модулей `awgbot/core/**` идут через договор: операция зовётся через диспетчер службы
хоста от имени клиента класса (`agent`, `open`, `cli`), служба хоста работает над подставной
системой — корнем хоста во временном каталоге с настоящими исполняемыми подставными
программами в его каталогах программ.

## Состав

| файл | что даёт |
|---|---|
| `system.py` | `FakeSystem`: корень хоста (`file`, `dir`, `link`, `unreadable`, `remove`, `read`, `tree`, `logical`), программы (`program`, `answers`, `install`, `uninstall`, `unstartable`, `script`), журнал (`calls`, `finished`, `wait_started`), ворота (`open_gate`), окружение сборки (`env`); `alive(pid)` |
| `rules.py`, `fakeprog.py` | правила ответов и тело подставной программы (вывод, код, задержка, ворота, «не отвечает», «не умирает от SIGTERM», обработчик) |
| `models.py` | программы с поведением: `ss` по таблице сокетов, процессы в `/proc`, картина sshd `SshdWorld` (`ss`, `sshd`, `systemctl` над конфигами корня) |
| `contract.py` | модули и операции договора, классы клиентов по реестру `[op.*]`, вид и класс времени, образцы аргументов по сигнатуре |
| `outcome.py` | сверка ответа с типами договора, исхода `Ran[H]` и отказов с перечнями `core/model.py` |
| `client.py` | `CoreCaller(dispatcher, cls)`: `call`, `refused`, `raw`; вызов, не вернувшийся за потолок класса времени, — провал `Hung` |
| `assembly.py` | единственная точка стыковки с телом: `ENTRY` (сборка службы хоста по окружению), сборка гостя `guest_host` |
| `zone.py` | `FakeZoneRunner` — исполнитель программ зоны для `core/guest.py::build` |
| `fixtures.py` | фикстуры `core_system`, `core_env`, `core_built`, `core_dispatcher`, `core_as`, `core_zone`, `core_guest` |

Подключение в `conftest.py` каталога тестов:

```python
from tests5.kit.core.fixtures import core_as, core_built, core_dispatcher, core_env, core_guest, core_system, core_zone

__all__ = ["core_system", "core_env", "core_built", "core_dispatcher", "core_as", "core_zone", "core_guest"]
```

## Как служба хоста видит подставную систему

- Корень хоста — переменная `AWG_CORE_ROOT`; каталоги службы хоста (`AWG_CORE_STATE`,
  `AWG_CORE_AWG_DIR`, `AWG_CORE_SCRIPTS`, `AWG_CORE_BOT_CONF`, …) — логическими путями внутри
  корня. Пути `/proc`, `/sys`, `/etc`, `/lib/modules` служба хоста читает внутри корня.
- Программы ищутся в каталогах программ корня (`usr/sbin`, `usr/bin`, `sbin`, `bin`), а не по
  `PATH` процесса; скрипты поставки — в каталоге скриптов корня.
- Служба хоста собирается при первом вызове (`LazyCore`): тест сначала описывает хост, потом
  зовёт операцию.

## Пример

```python
from tests5.kit.core import outcome
from tests5.kit.core.models import SshdWorld


def test_a_program_that_refuses_is_failed_exit(core_system, core_as):
    SshdWorld(core_system)
    core_system.program("ss", code=2, err="Cannot open netlink socket\n")
    err = core_as("agent").refused("host.sshd_listening")
    outcome.assert_refusal(err, "failed", "exit", program="ss", code=2)


def test_the_opening_process_does_not_see_host_facts(core_system, core_as):
    core_as("open").hello()
    before = len(core_system.calls())
    err = core_as("open").refused("host.boot")
    outcome.assert_refusal(err, "denied", "class")
    assert len(core_system.calls()) == before
```

Время — событиями: программа с `gate="имя"` отвечает после `open_gate("имя")`,
`wait_started` ждёт запуска по журналу; программа с `hang=True` не отвечает, пока её не снимут
(не дольше пяти минут сама).

Данные-заглушки: ключи — `contract.KEY` (сборка из байтов) или слово DUMMY, адреса — из
192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24.
