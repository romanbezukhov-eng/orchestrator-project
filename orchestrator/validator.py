# Проверка входных данных оркестратором ДО запуска расчётных микросервисов.
# Все правила валидации вынесены в файл настроек orchestrator/rules.json.
import csv
from datetime import datetime
import json
import os
import re

import config
import helpers

csv.field_size_limit(10**7)


def load_rules():
    with open(config.RULES_PATH, encoding="utf-8") as f:
        return json.load(f)


def validate_report_date(report_date):
    # Проверка параметров запуска (отчётной даты) перед созданием процесса в БД
    text = str(report_date or "").strip()
    if not text:
        return False, "отчётная дата не указана"
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return False, f"некорректный формат даты '{text}' (ожидается YYYY-MM-DD)"
    try:
        dt = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False, f"несуществующая календарная дата '{text}'"
    if not (2000 <= dt.year <= 2100):
        return False, f"дата '{text}' выходит за допустимый диапазон (2000–2100)"
    return True, text


def find_file(prefix):
    # Ищем точное совпадение <prefix>.csv либо файл с суффиксом даты <prefix>_YYYYMMDD.csv
    if not os.path.isdir(config.DATA_DIR):
        return None
    exact = os.path.join(config.DATA_DIR, prefix + ".csv")
    if os.path.isfile(exact):
        return exact
    pattern = re.compile(r"^" + re.escape(prefix) + r"(?:_\d+)*\.csv$")
    matched = sorted(
        os.path.join(config.DATA_DIR, name)
        for name in os.listdir(config.DATA_DIR)
        if pattern.match(name)
    )
    return matched[-1] if matched else None


def read_table(path):
    # Читаем CSV с автоопределением кодировки (UTF-8 / CP1251) и разделителя (; / $ / ,)
    with open(path, "rb") as bf:
        raw = bf.read()
    text = None
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8-sig", errors="replace")

    lines = text.splitlines()
    if not lines:
        return [], []
    header_line = lines[0]
    if "$" in header_line:
        delim = "$"
    elif ";" in header_line:
        delim = ";"
    else:
        delim = ","

    reader = csv.DictReader(lines, delimiter=delim)
    columns = reader.fieldnames or []
    rows = list(reader)
    return columns, rows


def detect_report_date():
    # Определяем актуальную отчётную дату из настроек или загруженных CSV-файлов
    try:
        rules = load_rules()
        default_dt = str(rules.get("default_report_date", "")).strip()
        if default_dt:
            return default_dt
    except Exception:
        pass
    path = find_file("olb_rtsposition") or find_file("calypso_live_trades")
    if path:
        cols, rows = read_table(path)
        for col in ("actualdate", "value_date", "oper_date", "operdate"):
            if col in cols and rows:
                dt = helpers.extract_iso_date(rows[0].get(col, ""))
                if dt:
                    return dt
    return config.DEFAULT_REPORT_DATE


def check_files(service, tables=None):
    # Шаг 1. "Проверка файлов": наличие всех CSV-таблиц контура и обязательных колонок
    started = helpers.now()
    if tables is None:
        rules = load_rules()
        svc_tables = rules["services"][service]["tables"]
        tables = [(t_name, t_cfg["required_columns"]) for t_name, t_cfg in svc_tables.items()]

    problems = []
    issues = []
    checked = 0

    for prefix, needed in tables:
        path = find_file(prefix)
        if path is None:
            msg = f"файл {prefix} не найден"
            problems.append(msg)
            issues.append({
                "table": prefix,
                "row": 0,
                "column": "-",
                "value": "",
                "problem": msg,
            })
            continue
        columns, rows = read_table(path)
        if len(rows) == 0:
            msg = f"{prefix}: таблица пуста"
            problems.append(msg)
            issues.append({
                "table": prefix,
                "row": 0,
                "column": "-",
                "value": "0 строк",
                "problem": msg,
            })
        missing_cols = [name for name in needed if name not in columns]
        for col_name in missing_cols:
            msg = f"{prefix}: нет обязательной колонки {col_name}"
            problems.append(msg)
            issues.append({
                "table": prefix,
                "row": 1,
                "column": col_name,
                "value": "",
                "problem": "отсутствует обязательная колонка",
            })
        checked += 1

    if problems:
        return helpers.make_step(service, "Проверка файлов", "error", "; ".join(problems[:5]), started, issues)
    return helpers.make_step(
        service,
        "Проверка файлов",
        "success",
        f"проверено таблиц: {checked}, структура и колонки корректны",
        started,
    )


