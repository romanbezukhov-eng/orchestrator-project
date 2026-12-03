# Графический интерфейс оркестратора: одно окно, работает локально.
#
# Запуск (из папки проекта):
#   python orchestrator/gui.py
#
# Что делает:
#   - сам поднимает микросервисы расчёта (через uvicorn или встроенный HTTP-сервер);
#   - позволяет выбрать контур (оба параллельно, только Брокер или только Торговая книга) и отчётную дату;
#   - по кнопке "Начать расчёт" запускает оркестратор в фоновом потоке;
#   - в реальном времени отображает шаги, результаты микросервисов и проблемы в данных,
#     а также открывает отчёты CSV и HTML.

import importlib.util
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import messagebox, ttk
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

import config  # noqa: E402
import helpers  # noqa: E402
import main as orchestrator  # noqa: E402
import validator  # noqa: E402

# Микросервисы: (ключ, название, модуль, порт из config.py)
SERVICES = [
    ("broker", "Брокер", "services.broker_service", urlparse(config.BROKER_URL).port),
    ("trading_book", "Торговая книга", "services.trading_book_service", urlparse(config.TRADING_BOOK_URL).port),
]
SERVICE_TITLES = {key: title for key, title, _, _ in SERVICES}

CONTOUR_OPTIONS = [
    ("Все контуры (параллельно)", ["broker", "trading_book"]),
    ("Только Брокер", ["broker"]),
    ("Только Торговая книга", ["trading_book"]),
]
CONTOUR_MAP = dict(CONTOUR_OPTIONS)

STATUS_TEXT = {
    "running": "Выполняется",
    "success": "Успешно",
    "warning": "Предупреждение",
    "error": "Ошибка",
    "skipped": "Пропущен",
}
STATUS_MARK = {"running": "…", "success": "✓", "warning": "!", "error": "✕", "skipped": "–"}

# Палитра: светлый минималистичный интерфейс, цвет выделяет смысловые статусы
BG = "#ffffff"
FG = "#1f2328"
MUTED = "#6b7280"
LINE = "#e5e7eb"
SELECT = "#f1f3f5"
STATUS_COLOR = {
    "running": "#2563eb",
    "success": "#15803d",
    "warning": "#b45309",
    "error": "#b91c1c",
    "skipped": "#9ca3af",
}
SERVICE_COLOR = {"broker": "#2563eb", "trading_book": "#7c3aed"}

MAX_ISSUES_SHOWN = 1000

# Технический вывод сервера (INFO: ..., WARNING: ... и т.п.) в лог бизнес-результатов не пускаем
TECH_LINE = re.compile(r"^\s*(DEBUG|INFO|WARNING|ERROR|CRITICAL)\b|^\s|^Traceback|^$")


def is_service_result(line):
    return TECH_LINE.match(line) is None


def duration_text(started, finished):
    try:
        fmt = "%Y-%m-%d %H:%M:%S"
        seconds = int((datetime.strptime(finished, fmt) - datetime.strptime(started, fmt)).total_seconds())
    except ValueError:
        return ""
    return "< 1 с" if seconds <= 0 else str(seconds) + " с"


def _build_service_cmd(module, port):
    # Если доступны uvicorn и fastapi — запускаем через uvicorn, иначе встроенный HTTP-сервер модуля
    has_uvicorn = (
        importlib.util.find_spec("uvicorn") is not None
        and importlib.util.find_spec("fastapi") is not None
    )
    if has_uvicorn:
        return [
            sys.executable, "-u", "-m", "uvicorn", module + ":app",
            "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning",
        ]
    return [sys.executable, "-u", "-m", module, "--host", "127.0.0.1", "--port", str(port)]


# ---------------------------------------------------------------- микросервисы

