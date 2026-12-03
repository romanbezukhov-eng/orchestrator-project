# Проверка данных. Это делает сам оркестратор ДО вызова микросервисов.
import csv
import glob
import os
import config
import helpers


def find_file(prefix):
    # В именах файлов есть дата и время, поэтому ищем по началу имени
    pattern = os.path.join(config.DATA_DIR, prefix + "*.csv")
    files = sorted(glob.glob(pattern))
    if len(files) == 0:
        return None
    return files[-1]


def read_table(path):
    # Читаем весь CSV: возвращаем названия колонок и список строк (словарей)
    f = open(path, encoding="utf-8-sig", newline="")
    reader = csv.DictReader(f, delimiter="$")
    columns = reader.fieldnames
    rows = list(reader)
    f.close()
    return columns, rows


def check_files(service, tables):
    # Шаг "Проверка файлов": файл есть и нужные колонки на месте.
    # tables - список пар: (начало имени файла, [нужные колонки])
    started = helpers.now()
    problems = []

    for prefix, needed in tables:
        path = find_file(prefix)
        if path is None:
            problems.append("файл " + prefix + " не найден")
            continue
        columns, rows = read_table(path)
        for name in needed:
            if name not in columns:
                problems.append(prefix + ": нет колонки " + name)

    if len(problems) > 0:
        return helpers.make_step(service, "Проверка файлов", "error", "; ".join(problems), started)
    return helpers.make_step(service, "Проверка файлов", "success", "файлы и колонки в порядке", started)


def check_links():
    # Шаг "Проверка связей" (брокер):
    # счёт из olb_rtsposition должен быть в справочнике olb_rtsclients
    started = helpers.now()

    columns, clients = read_table(find_file("olb_rtsclients"))
    known_accounts = set()
    for row in clients:
        known_accounts.add(row["account"])

    columns, positions = read_table(find_file("olb_rtsposition"))
    issues = []
    # start=2, потому что в файле первая строка - заголовок
    for number, row in enumerate(positions, start=2):
        if row["account"] not in known_accounts:
            issues.append({
                "table": "olb_rtsposition",
                "row": number,
                "column": "account",
                "value": row["account"],
                "problem": "счёта нет в справочнике клиентов",
            })

    total = len(positions)
    found = total - len(issues)
    status = helpers.status_by_share(len(issues), total)
    message = "счёт найден в справочнике: " + str(found) + " из " + str(total)
    return helpers.make_step("broker", "Проверка связей", status, message, started, issues)


def check_keys():
    # Шаг "Проверка ключей" (торговая книга):
    # trade_id + product_type + value_date не должны повторяться
    started = helpers.now()

    columns, trades = read_table(find_file("calypso_live_trades"))
    seen = set()
    issues = []
    for number, row in enumerate(trades, start=2):
        key = (row["trade_id"], row["product_type"], row["value_date"])
        if key in seen:
            issues.append({
                "table": "calypso_live_trades",
                "row": number,
                "column": "trade_id",
                "value": row["trade_id"],
                "problem": "дубль ключа (trade_id, product_type, value_date)",
            })
        seen.add(key)

    total = len(trades)
    status = helpers.status_by_share(len(issues), total)
    message = "строк: " + str(total) + ", дублей ключа: " + str(len(issues))
    return helpers.make_step("trading_book", "Проверка ключей", status, message, started, issues)

# TODO: проверка пустых значений в важных колонках
# TODO: проверка типов и формата дат
# TODO: правило по ИНН (для российских компаний 10 или 12 цифр + контрольная цифра)
# TODO: ISIN с хвостом NEW (warning)
# TODO: брать правила из файла настроек, а не писать в коде