def check_data_loaded(service, report_date):
    # Шаг 2. "Проверка даты загрузки": загружены ли данные за целевую отчётную дату (как на BPMN)
    started = helpers.now()
    rules = load_rules()
    svc_tables = rules["services"][service]["tables"]

    issues = []
    missing_tables = []
    total_matched_rows = 0

    for table_name, t_cfg in svc_tables.items():
        date_col = t_cfg.get("load_date_column")
        if not date_col:
            continue
        path = find_file(table_name)
        if path is None:
            missing_tables.append(table_name)
            continue
        _, rows = read_table(path)
        matched = sum(1 for r in rows if helpers.extract_iso_date(r.get(date_col, "")) == report_date)
        total_matched_rows += matched
        if matched == 0:
            sample_dates = sorted({
                helpers.extract_iso_date(r.get(date_col, ""))
                for r in rows[:50]
                if helpers.extract_iso_date(r.get(date_col, ""))
            })
            avail_note = f" (в файле: {', '.join(sample_dates[:3])})" if sample_dates else ""
            missing_tables.append(table_name + avail_note)
            issues.append({
                "table": table_name,
                "row": 0,
                "column": date_col,
                "value": report_date,
                "problem": f"нет данных за отчётную дату {report_date}{avail_note}",
            })

    if missing_tables:
        return helpers.make_step(
            service,
            "Проверка даты загрузки",
            "error",
            f"нет данных за {report_date} в таблицах: {', '.join(missing_tables[:4])}",
            started,
            issues,
        )
    return helpers.make_step(
        service,
        "Проверка даты загрузки",
        "success",
        f"данные за {report_date} загружены ({len(svc_tables)} табл., {total_matched_rows} строк)",
        started,
    )


def check_attributes(service):
    # Шаг 3. "Проверка атрибутов":
    #   - пропуски не заполняются нулями, а фиксируются в issue;
    #   - проверка числовых типов и ISO-формата дат;
    #   - проверка ИНН (10/12 цифр + контрольное число);
    #   - проверка ISIN и предупреждение при хвосте NEW.
    started = helpers.now()
    rules = load_rules()
    svc_tables = rules["services"][service]["tables"]

    issues = []
    error_rows = 0
    warning_rows = 0
    total_rows = 0

    for table_name, t_cfg in svc_tables.items():
        path = find_file(table_name)
        if path is None:
            continue
        _, rows = read_table(path)
        total_rows += len(rows)

        not_null_cols = t_cfg.get("not_null", [])
        numeric_cols = t_cfg.get("numeric", [])
        date_cols = t_cfg.get("date_columns", [])
        inn_cols = t_cfg.get("inn_columns", [])
        isin_cols = t_cfg.get("isin_columns", [])

        for row_num, row in enumerate(rows, start=2):
            row_has_error = False
            row_has_warning = False

            # 1. Пустые значения в важных колонках (не заменяем нулями — пишем в issue)
            empty_cols_in_row = set()
            for col in not_null_cols:
                val = str(row.get(col, "")).strip()
                if val == "" or val.lower() in ("null", "none", "nan", "(none)"):
                    empty_cols_in_row.add(col)
                    row_has_error = True
                    issues.append({
                        "table": table_name,
                        "row": row_num,
                        "column": col,
                        "value": row.get(col, ""),
                        "problem": "пустое значение в обязательной колонке",
                    })

            # 2. Числовые поля
            for col in numeric_cols:
                if col in empty_cols_in_row:
                    continue
                val = str(row.get(col, "")).strip()
                if val and not helpers.is_valid_number(val):
                    row_has_error = True
                    issues.append({
                        "table": table_name,
                        "row": row_num,
                        "column": col,
                        "value": val,
                        "problem": "некорректное числовое значение",
                    })

            # 3. Формат дат
            for col in date_cols:
                if col in empty_cols_in_row:
                    continue
                val = str(row.get(col, "")).strip()
                if val and not helpers.is_valid_iso_date(val):
                    row_has_error = True
                    issues.append({
                        "table": table_name,
                        "row": row_num,
                        "column": col,
                        "value": val,
                        "problem": "некорректный формат даты (ожидается YYYY-MM-DD)",
                    })

            # 4. ИНН (10 или 12 цифр + контрольный разряд)
            for col in inn_cols:
                if col in empty_cols_in_row:
                    continue
                val = str(row.get(col, "")).strip()
                if val and not helpers.is_valid_inn(val):
                    row_has_error = True
                    issues.append({
                        "table": table_name,
                        "row": row_num,
                        "column": col,
                        "value": val,
                        "problem": "некорректный ИНН (длина 10/12 цифр и контрольная цифра)",
                    })

            # 5. ISIN и временный хвост NEW (warning)
            for col in isin_cols:
                if col in empty_cols_in_row:
                    continue
                val = str(row.get(col, "")).strip()
                if val:
                    severity, problem = helpers.check_isin_value(val)
                    if severity == "warning":
                        row_has_warning = True
                        issues.append({
                            "table": table_name,
                            "row": row_num,
                            "column": col,
                            "value": val,
                            "problem": problem,
                        })
                    elif severity == "error":
                        row_has_error = True
                        issues.append({
                            "table": table_name,
                            "row": row_num,
                            "column": col,
                            "value": val,
                            "problem": problem,
                        })

            if row_has_error:
                error_rows += 1
            elif row_has_warning:
                warning_rows += 1

    status = helpers.status_by_share(error_rows, total_rows)
    if status == "success" and warning_rows > 0:
        status = "warning"

    msg = f"проверено строк: {total_rows}, ошибок атрибутов: {error_rows}"
    if warning_rows > 0:
        msg += f", предупреждений (ISIN NEW): {warning_rows}"
    return helpers.make_step(service, "Проверка атрибутов", status, msg, started, issues)


