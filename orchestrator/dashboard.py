"""Сводка для автономного HTML-отчёта. Не меняет результаты проверок."""
import csv
import sqlite3
from contextlib import closing
from datetime import datetime
from html import escape
from pathlib import Path

import config
import validator

STAGES = [
    ("Проверка файлов", "Файлы"), ("Проверка даты загрузки", "Дата"),
    ("Проверка атрибутов", "Атрибуты"), ("Проверка ключей", "Ключи"),
    ("Проверка связей", "Связи"), ("Расчёт", "Расчёт"),
]
MARK = {"success": "✓", "warning": "!", "error": "×", "skipped": "↷"}
SOURCES = {"olb": "OLB", "calypso": "Calypso", "cbonds": "Cbonds"}


def number(n):
    return f"{n:,}".replace(",", " ")


def duration(start, end):
    seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return f"{int(seconds)} с" if seconds >= 1 else "&lt;1 с"


def history(process_id, labels):
    # Учитываем только завершённые процессы вплоть до выбранного запуска.
    try:
        uri = Path(config.DB_PATH).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            runs = db.execute("""
                SELECT process_id, started_at, finished_at, status FROM process
                WHERE finished_at IS NOT NULL AND rowid <=
                    (SELECT rowid FROM process WHERE process_id = ?)
                ORDER BY rowid DESC LIMIT 10
            """, (process_id,)).fetchall()
        bars = []
        for pid, start, end, state in reversed(runs):
            seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
            info = f"{escape(start)} · {escape(pid)} · {escape(labels.get(state, state))} · {duration(start, end)}"
            bars.append((seconds, info, state))
    except (sqlite3.Error, ValueError, TypeError, OSError):
        return "История запусков недоступна"
    if not bars:
        return "Нет завершённых запусков"
    peak = max(1, max(t for t, _, _ in bars))
    result = '<div class="bars">'
    for i, (t, info, state) in enumerate(bars):
        current = 'true' if i == len(bars)-1 else 'false'
        result += (f'<button class="{escape(state)}" title="{info}" aria-pressed="{current}" '
                   f'onclick="showRun(this)"><b>{int(t) if t >= 1 else "&lt;1"}</b>'
                   f'<i style="height:{max(5, 65*t/peak):.1f}px"></i>{MARK.get(state, "·")}</button>')
    return result + f'</div><div id="run">{bars[-1][1]}</div>'


def inventory(services):
    # Снимок входных CSV на момент отчёта, включая файлы с ошибками структуры.
    counts = {}
    seen = set()
    try:
        rules = validator.load_rules()["services"]
        for service in services:
            for table in rules[service]["tables"]:
                path = validator.find_file(table)
                if not path or path in seen:
                    continue
                seen.add(path)
                prefix = table.split("_")[0]
                name = SOURCES.get(prefix, prefix)
                files, rows = counts.get(name, (0, 0))
                counts[name] = files + 1, rows + len(validator.read_table(path)[1])
    except (OSError, KeyError, ValueError, csv.Error):
        return "—", "—", "Не удалось прочитать входные таблицы"
    total = sum(rows for _, rows in counts.values())
    parts, legend = [], []
    for i, (name, (files, rows)) in enumerate(counts.items()):
        color = ("#3864e8", "#13a89c", "#9060d6")[i % 3]
        parts.append(f'<i style="background:{color};width:{100*rows/max(total,1)}%"></i>')
        legend.append(f'<div class="source"><span><em style="background:{color}"></em>{escape(name)}</span>'
                      f'<small>{files} CSV</small><b>{number(rows)}</b></div>')
    return len(seen), number(total), '<div class="split">' + ''.join(parts) + '</div>' + (''.join(legend) or 'Файлы не найдены')


def styles():
    return Path(__file__).with_name("dashboard.css").read_text(encoding="utf-8")


def render(pid, date, status, steps, issues, names, labels):
    services = [s for s in names if any(r["service"] == s for r in steps)]
    files, rows, plot = inventory(services)
    index = {(r["service"], r["step"]): (i, r) for i, r in enumerate(steps)}
    grid = '<div class="flow"><small>Контур</small>'
    grid += ''.join(f'<small>{title}</small>' for _, title in STAGES)
    alerts = []
    for service in services:
        grid += f'<b>{names[service]}</b>'
        for stage, _ in STAGES:
            if (service, stage) not in index:
                grid += '<span title="Нет записи о выполнении">—</span>'
                continue
            i, step = index[service, stage]
            state = step["status"]
            hint = escape(labels.get(state, state) + " · " + step["message"])
            grid += (f'<a href="#step{i}" class="{escape(state)}" title="{hint}" '
                     f'aria-label="{names[service]} · {stage} · {hint}">{MARK.get(state, "·")}</a>')
            if state in ("warning", "error"):
                alerts.append(f'<p class="{state}"><b>{names[service]} · {stage}</b> — {escape(step["message"])}</p>')
    elapsed = duration(min(r["started_at"] for r in steps), max(r["finished_at"] for r in steps)) if steps else "—"
    ok = sum(r["status"] == "success" for r in steps)
    metrics = [("Входные CSV", files), ("Строк в CSV", rows), ("Успешные шаги", f"{ok} / {len(steps)}"),
               ("Проблемы в данных", len(issues)), ("Время по шагам", elapsed)]
    tiles = ''.join(f'<div>{caption}<strong>{value}</strong></div>' for caption, value in metrics)
    totals = {state: sum(r["status"] == state for r in steps) for state in MARK}
    return f"""
    <header>
      <div class="top"><small>ОРКЕСТРАТОР &nbsp; / &nbsp; РЫНОЧНЫЕ РИСКИ</small>
      <strong class="badge {escape(status)}">{escape(labels.get(status,status))}</strong></div>
      <h1>Отчёт за {escape(date)}</h1>
      <div class="stamp">Процесс {escape(pid)} &nbsp; · &nbsp; Сформирован {datetime.now():%d.%m.%Y в %H:%M:%S}</div>
      <section>{tiles}</section>
    </header>
    <div class="card">
      <h2>Этапы выполнения</h2>
      <div class="scroll">{grid}</div></div>
      <small>✓ Успешно ({ok})　 ! Предупреждения ({totals['warning']})　 × Ошибки ({totals['error']})　 ↷ Пропущено ({totals['skipped']})　 — Нет записи</small>
      <div class="note">Выберите этап, чтобы перейти к его записи в журнале.</div>
      {''.join(alerts)}
    </div>
    <div class="pair">
      <div class="card"><h2>Строки по источникам</h2>{plot}</div>
      <div class="card"><h2>История запусков <small>Длительность, с</small></h2>{history(pid, labels)}</div>
    </div>
    <script>
    function showRun(button) {{
      document.querySelectorAll('.bars button').forEach(b => b.setAttribute('aria-pressed', b === button));
      document.getElementById('run').textContent = button.title;
    }}
    </script>"""
