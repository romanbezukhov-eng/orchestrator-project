import sqlite3
import threading
import config

# Блокировка для потокобезопасной записи при параллельном запуске контуров
_db_lock = threading.Lock()


def get_connection():
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def create_tables(conn):
    with _db_lock:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS process (
                process_id TEXT PRIMARY KEY,
                report_date TEXT,
                started_at TEXT,
                finished_at TEXT,
                status TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS step_run (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                process_id TEXT,
                service TEXT,
                step TEXT,
                status TEXT,
                message TEXT,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS issue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                process_id TEXT,
                step TEXT,
                table_name TEXT,
                row_number INTEGER,
                column_name TEXT,
                value TEXT,
                problem TEXT
            )
        """)
        conn.commit()


def add_process(conn, process_id, report_date, started_at):
    with _db_lock:
        conn.execute(
            "INSERT INTO process VALUES (?, ?, ?, ?, ?)",
            (process_id, report_date, started_at, None, "NEW"),
        )
        conn.commit()


def add_step(conn, process_id, step):
    # Потокобезопасно записываем шаг и все найденные в нём проблемы
    with _db_lock:
        conn.execute(
            "INSERT INTO step_run (process_id, service, step, status, message, started_at, finished_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (process_id, step["service"], step["step"], step["status"],
             step["message"], step["started_at"], step["finished_at"]),
        )
        if step["issues"]:
            conn.executemany(
                "INSERT INTO issue (process_id, step, table_name, row_number, column_name, value, problem) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (process_id, step["step"], issue["table"], issue["row"],
                     issue["column"], issue["value"], issue["problem"])
                    for issue in step["issues"]
                ],
            )
        conn.commit()


def finish_process(conn, process_id, finished_at=None, status=None):
    # Собираем итоговый статус процесса через SQL ETL-скрипт из таблицы step_run
    with _db_lock:
        if status is None:
            with open(config.ETL_SQL_PATH, encoding="utf-8") as f:
                sql = f.read()
            conn.execute(sql, {"process_id": process_id})
            if finished_at is not None:
                conn.execute(
                    "UPDATE process SET finished_at = ? WHERE process_id = ?",
                    (finished_at, process_id),
                )
        else:
            conn.execute(
                "UPDATE process SET finished_at = ?, status = ? WHERE process_id = ?",
                (finished_at, status, process_id),
            )
        conn.commit()
        row = conn.execute(
            "SELECT status FROM process WHERE process_id = ?",
            (process_id,),
        ).fetchone()
        return row[0] if row else "error"
