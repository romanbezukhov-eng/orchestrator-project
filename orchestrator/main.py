# Главный модуль оркестратора оценки рыночных рисков.
#
# Примеры запуска (из папки проекта):
#   python orchestrator/main.py
#   python orchestrator/main.py --service broker
#   python orchestrator/main.py --service trading_book --date 2024-11-30

import argparse
import csv
import html
import os
import sys
import threading
import time
import uuid
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import config
import db
import helpers
import validator

_print_lock = threading.Lock()
_steps_lock = threading.Lock()

STATUS_LABELS = {
    "success": "Успешно",
    "warning": "Предупреждение",
    "error": "Ошибка",
    "skipped": "Пропущен",
    "running": "Выполняется",
}

SERVICE_URLS = {
    "broker": config.BROKER_URL,
    "trading_book": config.TRADING_BOOK_URL,
}


def _emit(on_event, kind, **data):
    if on_event is not None:
        on_event(kind, data)


def _log_live(service, step_name, status, message=""):
    with _print_lock:
        stamp = helpers.now()[11:]
        suffix = f" — {message}" if message else ""
        print(f"[{stamp}] [{service:<12}] {step_name:<22} -> {status.upper()}{suffix}", flush=True)


def save_step(conn, process_id, steps, step, on_event=None):
    db.add_step(conn, process_id, step)
    with _steps_lock:
        steps.append(step)
    _log_live(step["service"], step["step"], step["status"], step["message"])
    _emit(on_event, "step_finished", step=step)


def start_step(service, step_name, on_event=None):
    _log_live(service, step_name, "running")
    _emit(on_event, "step_started", service=service, step=step_name)


def call_service(service, url, process_id, on_event=None):
    # Вызов микросервиса со сквозным X-Process-ID и повторными попытками при сбоях
    started = helpers.now()
    start_step(service, "Расчёт", on_event=on_event)
    last_error = ""

    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            answer = requests.post(
                url,
                headers={"X-Process-ID": process_id},
                timeout=config.REQUEST_TIMEOUT,
            )
            data = answer.json()
            status = data.get("status", "error" if answer.status_code >= 400 else "success")
            message = data.get("message", f"HTTP {answer.status_code}")
            if answer.status_code < 500 and status != "error":
                if attempt > 1:
                    message += f" (успешно с попытки {attempt})"
                return helpers.make_step(service, "Расчёт", status, message, started)
            last_error = message
        except Exception as error:
            last_error = f"сервис не отвечает ({error})"

        if attempt < config.MAX_RETRIES:
            time.sleep(config.RETRY_DELAY)

    fail_msg = f"{last_error} (после {config.MAX_RETRIES} попыток)"
    return helpers.make_step(service, "Расчёт", "error", fail_msg, started)


def _run_service_pipeline(service, report_date, conn, process_id, steps, on_event=None):
    # Единый конвейер валидации данных и вызова расчёта для выбранного контура
    checks = [
        ("Проверка файлов", lambda: validator.check_files(service)),
        ("Проверка даты загрузки", lambda: validator.check_data_loaded(service, report_date)),
        ("Проверка атрибутов", lambda: validator.check_attributes(service)),
        ("Проверка ключей", lambda: validator.check_keys(service)),
        ("Проверка связей", lambda: validator.check_links(service)),
    ]

    for step_title, check_fn in checks:
        start_step(service, step_title, on_event=on_event)
        step = check_fn()
        save_step(conn, process_id, steps, step, on_event=on_event)
        if step["status"] == "error":
            skip = helpers.make_step(
                service,
                "Расчёт",
                "skipped",
                f"не запускался: ошибка на шаге «{step_title}»",
                helpers.now(),
            )
            save_step(conn, process_id, steps, skip, on_event=on_event)
            return

    calc_step = call_service(service, SERVICE_URLS[service], process_id, on_event=on_event)
    save_step(conn, process_id, steps, calc_step, on_event=on_event)


def run_broker(conn=None, process_id=None, steps=None, report_date=None, on_event=None):
    # Может вызываться как внутри общего процесса, так и полностью самостоятельно
    if conn is None or process_id is None or steps is None:
        return run_process(report_date=report_date, services=["broker"], on_event=on_event)
    _run_service_pipeline("broker", report_date or validator.detect_report_date(), conn, process_id, steps, on_event)


# Алиас на случай вызова под именем из исходного ТЗ (run_brocker)
run_brocker = run_broker


def run_trading_book(conn=None, process_id=None, steps=None, report_date=None, on_event=None):
    # Может вызываться как внутри общего процесса, так и полностью самостоятельно
    if conn is None or process_id is None or steps is None:
        return run_process(report_date=report_date, services=["trading_book"], on_event=on_event)
    _run_service_pipeline("trading_book", report_date or validator.detect_report_date(), conn, process_id, steps, on_event)


