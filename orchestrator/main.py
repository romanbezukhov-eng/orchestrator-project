# Главный файл оркестратора.

# Запуск (из папки проекта, когда обе заглушки уже запущены):
#   python orchestrator/main.py

import csv
import uuid
import requests

import config
import db
import helpers
import validator


# Необязательная функция-слушатель: через неё оркестратор сообщает о ходе процесса
# (используется в gui.py). Если её нет, всё работает как раньше - только консоль.
listener = None


def emit(kind, **data):
    # Отправляем событие слушателю (если он есть)
    if listener is not None:
        listener(kind, data)


def save_step(conn, process_id, steps, step):
    # Записываем шаг в базу и добавляем в общий список
    db.add_step(conn, process_id, step)
    steps.append(step)
    emit("step_finished", step=step)


def call_service(service, url, process_id):
    # Вызываем заглушку микросервиса и передаём ей сквозной Process ID
    started = helpers.now()
    emit("step_started", service=service, step="Расчёт")
    try:
        answer = requests.post(url, headers={"X-Process-ID": process_id}, timeout=10)
        data = answer.json()
        return helpers.make_step(service, "Расчёт", data["status"], data["message"], started)
    except Exception as error:
        return helpers.make_step(service, "Расчёт", "error", "сервис не отвечает: " + str(error), started)


def run_broker(conn, process_id, steps):
    # Брокер: сначала проверяем данные, потом вызываем сервис
    tables = [
        ("olb_rtsposition", ["account", "instr_short", "actualdate"]),
        ("olb_rtsclients", ["account", "actualdate"]),
    ]

    emit("step_started", service="broker", step="Проверка файлов")
    step = validator.check_files("broker", tables)
    save_step(conn, process_id, steps, step)
    if step["status"] == "error":
        skip = helpers.make_step("broker", "Расчёт", "skipped", "не запускался: ошибки в данных", helpers.now())
        save_step(conn, process_id, steps, skip)
        return

    emit("step_started", service="broker", step="Проверка связей")
    step = validator.check_links()
    save_step(conn, process_id, steps, step)
    if step["status"] == "error":
        skip = helpers.make_step("broker", "Расчёт", "skipped", "не запускался: ошибки в данных", helpers.now())
        save_step(conn, process_id, steps, skip)
        return

    step = call_service("broker", config.BROKER_URL, process_id)
    save_step(conn, process_id, steps, step)


def run_trading_book(conn, process_id, steps):
    # Торговая книга: то же самое
    tables = [
        ("calypso_live_trades", ["trade_id", "product_type", "value_date"]),
    ]

    emit("step_started", service="trading_book", step="Проверка файлов")
    step = validator.check_files("trading_book", tables)
    save_step(conn, process_id, steps, step)
    if step["status"] == "error":
        skip = helpers.make_step("trading_book", "Расчёт", "skipped", "не запускался: ошибки в данных", helpers.now())
        save_step(conn, process_id, steps, skip)
        return

    emit("step_started", service="trading_book", step="Проверка ключей")
    step = validator.check_keys()
    save_step(conn, process_id, steps, step)
    if step["status"] == "error":
        skip = helpers.make_step("trading_book", "Расчёт", "skipped", "не запускался: ошибки в данных", helpers.now())
        save_step(conn, process_id, steps, skip)
        return

    step = call_service("trading_book", config.TRADING_BOOK_URL, process_id)
    save_step(conn, process_id, steps, step)


def final_status(steps):
    # Есть error - итог error. Иначе есть warning - итог warning. Иначе success.
    result = "success"
    for step in steps:
        if step["status"] == "error":
            return "error"
        if step["status"] == "warning":
            result = "warning"
    return result


def print_report(process_id, status, steps):
    print()
    print("Процесс", process_id, "  Итог:", status.upper())
    print()
    print("ШАГИ")
    all_issues = []
    for step in steps:
        print(" ", step["service"].ljust(13), step["step"].ljust(18), step["status"].ljust(8), step["message"])
        for issue in step["issues"]:
            all_issues.append((step["step"], issue))

    print()
    print("ПРОБЛЕМЫ В ДАННЫХ (всего " + str(len(all_issues)) + ", показаны первые 10)")
    for step_name, issue in all_issues[:10]:
        print(" ", issue["table"], "строка", issue["row"], issue["column"], issue["value"], "-", issue["problem"])

    # Полный список проблем пишем в CSV, его можно открыть в Excel
    f = open(config.ISSUES_CSV, "w", encoding="utf-8-sig", newline="")
    writer = csv.writer(f, delimiter=";")
    writer.writerow(["process_id", "step", "table", "row", "column", "value", "problem"])
    for step_name, issue in all_issues:
        writer.writerow([process_id, step_name, issue["table"], issue["row"],
                         issue["column"], issue["value"], issue["problem"]])
    f.close()
    print()
    print("Полный список проблем:", config.ISSUES_CSV)


def run_process(report_date, on_event=None):
    # on_event - необязательная функция для интерфейса (gui.py): on_event(вид, данные)
    global listener
    listener = on_event

    # 1. Создаём сквозной Process ID и записываем процесс в базу со статусом NEW
    process_id = str(uuid.uuid4())[:8]
    conn = db.get_connection()
    db.create_tables(conn)
    db.add_process(conn, process_id, report_date, helpers.now())
    emit("process_started", process_id=process_id, report_date=report_date)

    # 2. Прогоняем оба направления (пока по очереди)
    steps = []
    run_broker(conn, process_id, steps)
    run_trading_book(conn, process_id, steps)

    # 3. Итоговый статус
    status = final_status(steps)
    db.finish_process(conn, process_id, helpers.now(), status)
    conn.close()

    print_report(process_id, status, steps)

    all_issues = []
    for step in steps:
        for issue in step["issues"]:
            all_issues.append(dict(issue, step=step["step"]))
    emit("process_finished", process_id=process_id, status=status, steps=steps, issues=all_issues)
    listener = None


if __name__ == "__main__":
    run_process(helpers.now()[:10])


# TODO 1. Запускать брокера и торговую книгу параллельно (потоки), как на BPMN. Сейчас по очереди.
# TODO 2. Проверка параметров запуска (дата) перед созданием процесса.
# TODO 3. Проверка "данные за эту дату загружены?" перед расчётом (как на BPMN).
# TODO 4. Повторный вызов сервиса при сбое (сейчас один вызов с таймаутом 10 секунд).
# TODO 5. Вынести правила проверок в файл настроек (YAML или JSON).
# TODO 6. Остальные таблицы: calypso_repo_trades, cbonds_*, olb_remains и связи между ними.
# TODO 7. Пропуски не заполнять нулями: плохие строки отправлять в таблицу issue с причиной.
# TODO 8. ETL-скрипт на SQL, который собирает итоговый статус процесса из таблицы step_run.
# TODO 9. Показ шагов по мере выполнения (сейчас только отчёт в конце).
# TODO 10. Дашборд или HTML-отчёт вместо консоли.
# TODO 12. ВАЖНО!! сделать так чтобы run_brocker и run_trading_book могли запускатся по отдельности.