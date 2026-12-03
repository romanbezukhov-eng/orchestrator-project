# Микросервис 2: Торговая книга (расчёт рыночного риска, NPV портфеля и сделок РЕПО).
#
# Поддерживает два режима запуска (из папки проекта):
#   1) Через uvicorn: uvicorn services.trading_book_service:app --port 8002
#   2) Встроенный HTTP-сервер (без внешних зависимостей): python -m services.trading_book_service --port 8002

import argparse
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from urllib.parse import parse_qs, urlparse

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_DIR, "data")


def _read_csv(filename):
    path = os.path.join(DATA_DIR, filename)
    with open(path, encoding="utf-8-sig", newline="") as f:
        header = f.readline()
        delim = "$" if "$" in header else ";"
        f.seek(0)
        return list(csv.DictReader(f, delimiter=delim))


def calculate_trading_book_risk():
    live_trades = _read_csv("calypso_live_trades.csv")
    repo_trades = _read_csv("calypso_repo_trades.csv")
    sec_positions = _read_csv("calypso_vtb_securities_positions.csv")
    rm_items = _read_csv("calypso_rmdataitems.csv")

    total_npv_rub = sum(float(r.get("pricer_npv_rub_cbr_amt") or 0.0) for r in live_trades)
    repo_exposure = sum(abs(float(r.get("repo_current_principal") or 0.0)) for r in repo_trades)
    repo_collateral_adj = sum(
        abs(float(r.get("coll_value") or 0.0)) * (1.0 - float(r.get("haircut") or 0.0) / 100.0)
        for r in repo_trades
    )
    sec_market_val = sum(
        abs(float(r.get("position_quantity") or 0.0) * float(r.get("trade_price") or 0.0))
        for r in sec_positions
    )
    sens_abs_sum = sum(abs(float(r.get("value") or 0.0)) for r in rm_items)

    return {
        "live_trades_count": len(live_trades),
        "repo_trades_count": len(repo_trades),
        "sec_positions_count": len(sec_positions),
        "npv_rub": round(total_npv_rub, 2),
        "repo_exposure_rub": round(repo_exposure, 2),
        "repo_collateral_adj_rub": round(repo_collateral_adj, 2),
        "sec_market_val_rub": round(sec_market_val, 2),
        "risk_sensitivity_total": round(sens_abs_sum, 2),
    }


def execute_run(process_id: str, fail: bool = False):
    print(f"Торговая книга: получен запрос на расчёт (Process ID {process_id})", flush=True)
    if fail:
        print(f"Торговая книга: симуляция сбоя расчёта для процесса {process_id}", flush=True)
        return 500, {
            "process_id": process_id,
            "service": "trading_book",
            "status": "error",
            "message": "ошибка расчёта торговой книги (режим проверки сбоя fail=true)",
        }

    metrics = calculate_trading_book_risk()
    npv_mln = metrics["npv_rub"] / 1_000_000
    sens_mln = metrics["risk_sensitivity_total"] / 1_000_000
    summary = (
        f"расчёт выполнен: сделок {metrics['live_trades_count']}, "
        f"РЕПО {metrics['repo_trades_count']}, бумаг {metrics['sec_positions_count']}, "
        f"NPV {npv_mln:,.2f} млн руб., мера риска {sens_mln:,.2f} млн руб."
    ).replace(",", " ")
    print(f"Торговая книга: {summary}", flush=True)
    return 200, {
        "process_id": process_id,
        "service": "trading_book",
        "status": "success",
        "message": summary,
        "metrics": metrics,
    }


try:
    from fastapi import FastAPI, Header, Query
    from fastapi.responses import JSONResponse

    app = FastAPI(title="Trading Book Risk Service")

    @app.post("/run")
    def run(
        x_process_id: str = Header(..., alias="X-Process-ID"),
        x_simulate_error: str = Header("false", alias="X-Simulate-Error"),
        fail: bool = Query(False, description="Вернуть ошибку для проверки обработки сбоев"),
    ):
        should_fail = fail or x_simulate_error.lower() in ("1", "true", "yes")
        code, payload = execute_run(x_process_id, fail=should_fail)
        return JSONResponse(status_code=code, content=payload)

except ImportError:
    app = None


class _TradingBookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/run":
            self.send_response(404)
            self.end_headers()
            return
        process_id = self.headers.get("X-Process-ID", "unknown")
        sim_hdr = self.headers.get("X-Simulate-Error", "false").lower() in ("1", "true", "yes")
        qs = parse_qs(parsed.query)
        fail_param = qs.get("fail", ["false"])[0].lower() in ("1", "true", "yes")
        code, payload = execute_run(process_id, fail=(fail_param or sim_hdr))
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def main():
    parser = argparse.ArgumentParser(description="Микросервис расчёта рисков торговой книги")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), _TradingBookHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
