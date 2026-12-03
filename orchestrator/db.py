import sqlite3
import config


def get_connection():
    return sqlite3.connect(config.DB_PATH)


def create_tables(conn):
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
    conn.execute(
        "INSERT INTO process VALUES (?, ?, ?, ?, ?)",
        (process_id, report_date, started_at, None, "NEW"),
    )
    conn.commit()


def add_step(conn, process_id, step):
    # Записываем шаг и все проблемы, которые в нём нашли
    conn.execute(
        "INSERT INTO step_run (process_id, service, step, status, message, started_at, finished_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (process_id, step["service"], step["step"], step["status"],
         step["message"], step["started_at"], step["finished_at"]),
    )
    for issue in step["issues"]:
        conn.execute(
            "INSERT INTO issue (process_id, step, table_name, row_number, column_name, value, problem) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (process_id, step["step"], issue["table"], issue["row"],
             issue["column"], issue["value"], issue["problem"]),
        )
    conn.commit()


def finish_process(conn, process_id, finished_at, status):
    conn.execute(
        "UPDATE process SET finished_at = ?, status = ? WHERE process_id = ?",
        (finished_at, status, process_id),
    )
    conn.commit()
