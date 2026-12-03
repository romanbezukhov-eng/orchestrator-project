# Микросервис 1: Брокер (расчёт рыночного риска и обеспечения по клиентским позициям).
#
# Поддерживает два режима запуска (из папки проекта):
#   1) Через uvicorn: uvicorn services.broker_service:app --port 8001
#   2) Встроенный HTTP-сервер (без внешних зависимостей): python -m services.broker_service --port 8001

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


def calculate_broker_risk():
    positions = _read_csv("olb_rtsposition.csv")
    clients = _read_csv("olb_rtsclients.csv")
    contracts = _read_csv("olb_rtscontract.csv")
    remains = _read_csv("olb_remains.csv")

    lot_by_instr = {
        r["instr_short"]: float(r.get("lot") or 1.0)
        for r in contracts
    }
    go_by_instr = {
        r["instr_short"]: (float(r.get("go_buy") or 0.0), float(r.get("go_sell") or 0.0))
        for r in contracts
    }
    coef_by_acc = {
        r["account"]: float(r.get("coef_go") or 1.0)
        for r in clients
    }

    total_exposure = 0.0
    total_market_risk = 0.0
    total_go_required = 0.0
    active_accounts = set()

    for pos in positions:
        acc = pos["account"]
        ins = pos["instr_short"]
        qty = float(pos.get("cur_net") or 0.0)
        price = float(pos.get("price") or 0.0)
        risk_rate = float(pos.get("market_risk") or 0.0)
        lot = lot_by_instr.get(ins, 1.0)
        go_buy, go_sell = go_by_instr.get(ins, (0.0, 0.0))
        coef_go = coef_by_acc.get(acc, 1.0)

        exposure = abs(qty) * price
        total_exposure += exposure
        total_market_risk += exposure * risk_rate
        unit_go = go_buy if qty >= 0 else go_sell
        total_go_required += abs(qty) * unit_go * coef_go * (1.0 if lot <= 0 else 1.0)
        if qty != 0:
            active_accounts.add(acc)

    total_remains = sum(float(r.get("positionvalue") or 0.0) + float(r.get("currentamount") or 0.0) for r in remains)

    return {
        "positions_count": len(positions),
        "clients_count": len(clients),
        "active_clients": len(active_accounts),
        "exposure_rub": round(total_exposure, 2),
        "market_risk_rub": round(total_market_risk, 2),
        "go_required_rub": round(total_go_required, 2),
        "remains_rub": round(total_remains, 2),
    }


def execute_run(process_id: str, fail: bool = False):
    print(f"Брокер: получен запрос на расчёт (Process ID {process_id})", flush=True)
    if fail:
        print(f"Брокер: симуляция сбоя расчёта для процесса {process_id}", flush=True)
        return 500, {
            "process_id": process_id,
            "service": "broker",
            "status": "error",
            "message": "ошибка расчёта брокера (режим проверки сбоя fail=true)",
        }

    metrics = calculate_broker_risk()
    risk_mln = metrics["market_risk_rub"] / 1_000_000
    go_mln = metrics["go_required_rub"] / 1_000_000
    summary = (
        f"расчёт выполнен: позиций {metrics['positions_count']}, "
        f"клиентов {metrics['clients_count']}, "
        f"рыночный риск {risk_mln:,.2f} млн руб., ГО {go_mln:,.2f} млн руб."
    ).replace(",", " ")
    print(f"Брокер: {summary}", flush=True)
    return 200, {
        "process_id": process_id,
        "service": "broker",
        "status": "success",
        "message": summary,
        "metrics": metrics,
    }


try:
    from fastapi import FastAPI, Header, Query
    from fastapi.responses import JSONResponse

    app = FastAPI(title="Broker Risk Service")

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


class _BrokerHandler(BaseHTTPRequestHandler):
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
    parser = argparse.ArgumentParser(description="Микросервис расчёта рисков брокера")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), _BrokerHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