def check_keys(service="trading_book"):
    # Шаг 4. "Проверка ключей": уникальность бизнес-ключей всех таблиц контура из rules.json
    started = helpers.now()
    rules = load_rules()
    key_rules = rules["services"][service].get("unique_keys", [])

    issues = []
    total_rows = 0

    for rule in key_rules:
        table_name = rule["table"]
        key_cols = rule["columns"]
        path = find_file(table_name)
        if path is None:
            continue
        _, rows = read_table(path)
        total_rows += len(rows)
        seen = set()
        for row_num, row in enumerate(rows, start=2):
            key = tuple(str(row.get(c, "")).strip() for c in key_cols)
            if key in seen:
                issues.append({
                    "table": table_name,
                    "row": row_num,
                    "column": key_cols[0],
                    "value": row.get(key_cols[0], ""),
                    "problem": f"дубль ключа ({', '.join(key_cols)})",
                })
            else:
                seen.add(key)

    status = helpers.status_by_share(len(issues), total_rows if total_rows > 0 else 1)
    message = f"проверено таблиц: {len(key_rules)}, строк: {total_rows}, дублей ключей: {len(issues)}"
    return helpers.make_step(service, "Проверка ключей", status, message, started, issues)


def check_links(service="broker"):
    # Шаг 5. "Проверка связей": ссылочная целостность между таблицами контура из rules.json
    started = helpers.now()
    rules = load_rules()
    link_rules = rules["services"][service].get("links", [])

    table_cache = {}

    def get_rows(t_name):
        if t_name not in table_cache:
            path = find_file(t_name)
            table_cache[t_name] = read_table(path)[1] if path else []
        return table_cache[t_name]

    issues = []
    total_checked = 0

    for rule in link_rules:
        src_table = rule["source_table"]
        src_col = rule["source_column"]
        targets = rule["targets"]
        desc = rule["description"]

        known_values = set()
        for target in targets:
            t_rows = get_rows(target["table"])
            t_col = target["column"]
            for r in t_rows:
                val = str(r.get(t_col, "")).strip()
                if val:
                    known_values.add(val)

        src_rows = get_rows(src_table)
        total_checked += len(src_rows)
        for row_num, row in enumerate(src_rows, start=2):
            val = str(row.get(src_col, "")).strip()
            if val and val not in known_values:
                issues.append({
                    "table": src_table,
                    "row": row_num,
                    "column": src_col,
                    "value": val,
                    "problem": desc,
                })

    found = total_checked - len(issues)
    status = helpers.status_by_share(len(issues), total_checked if total_checked > 0 else 1)
    message = f"связей проверено: {len(link_rules)}, корректных ссылок: {found} из {total_checked}"
    return helpers.make_step(service, "Проверка связей", status, message, started, issues)
