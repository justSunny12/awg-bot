# Обвязка тестов службы хоста (`tests5/kit/core`)

Тесты модулей `awgbot/core/**` идут через договор: операция зовётся через диспетчер службы
хоста от имени клиента класса (`agent`, `open`, `cli`), служба хоста работает над подставной
системой — корнем хоста во временном каталоге с настоящими исполняемыми подставными
программами в его каталогах программ.

## Состав

| файл | что даёт |
|---|---|
| `system.py` | `FakeSystem`: корень хоста (`file`, `dir`, `link`, `unreadable`, `remove`, `read`, `tree`, `logical`), программы (`program`, `answers`, `install`, `uninstall`, `unstartable`, `script`, `program_at` — по любому пути корня), журнал (`calls`, `finished`, `wait_started`), ворота (`open_gate`), окружение сборки (`env`, роль хоста — `role`); `alive(pid)` |
| `rules.py`, `fakeprog.py` | правила ответов и тело подставной программы (вывод, код, задержка, ворота, «не отвечает», «не умирает от SIGTERM», обработчик) |
| `models.py` | программы с поведением: `ss` по таблице сокетов, процессы в `/proc`, картина sshd `SshdWorld` (`ss`, `sshd`, `systemctl` над конфигами корня) |
| `contract.py` | модули и операции договора, классы клиентов по реестру `[op.*]`, вид и класс времени, образцы аргументов по сигнатуре |
| `outcome.py` | сверка ответа с типами договора, исхода `Ran[H]` и отказов с перечнями `core/model.py` |
| `client.py` | `CoreCaller(dispatcher, cls)`: `call`, `refused`, `raw`; вызов, не вернувшийся за потолок класса времени, — провал `Hung` |
| `assembly.py` | единственная точка стыковки с телом: `ENTRY` (`awgbot.core.main:assemble` — сборка службы хоста по окружению), шаги старта процесса `start` (`restore`, `settle`), такт сверки `tick` (`check`), сборка гостя `guest_host`; заместители `build.py` модулей без тела (`PRESENT`, `ABSENT`, `present`) |
| `zone.py` | `FakeZoneRunner` — исполнитель программ зоны для `core/guest.py::build` |
| `fixtures.py` | фикстуры `core_system`, `core_env`, `core_gateway`, `core_fast`, `core_faster`, `core_built`, `core_tick`, `core_dispatcher`, `core_as`, `core_zone`, `core_guest` |

Подключение в `conftest.py` каталога тестов:

```python
from tests5.kit.core.fixtures import (core_as, core_built, core_dispatcher, core_env, core_fast, core_faster,
                                      core_gateway, core_guest, core_system, core_tick, core_zone)

__all__ = ["core_system", "core_env", "core_gateway", "core_fast", "core_faster", "core_built", "core_tick",
           "core_dispatcher", "core_as", "core_zone", "core_guest"]
```

## Как служба хоста видит подставную систему

- Роль хоста — переменная `AWG_CORE_ROLE` (умолчания у службы хоста нет): `env()` называет
  `server`, фикстура `core_gateway` — `gateway` (до сборки).
- Корень хоста — переменная `AWG_CORE_ROOT`; каталоги службы хоста (`AWG_CORE_STATE`,
  `AWG_CORE_AWG_DIR`, `AWG_CORE_SCRIPTS`, `AWG_CORE_BOT_CONF`, `AWG_CORE_SOCK`, …) — путями хоста
  внутри корня. Пути `/proc`, `/sys`, `/etc`, `/lib/modules` служба хоста читает внутри корня;
  в данных отказов (`path`) — путь хоста, а не каталога теста. Настоящий sshd — по ссылке
  `/proc/<pid>/exe` и действующему uid строки `Uid:` в `/proc/<pid>/status` (`models.process`).
  Сетевые пространства (`/run/netns`) — ядра, под корень не уводятся.
- Сроки: `core_fast` ставит множитель `AWG_CORE_TIME_SCALE` = `FAST` (0,05) до сборки — тест
  срока не ждёт его целиком. Только там, где программа не отвечает или ждут слушателя: остальным
  программам короткий срок — гонка с запуском подставной программы. `core_faster` (0,02) — тесту,
  где дольше всего ждут снятия программы, которая не отвечает (скрипт или задание на минуты).
- Модули без тела в этой ветке (нет `build.py`) обвязка подменяет заместителем: операции видны
  диспетчеру и проверяются на класс клиента, а вызов, дошедший до исполнителя, — сбой
  (`AbsentModule`; через диспетчер — `internal`). Тест исполнения берёт модули из `PRESENT`.
- Программы ищутся в каталогах программ корня (`usr/sbin`, `usr/bin`, `sbin`, `bin`), а не по
  `PATH` процесса; скрипты поставки — в каталоге скриптов корня.
- Служба хоста собирается при первом вызове (`LazyCore`): тест сначала описывает хост, потом
  зовёт операцию. Сборка исполняет шаги старта, как процесс: `restore` (до первой операции),
  затем `settle`; отказ шага — строка журнала.
- Такт сверки (у процесса — раз в минуту, `check` всех модулей) тест зовёт сам: `core_tick()`
  (или `LazyCore.tick()`) — один круг над той же сборкой, что у `core_as`; отказ такта, как у
  процесса, — строка журнала. Минуты по часам тест не ждёт.
- Помощник, которого служба хоста зовёт полным путём вне каталогов программ, кладётся
  `program_at(путь)`; отвечает по правилам `program(имя файла, …, install=False)`.
- Исполняемая подставная программа на диске — ссылка на общий запускатель (`launcher`, один
  на интерпретатор, во временном каталоге системы): новый исполняемый файл система в первый
  запуск проверяет сама (на macOS — десятые доли секунды), а короткие сроки `core_fast` эту
  проверку не ждут. Имя правил программы запускатель берёт по своему пути из каталога
  состояния системы.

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