def port_is_open(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


class Services:
    # Запускает микросервисы как дочерние процессы и пересылает их вывод в очередь событий окна.

    def __init__(self, events):
        self.events = events
        self.procs = {}
        self.lock = threading.Lock()
        self.closing = False

    def _state(self, key, state, note=""):
        self.events.put(("service_state", {"key": key, "state": state, "note": note}))

    def _start(self, key, module, port):
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0
        cmd = _build_service_cmd(module, port)
        proc = subprocess.Popen(
            cmd,
            cwd=PROJECT_DIR, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", creationflags=flags,
        )
        self.procs[key] = proc
        threading.Thread(target=self._read, args=(key, proc), daemon=True).start()

    def _read(self, key, proc):
        for line in proc.stdout:
            line = line.rstrip()
            if is_service_result(line):
                self.events.put(("service_output", {"key": key, "line": line}))
        if not self.closing:
            self._state(key, "fail", "остановлен")

    def ensure_running(self, keys=None):
        with self.lock:
            waiting = []
            for key, title, module, port in SERVICES:
                if keys is not None and key not in keys:
                    continue
                if port_is_open(port):
                    self._state(key, "ok")
                    continue
                self._state(key, "starting")
                self._start(key, module, port)
                waiting.append((key, title, port))

            deadline = time.monotonic() + 20
            while waiting and time.monotonic() < deadline:
                for item in list(waiting):
                    key, title, port = item
                    if port_is_open(port):
                        self._state(key, "ok")
                        waiting.remove(item)
                    elif self.procs[key].poll() is not None:
                        self._state(key, "fail", "не запустился")
                        waiting.remove(item)
                time.sleep(0.15)
            for key, title, port in waiting:
                self._state(key, "fail", "не отвечает")

    def stop(self):
        self.closing = True
        for proc in self.procs.values():
            if proc.poll() is None:
                proc.terminate()


# ---------------------------------------------------------------------- окно

class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.services = Services(self.events)
        self.running = False
        self.started_at = 0.0
        self.step_rows = {}
        self.chips = {}
        self.service_lines = 0
        self.process_text = ""

        root.title("Оркестратор оценки рисков")
        root.geometry("1040x760")
        root.minsize(820, 600)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.build_style()
        self.build_header()
        self.build_body()

        self.poll()
        # Поднимаем микросервисы сразу при открытии окна
        threading.Thread(target=self.services.ensure_running, daemon=True).start()

    # ---- оформление

    def make_font(self, delta=0, bold=False, name="TkDefaultFont"):
        font = tkfont.nametofont(name).copy()
        size = font.cget("size")
        font.configure(size=size + delta if size > 0 else size - delta, weight="bold" if bold else "normal")
        self.fonts.append(font)
        return font

    def build_style(self):
        self.fonts = []
        self.font_small = self.make_font(-1)
        self.font_bold = self.make_font(0, True)
        self.font_log_bold = self.make_font(0, True)

        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, bordercolor=LINE, focuscolor=BG)
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Title.TLabel", font=self.make_font(5, True))
        style.configure("Summary.TLabel", font=self.make_font(3, True))

        style.configure("Start.TButton", font=self.make_font(1, True), padding=(18, 8),
                        background=FG, foreground="#ffffff", borderwidth=0, focuscolor=FG)
        style.map("Start.TButton",
                  background=[("disabled", "#d1d5db"), ("active", "#374151")],
                  foreground=[("disabled", "#ffffff")])
        style.configure("Ghost.TButton", padding=(12, 5), background=BG, foreground=FG,
                        bordercolor=LINE, borderwidth=1, relief="solid")
        style.map("Ghost.TButton", background=[("active", SELECT)],
                  foreground=[("disabled", "#9ca3af")], bordercolor=[("disabled", LINE)])

        style.configure("TEntry", fieldbackground=BG, foreground=FG, bordercolor=LINE, padding=(6, 5))
        style.configure("TCombobox", fieldbackground=BG, background=BG, foreground=FG,
                        bordercolor=LINE, arrowcolor=FG, padding=(6, 5))
        style.map("TCombobox", fieldbackground=[("readonly", BG)],
                  selectbackground=[("readonly", BG)], selectforeground=[("readonly", FG)])

        style.configure("Thin.Horizontal.TProgressbar", thickness=3, troughcolor=LINE,
                        background=FG, borderwidth=0, lightcolor=FG, darkcolor=FG)

        style.configure("Treeview", rowheight=26, background=BG, fieldbackground=BG,
                        foreground=FG, borderwidth=0, relief="flat")
        style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", FG)])
        style.configure("Treeview.Heading", background=BG, foreground=MUTED, relief="flat",
                        borderwidth=0, padding=(6, 6), font=self.font_small)
        style.map("Treeview.Heading", background=[("active", BG)])
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

        style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(8, 6),
                        borderwidth=0, focuscolor=BG)
        style.map("TNotebook.Tab", foreground=[("selected", FG)], background=[("selected", BG)])
        style.configure("TPanedwindow", background=BG)
        style.configure("Sash", sashthickness=6, gripcount=0, background=BG, lightcolor=BG, darkcolor=BG)
        style.configure("Vertical.TScrollbar", background=LINE, troughcolor=BG, bordercolor=BG,
                        arrowsize=0, arrowcolor=BG, relief="flat", borderwidth=0)

    def build_header(self):
        header = ttk.Frame(self.root, padding=(24, 18, 24, 8))
        header.pack(fill="x")
        ttk.Label(header, text="Оркестратор рисков", style="Title.TLabel").pack(side="left")

        chips = ttk.Frame(header)
        chips.pack(side="right")
        for key, title, _, _ in SERVICES:
            label = ttk.Label(chips, text="● " + title, style="Muted.TLabel")
            label.pack(side="left", padx=(16, 0))
            self.chips[key] = label

        controls = ttk.Frame(self.root, padding=(24, 8, 24, 14))
        controls.pack(fill="x")
        self.start_button = ttk.Button(controls, text="Начать расчёт", style="Start.TButton",
                                       command=self.start, cursor="hand2")
        self.start_button.pack(side="left")

        params_box = ttk.Frame(controls)
        params_box.pack(side="left", padx=(16, 0))

        ttk.Label(params_box, text="Контур:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.contour_var = tk.StringVar(value=CONTOUR_OPTIONS[0][0])
        self.contour_combo = ttk.Combobox(
            params_box,
            textvariable=self.contour_var,
            values=[label for label, _ in CONTOUR_OPTIONS],
            state="readonly",
            width=24,
        )
        self.contour_combo.pack(side="left", padx=(0, 14))

        ttk.Label(params_box, text="Отчётная дата:", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.date_var = tk.StringVar(value=validator.detect_report_date())
        self.date_entry = ttk.Entry(params_box, textvariable=self.date_var, width=12)
        self.date_entry.pack(side="left")

        info = ttk.Frame(controls)
        info.pack(side="left", fill="x", expand=True, padx=(20, 0))
        self.stage_label = ttk.Label(info, text="Готов к запуску", style="Muted.TLabel")
        self.stage_label.pack(anchor="w", pady=(0, 6))
        self.progress = ttk.Progressbar(info, mode="indeterminate", style="Thin.Horizontal.TProgressbar")
        self.progress.pack(fill="x")

        tk.Frame(self.root, height=1, bg=LINE).pack(fill="x")

    def build_body(self):
        body = ttk.Frame(self.root, padding=(24, 14, 24, 16))
        body.pack(fill="both", expand=True)

        summary = ttk.Frame(body)
        summary.pack(fill="x")
        self.result_label = ttk.Label(summary, text="Результатов пока нет", style="Summary.TLabel", foreground=MUTED)
        self.result_label.pack(side="left")

        self.csv_button = ttk.Button(summary, text="Отчёт CSV", style="Ghost.TButton",
                                     command=self.open_csv_report, state="disabled")
        self.csv_button.pack(side="right", padx=(8, 0))
        self.html_button = ttk.Button(summary, text="Отчёт HTML", style="Ghost.TButton",
                                      command=self.open_html_report, state="disabled")
        self.html_button.pack(side="right")

        self.result_details = ttk.Label(body, text="", style="Muted.TLabel")
        self.result_details.pack(anchor="w", pady=(2, 10))

        panes = ttk.PanedWindow(body, orient="vertical")
        panes.pack(fill="both", expand=True)

        # Таблица шагов процесса
        steps_box = ttk.Frame(panes)
        columns = ("service", "step", "status", "message", "duration")
        self.steps = ttk.Treeview(steps_box, columns=columns, show="headings", height=12, selectmode="browse")
        for col, title, width in [
            ("service", "Контур", 130),
            ("step", "Шаг", 190),
            ("status", "Статус", 140),
            ("message", "Сообщение", 440),
            ("duration", "Время", 70),
        ]:
            self.steps.heading(col, text=title, anchor="w")
            self.steps.column(col, width=width, anchor="w", stretch=(col == "message"))
        steps_scroll = ttk.Scrollbar(steps_box, command=self.steps.yview)
        self.steps.configure(yscrollcommand=steps_scroll.set)
        steps_scroll.pack(side="right", fill="y")
        self.add_status_tags(self.steps)
        self.steps.pack(side="left", fill="both", expand=True)
        panes.add(steps_box, weight=3)

        # Вкладки результатов и проблем в данных
        self.tabs = ttk.Notebook(panes)

        log_box = ttk.Frame(self.tabs, padding=(0, 8, 0, 0))
        self.log = tk.Text(log_box, height=6, wrap="word", state="disabled", font=self.make_font(0),
                           background=BG, foreground=FG, relief="flat", borderwidth=0, highlightthickness=0,
                           padx=4, pady=2, spacing1=3, cursor="arrow")
        log_scroll = ttk.Scrollbar(log_box, command=self.log.yview)
        self.log.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("time", foreground=MUTED)
        self.log.tag_configure("note", foreground=MUTED)
        for key, color in SERVICE_COLOR.items():
            self.log.tag_configure(key, foreground=color, font=self.font_log_bold)
        for status, color in STATUS_COLOR.items():
            self.log.tag_configure("st_" + status, foreground=color)
        self.tabs.add(log_box, text="Результаты микросервисов")

        issues_box = ttk.Frame(self.tabs, padding=(0, 4, 0, 0))
        columns = ("step", "table", "row", "column", "value", "problem")
        self.issues = ttk.Treeview(issues_box, columns=columns, show="headings", height=6)
        for col, title, width in [
            ("step", "Шаг", 150),
            ("table", "Таблица", 170),
            ("row", "Строка", 65),
            ("column", "Колонка", 130),
            ("value", "Значение", 140),
            ("problem", "Проблема", 320),
        ]:
            self.issues.heading(col, text=title, anchor="w")
            self.issues.column(col, width=width, anchor="w", stretch=(col == "problem"))
        issues_scroll = ttk.Scrollbar(issues_box, command=self.issues.yview)
        self.issues.configure(yscrollcommand=issues_scroll.set)
        issues_scroll.pack(side="right", fill="y")
        self.issues.pack(fill="both", expand=True)
        self.tabs.add(issues_box, text="Проблемы в данных")
        self.issues_tab = issues_box

        panes.add(self.tabs, weight=2)
        self.show_log_placeholder()

    @staticmethod
    def add_status_tags(tree):
        for status in ("warning", "error", "skipped"):
            tree.tag_configure(status, foreground=STATUS_COLOR[status])
        tree.tag_configure("running", foreground=STATUS_COLOR["running"])

    # ---- запуск расчёта

    def start(self):
        if self.running:
            return
        report_date = self.date_var.get().strip()
        selected_services = CONTOUR_MAP.get(self.contour_var.get(), ["broker", "trading_book"])

        self.running = True
        self.started_at = time.monotonic()
        self.start_button.configure(state="disabled", text="Идёт расчёт…")
        self.contour_combo.configure(state="disabled")
        self.date_entry.configure(state="disabled")
        self.csv_button.configure(state="disabled")
        self.html_button.configure(state="disabled")
        self.steps.delete(*self.steps.get_children())
        self.issues.delete(*self.issues.get_children())
        self.tabs.tab(self.issues_tab, text="Проблемы в данных")
        self.step_rows = {}
        self.service_lines = 0
        self.process_text = ""
        self.clear_log()
        self.result_label.configure(text="Расчёт выполняется", foreground=STATUS_COLOR["running"])
        self.result_details.configure(text="")
        self.stage_label.configure(text="Проверка микросервисов…")
        self.progress.start(12)
        self.tabs.select(0)
        threading.Thread(
            target=self.worker,
            args=(report_date, selected_services),
            daemon=True,
        ).start()

    def worker(self, report_date, selected_services):
        try:
            self.services.ensure_running(keys=selected_services)
            orchestrator.run_process(
                report_date=report_date,
                services=selected_services,
                on_event=lambda kind, data: self.events.put((kind, data)),
            )
        except Exception as error:  # noqa: BLE001
            self.events.put(("fatal", {"error": str(error)}))

    # ---- обработка событий в потоке окна

    def poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                getattr(self, "on_" + kind)(data)
        except queue.Empty:
            pass
        self.root.after(80, self.poll)

    def on_service_output(self, data):
        title = SERVICE_TITLES[data["key"]]
        text = data["line"]
        if text.startswith(title + ":"):
            text = text[len(title) + 1:].strip()
        self.write_result(data["key"], text)

    def on_service_state(self, data):
        label = self.chips[data["key"]]
        title = SERVICE_TITLES[data["key"]]
        if data["state"] == "ok":
            label.configure(text="● " + title, foreground=STATUS_COLOR["success"])
        elif data["state"] == "starting":
            label.configure(text="● " + title + " — запуск", foreground=MUTED)
        else:
            label.configure(text="● " + title + " — " + data["note"], foreground=STATUS_COLOR["error"])

    def on_process_started(self, data):
        self.process_text = "Process ID " + data["process_id"] + "  ·  отчёт за " + data["report_date"]
        self.result_details.configure(text=self.process_text)

    def on_step_started(self, data):
        key = (data["service"], data["step"])
        self.step_rows[key] = self.steps.insert("", "end", tags=("running",), values=(
            SERVICE_TITLES[data["service"]], data["step"], self.status_cell("running"), "", ""))
        self.steps.see(self.step_rows[key])
        self.stage_label.configure(text=SERVICE_TITLES[data["service"]] + " — " + data["step"].lower() + "…")

    def on_step_finished(self, data):
        step = data["step"]
        status = step["status"]
        duration = "" if status == "skipped" else duration_text(step["started_at"], step["finished_at"])
        values = (SERVICE_TITLES[step["service"]], step["step"], self.status_cell(status), step["message"], duration)
        row = self.step_rows.get((step["service"], step["step"]))
        if row is None:
            row = self.steps.insert("", "end")
            self.step_rows[(step["service"], step["step"])] = row
        self.steps.item(row, values=values, tags=(status,))
        self.steps.see(row)

        if step["step"] == "Расчёт" and status != "skipped":
            self.write_result(step["service"], step["message"], status)

    def on_process_finished(self, data):
        self.finish_run()
        status = data["status"]
        steps = data["steps"]
        issues = data["issues"]

        self.result_label.configure(text="Итог: " + STATUS_TEXT[status].lower(), foreground=STATUS_COLOR[status])
        parts = ["шагов: " + str(len(steps))]
        for name, caption in (("success", "успешно"), ("warning", "предупреждений"),
                              ("error", "ошибок"), ("skipped", "пропущено")):
            count = sum(1 for s in steps if s["status"] == name)
            if count:
                parts.append(caption + ": " + str(count))
        parts.append(str(round(time.monotonic() - self.started_at, 2)) + " с")
        self.result_details.configure(text="Process ID " + data["process_id"] + "  ·  " + "  ·  ".join(parts))

        if self.service_lines == 0:
            self.write_note("Микросервисы не запускались — данные не прошли проверку.")

        for issue in issues[:MAX_ISSUES_SHOWN]:
            self.issues.insert("", "end", values=(issue["step"], issue["table"], issue["row"],
                                                  issue["column"], issue["value"], issue["problem"]))
        if len(issues) > MAX_ISSUES_SHOWN:
            self.issues.insert("", "end", values=("…", "", "", "", "", "показаны первые " + str(MAX_ISSUES_SHOWN) +
                                                  " из " + str(len(issues)) + ", остальные — в CSV"))
        elif len(issues) == 0:
            self.issues.insert("", "end", values=("", "", "", "", "", "проблем в данных не найдено"))
        if issues:
            self.tabs.tab(self.issues_tab, text="Проблемы в данных (" + str(len(issues)) + ")")
            self.tabs.select(self.issues_tab)
        self.csv_button.configure(state="normal")
        self.html_button.configure(state="normal")
        self.stage_label.configure(text="Готово")

    def on_fatal(self, data):
        self.finish_run()
        self.result_label.configure(text="Оркестратор остановился с ошибкой", foreground=STATUS_COLOR["error"])
        self.result_details.configure(text=data["error"])
        self.stage_label.configure(text="Ошибка")

    def finish_run(self):
        self.running = False
        self.progress.stop()
        self.start_button.configure(state="normal", text="Начать расчёт")
        self.contour_combo.configure(state="readonly")
        self.date_entry.configure(state="normal")

    # ---- мелочи

    @staticmethod
    def status_cell(status):
        return STATUS_MARK[status] + "  " + STATUS_TEXT[status]

    def show_log_placeholder(self):
        self.write_note("Здесь появятся результаты работы микросервисов.")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def write_note(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", "note")
        self.log.configure(state="disabled")

    def write_result(self, key, text, status=None):
        self.service_lines += 1
        self.log.configure(state="normal")
        self.log.insert("end", helpers.now()[11:] + "   ", "time")
        self.log.insert("end", SERVICE_TITLES[key], key)
        suffix = STATUS_TEXT[status] + ": " + text if status else text
        self.log.insert("end", "   " + suffix + "\n", ("st_" + status,) if status else ())
        self.log.see("end")
        self.log.configure(state="disabled")

    @staticmethod
    def _open_file(path):
        if not os.path.exists(path):
            messagebox.showinfo("Отчёт", "Файл ещё не создан: " + path)
            return
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    def open_csv_report(self):
        self._open_file(config.ISSUES_CSV)

    def open_html_report(self):
        self._open_file(config.REPORT_HTML)

    def on_close(self):
        self.services.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