def final_status(steps):
    result = "success"
    if not steps:
        return "error"
    if all(s["status"] == "skipped" for s in steps):
        return "skipped"
    for step in steps:
        if step["status"] == "error":
            return "error"
        if step["status"] == "warning":
            result = "warning"
    return result


def write_csv_report(process_id, all_issues):
    with open(config.ISSUES_CSV, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["process_id", "step", "table", "row", "column", "value", "problem"])
        for issue in all_issues:
            writer.writerow([
                process_id,
                issue["step"],
                issue["table"],
                issue["row"],
                issue["column"],
                issue["value"],
                issue["problem"],
            ])


def write_html_report(process_id, report_date, status, steps, all_issues):
    # Генерация самодостаточного HTML-дашборда по итогам выполнения процесса
    colors = {
        "success": ("#15803d", "#dcfce7"),
        "warning": ("#b45309", "#fef3c7"),
        "error": ("#b91c1c", "#fee2e2"),
        "skipped": ("#6b7280", "#f3f4f6"),
    }
    fg, bg = colors.get(status, ("#1f2328", "#f3f4f6"))
    svc_names = {"broker": "Брокер", "trading_book": "Торговая книга"}

    step_rows_html = []
    for s in steps:
        s_fg, s_bg = colors.get(s["status"], ("#1f2328", "#f3f4f6"))
        step_rows_html.append(
            f"<tr>"
            f"<td>{html.escape(svc_names.get(s['service'], s['service']))}</td>"
            f"<td>{html.escape(s['step'])}</td>"
            f"<td><span class='badge' style='color:{s_fg};background:{s_bg}'>"
            f"{html.escape(STATUS_LABELS.get(s['status'], s['status']))}</span></td>"
            f"<td>{html.escape(s['message'])}</td>"
            f"<td class='muted'>{html.escape(s['started_at'])} → {html.escape(s['finished_at'][11:])}</td>"
            f"</tr>"
        )

    issue_rows_html = []
    for item in all_issues[:500]:
        issue_rows_html.append(
            f"<tr>"
            f"<td>{html.escape(str(item['step']))}</td>"
            f"<td><code>{html.escape(str(item['table']))}</code></td>"
            f"<td>{html.escape(str(item['row']))}</td>"
            f"<td><code>{html.escape(str(item['column']))}</code></td>"
            f"<td>{html.escape(str(item['value']))}</td>"
            f"<td>{html.escape(str(item['problem']))}</td>"
            f"</tr>"
        )
    if not issue_rows_html:
        issue_rows_html.append(
            "<tr><td colspan='6' class='empty'>Проблем в данных не обнаружено</td></tr>"
        )

    doc = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>Отчёт оркестратора — Process {html.escape(process_id)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         margin: 0; padding: 32px; background: #f8fafc; color: #1f2328; }}
  .container {{ max-width: 1100px; margin: 0 auto; }}
  .card {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px;
           padding: 20px 24px; margin-bottom: 20px; box-shadow: 0 1px 2px rgba(0,0,0,0.03); }}
  .header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  h1 {{ font-size: 22px; margin: 0; }}
  h2 {{ font-size: 16px; margin: 0 0 14px 0; color: #374151; }}
  .meta {{ color: #6b7280; font-size: 14px; margin-top: 6px; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 999px; font-weight: 600; font-size: 13px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .kpi {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 14px 18px; }}
  .kpi .label {{ color: #6b7280; font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #f1f5f9; }}
  th {{ color: #6b7280; font-weight: 600; font-size: 12px; text-transform: uppercase; background: #f8fafc; }}
  .muted {{ color: #6b7280; font-size: 12px; white-space: nowrap; }}
  .empty {{ text-align: center; color: #15803d; padding: 20px; font-weight: 500; }}
  code {{ background: #f1f5f9; padding: 2px 5px; border-radius: 4px; font-size: 12px; }}
</style>
</head>
<body>
<div class="container">
  <div class="card header">
    <div>
      <h1>Оркестратор оценки рыночных рисков</h1>
      <div class="meta">Process ID: <strong>{html.escape(process_id)}</strong> &nbsp;·&nbsp;
      Отчётная дата: <strong>{html.escape(report_date)}</strong> &nbsp;·&nbsp;
      Сформирован: {html.escape(helpers.now())}</div>
    </div>
    <span class="badge" style="color:{fg};background:{bg};font-size:15px;padding:6px 14px;">
      Итог: {html.escape(STATUS_LABELS.get(status, status))}
    </span>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="label">Всего шагов</div><div class="val">{len(steps)}</div></div>
    <div class="kpi"><div class="label">Успешно</div><div class="val" style="color:#15803d">{sum(1 for s in steps if s['status']=='success')}</div></div>
    <div class="kpi"><div class="label">Предупреждений</div><div class="val" style="color:#b45309">{sum(1 for s in steps if s['status']=='warning')}</div></div>
    <div class="kpi"><div class="label">Ошибок</div><div class="val" style="color:#b91c1c">{sum(1 for s in steps if s['status']=='error')}</div></div>
    <div class="kpi"><div class="label">Проблем в данных</div><div class="val">{len(all_issues)}</div></div>
  </div>

  <div class="card">
    <h2>Ход выполнения шагов</h2>
    <table>
      <thead><tr><th>Контур</th><th>Шаг</th><th>Статус</th><th>Результат</th><th>Время</th></tr></thead>
      <tbody>{''.join(step_rows_html)}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>Проблемы качества данных ({len(all_issues)})</h2>
    <table>
      <thead><tr><th>Шаг</th><th>Таблица</th><th>Строка</th><th>Колонка</th><th>Значение</th><th>Описание проблемы</th></tr></thead>
      <tbody>{''.join(issue_rows_html)}</tbody>
    </table>
  </div>
</div>
</body>
</html>
"""
    with open(config.REPORT_HTML, "w", encoding="utf-8") as f:
        f.write(doc)


def print_report(process_id, report_date, status, steps, all_issues):
    with _print_lock:
        print()
        print(f"Процесс {process_id} (отчёт за {report_date})   Итог: {status.upper()}")
        print()
        print("ШАГИ")
        for step in steps:
            print(" ", step["service"].ljust(13), step["step"].ljust(24), step["status"].ljust(8), step["message"])

        print()
        print(f"ПРОБЛЕМЫ В ДАННЫХ (всего {len(all_issues)}, показаны первые 10)")
        for issue in all_issues[:10]:
            print(" ", issue["table"], "строка", issue["row"], issue["column"], issue["value"], "-", issue["problem"])

        print()
        print("CSV-отчёт проблем:", config.ISSUES_CSV)
        print("HTML-дашборд:     ", config.REPORT_HTML)


def run_process(report_date=None, services=None, on_event=None):
    # 0. Определяем и проверяем параметры запуска ДО создания записи процесса в БД
    if report_date is None:
        report_date = validator.detect_report_date()

    valid_date, date_or_err = validator.validate_report_date(report_date)
    if not valid_date:
        if on_event is not None:
            on_event("fatal", {"error": f"Ошибка параметра запуска: {date_or_err}"})
            return {"process_id": None, "status": "error", "error": date_or_err, "steps": [], "issues": []}
        raise ValueError(f"Ошибка параметра запуска: {date_or_err}")
    report_date = date_or_err

    if services is None:
        selected_services = ["broker", "trading_book"]
    elif isinstance(services, str):
        selected_services = ["broker", "trading_book"] if services == "all" else [services]
    else:
        selected_services = list(services)

    for svc in selected_services:
        if svc not in SERVICE_URLS:
            raise ValueError(f"Неизвестный контур '{svc}' (доступны: broker, trading_book)")

    # 1. Создаём сквозной Process ID и регистрируем процесс в SQLite со статусом NEW
    process_id = str(uuid.uuid4())[:8]
    conn = db.get_connection()
    db.create_tables(conn)
    db.add_process(conn, process_id, report_date, helpers.now())
    _emit(on_event, "process_started", process_id=process_id, report_date=report_date)

    # 2. Запускаем выбранные контуры параллельно в отдельных потоках (как на BPMN)
    steps = []
    runners = {
        "broker": lambda: run_broker(conn, process_id, steps, report_date=report_date, on_event=on_event),
        "trading_book": lambda: run_trading_book(conn, process_id, steps, report_date=report_date, on_event=on_event),
    }

    if len(selected_services) == 1:
        runners[selected_services[0]]()
    else:
        threads = [
            threading.Thread(target=runners[svc], name=f"worker-{svc}")
            for svc in selected_services
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    # 3. Агрегируем итоговый статус через SQL ETL-скрипт из таблицы step_run
    status = db.finish_process(conn, process_id, finished_at=helpers.now())
    conn.close()

    all_issues = []
    for step in steps:
        for issue in step["issues"]:
            all_issues.append(dict(issue, step=step["step"]))

    write_csv_report(process_id, all_issues)
    write_html_report(process_id, report_date, status, steps, all_issues)
    print_report(process_id, report_date, status, steps, all_issues)

    _emit(on_event, "process_finished", process_id=process_id, status=status, steps=steps, issues=all_issues)
    return {
        "process_id": process_id,
        "report_date": report_date,
        "status": status,
        "steps": steps,
        "issues": all_issues,
    }


def main():
    parser = argparse.ArgumentParser(description="Оркестратор расчёта рыночных рисков")
    parser.add_argument(
        "--date",
        default=None,
        help="Отчётная дата в формате YYYY-MM-DD (по умолчанию определяется из настроек/данных)",
    )
    parser.add_argument(
        "--service",
        choices=["all", "broker", "trading_book"],
        default="all",
        help="Какой контур запустить: all (параллельно), broker или trading_book",
    )
    args = parser.parse_args()
    run_process(report_date=args.date, services=args.service)


if __name__ == "__main__":
    main()
