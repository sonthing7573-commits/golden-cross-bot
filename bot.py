"""
골든크로스 자동매매 봇 (토스증권).

하루 한 번, 미국 정규장 중에 실행:
  1) 종목별 일봉을 받아 50일선/200일선 상태 계산 (오늘 진행 중인 봉은 제외)
  2) 데드크로스 상태인데 봇이 산 종목 → 전량 시장가 매도
  3) 새로 골든크로스 난 종목 → 종목당 정해진 금액만큼 시장가 금액 매수 (소수점)
  4) 모든 판단과 주문을 logs/ 에 기록

안전장치
- 기본은 테스트 모드: 주문은 안 넣고 "이렇게 주문했을 것"만 기록
- 실전 주문은 .env 의 LIVE_TRADING=true 와 --live 옵션이 둘 다 있어야 나감
- 폴더에 STOP 파일이 있으면 아무것도 안 하고 종료 (긴급 정지)
- 봇이 직접 산 종목만 팔고, 원래 갖고 있던 종목은 절대 건드리지 않음
- 한 번에 최대 주문 수, 주문 간격, 총 투자 한도, 같은 날 중복 주문 방지

사용 예
  python bot.py                     # 테스트 모드 (토스 API로 시세·잔고 조회, 주문은 안 함)
  python bot.py --data yfinance     # API 키 없이 신호만 확인
  python bot.py --live              # 실전 (.env 에 LIVE_TRADING=true 필요)
"""
import argparse
import csv
import json
import logging
import math
import os
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

import config
import universe
from strategy import last_cross, rsi

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(HERE, "state")
LOG_DIR = os.path.join(HERE, "logs")
LEDGER_PATH = os.path.join(STATE_DIR, "ledger.json")
ORDERS_CSV = os.path.join(LOG_DIR, "orders.csv")
SNAPSHOT_PATH = os.path.join(STATE_DIR, "last_run.json")
NAMES_PATH = os.path.join(STATE_DIR, "names.json")
BALANCE_PATH = os.path.join(STATE_DIR, "balance.json")
STOP_FILE = os.path.join(HERE, "STOP")
KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")

log = logging.getLogger("bot")


# ─────────────────────────── 유틸 ───────────────────────────
def load_env(path=os.path.join(HERE, ".env")):
    """python-dotenv 없이 .env 읽기 (KEY=VALUE 형식)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def setup_logging(now_kst):
    os.makedirs(LOG_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(logging.INFO)
    log.handlers.clear()
    fh = logging.FileHandler(os.path.join(LOG_DIR, f"bot_{now_kst:%Y%m%d}.log"), encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    log.addHandler(fh)
    log.addHandler(sh)


def load_ledger(path=None):
    path = path or LEDGER_PATH
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"positions": {}, "last_order": {}}


def save_ledger(ledger, path=None):
    path = path or LEDGER_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def append_order_csv(row, path=None):
    path = path or ORDERS_CSV
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


# ─────────────────────────── 판단 (순수 함수) ───────────────────────────
@dataclass
class Order:
    symbol: str
    side: str            # BUY / SELL
    amount_usd: float = 0.0
    quantity: str = ""
    reason: str = ""
    step_bar: str = ""   # 이 주문의 근거가 된 마지막 완성 봉 날짜 (분할 간격 계산용)
    kind: str = ""       # "TP" = 익절(절반 매도)


def _fmt_qty(q: float) -> str:
    """소수점 6자리에서 내림한 수량 문자열."""
    q = math.floor(q * 1e6) / 1e6
    return f"{q:.6f}".rstrip("0").rstrip(".")


def plan_orders(signals, holdings, ledger, buying_power_usd, open_order_symbols, today, cfg=config):
    """
    signals: {symbol: (state, days_since_cross, cross_type, bar_dates)}
      bar_dates: 최근 완성 봉 날짜 문자열 목록 (오래된 → 최신)
    holdings: {symbol: {"quantity": float, "quantity_str": str, "value": float}}
    ledger: {"positions": {symbol: {"level": k, "dir": 1|-1, "step_bar": "YYYY-MM-DD", ...}},
             "last_order": {symbol: "YYYY-MM-DD"}}
    반환: (orders, notes)

    분할 매매
    - 골든크로스 상태: 보유 단계(level)를 SPLIT_COUNT까지 한 단계씩 올림 (1회 = 종목 한도 / SPLIT_COUNT)
    - 데드크로스 상태: 한 단계씩 내림 (1회 = 보유 수량 / 남은 단계, 마지막은 전량)
    - 회차 사이는 SPLIT_INTERVAL_DAYS 거래일 이상. 방향이 바뀌면 바로 실행.
    """
    n = max(1, int(getattr(cfg, "SPLIT_COUNT", 1)))
    gap = int(getattr(cfg, "SPLIT_INTERVAL_DAYS", 1))
    tranche = cfg.PER_STOCK_BUDGET_USD / n
    owned = ledger.get("positions", {})
    last_order = ledger.get("last_order", {})
    sells, buys, notes = [], [], []

    for sym, sig in signals.items():
        state, days, ctype = sig[0], sig[1], sig[2]
        bars = list(sig[3]) if len(sig) > 3 and sig[3] is not None else []
        step_bar = bars[-1] if bars else today
        h = holdings.get(sym)
        qty = h["quantity"] if h else 0.0
        pos = owned.get(sym)
        level = min(int(pos.get("level", n)), n) if pos is not None else 0

        if state is None:
            notes.append(f"{sym}: 데이터 부족(200일 미만) → 건너뜀")
            continue
        if last_order.get(sym) == today:
            notes.append(f"{sym}: 오늘 이미 주문함 → 건너뜀")
            continue
        if sym in open_order_symbols:
            notes.append(f"{sym}: 체결 대기 중인 주문 있음 → 건너뜀")
            continue

        want = 1 if state == 1 else -1
        if pos is not None and pos.get("dir") == want:
            since = sum(1 for d in bars if d > pos.get("step_bar", ""))
            wait = max(0, gap - since)
        else:
            wait = 0

        if want == -1 and pos is not None:
            if qty <= 0:
                notes.append(f"{sym}: 봇 장부엔 있는데 실제 보유 0 → 장부에서 정리")
                continue
            if wait:
                notes.append(f"{sym}: 데드크로스 분할 매도 중, 다음 회차까지 {wait}거래일 (남은 {max(level, 1)}회)")
                continue
            q = h["quantity_str"] if level <= 1 else _fmt_qty(qty / level)
            if float(q) <= 0:
                q = h["quantity_str"]
            label = "전량" if level <= 1 else f"1/{level}"
            sells.append(Order(sym, "SELL", quantity=q, step_bar=step_bar,
                               reason=(f"데드크로스 분할 매도 ({label}, 남은 {max(level, 1)}회 중 1회)" if n > 1
                                       else f"데드크로스 ({days}일 전) 전량 매도")))
        elif want == 1:
            rsi_v = sig[4] if len(sig) > 4 else None
            tp = getattr(cfg, "TAKE_PROFIT_PCT", 0) / 100.0
            if pos is not None and qty > 0 and tp > 0 and not pos.get("tp_done"):
                inv = float(pos.get("invested_usd") or pos.get("amount_usd") or 0)
                ret = (h["value"] / inv - 1) if inv > 0 else None
                ob = getattr(cfg, "RSI_OVERBOUGHT", 0)
                if ret is not None and ret >= tp and (not ob or (rsi_v is not None and rsi_v >= ob)):
                    q = _fmt_qty(qty * getattr(cfg, "TAKE_PROFIT_SELL_FRACTION", 0.5))
                    if float(q) > 0:
                        sells.append(Order(sym, "SELL", quantity=q, step_bar=step_bar, kind="TP",
                                           reason=f"익절: 수익 {ret:+.0%}, RSI {rsi_v:.0f} 과매수 → 절반 매도"))
                        continue
            if pos is not None:
                if level >= n:
                    continue
                if wait:
                    notes.append(f"{sym}: 골든크로스 분할 매수 중, 다음 회차까지 {wait}거래일 ({level}/{n}회 완료)")
                    continue
                buys.append((-1, sym, f"골든크로스 분할 매수 {level + 1}/{n}회차", step_bar))
            else:
                if qty > 0:
                    notes.append(f"{sym}: 직접 보유 중인 종목이라 봇이 관리하지 않음")
                    continue
                if cfg.BUY_ONLY_ON_FRESH_CROSS and not (ctype == "golden" and days is not None
                                                        and days <= cfg.FRESH_CROSS_DAYS):
                    notes.append(f"{sym}: 상승 추세지만 골든크로스가 {days}일 전이라 새로 매수하지 않음")
                    continue
                buys.append((days if days is not None else 9999, sym,
                             f"골든크로스 ({days}일 전)" + (f" 분할 매수 1/{n}회차" if n > 1 else ""), step_bar))

    # 예산: 봇이 관리하는 종목의 현재 평가금액
    bot_value = sum(holdings[s]["value"] for s in owned if s in holdings)
    room = max(0.0, cfg.TOTAL_BUDGET_USD - bot_value)
    cash = max(0.0, buying_power_usd)

    orders = sells[: cfg.MAX_ORDERS_PER_RUN]
    if len(sells) > len(orders):
        notes.append(f"매도 {len(sells) - len(orders)}건은 주문 한도 때문에 다음 실행으로 미룸")

    # 이미 분할 매수 중인 종목(-1)을 먼저, 그다음 최근 크로스 순
    for _, sym, reason, sb in sorted(buys):
        if len(orders) >= cfg.MAX_ORDERS_PER_RUN:
            notes.append(f"{sym}: 이번 실행 주문 한도({cfg.MAX_ORDERS_PER_RUN}건) 초과 → 다음 실행")
            continue
        amt = min(tranche, room, cash)
        if amt < cfg.MIN_ORDER_USD:
            why = "총 투자 한도 도달" if room < cfg.MIN_ORDER_USD else "달러 매수 가능 금액 부족"
            notes.append(f"{sym}: 매수 신호지만 {why} → 매수 안 함")
            continue
        amt = float(int(amt * 100) / 100)
        orders.append(Order(sym, "BUY", amount_usd=amt, reason=reason, step_bar=sb))
        room -= amt
        cash -= amt
    return orders, notes


# ─────────────────────────── 데이터 ───────────────────────────
DETAILS = {}   # 대시보드용: 종목별 마지막 종가와 이동평균


def _remember(sym, closes):
    if not len(closes):
        return
    c = closes.astype(float)
    DETAILS[sym] = {
        "last_bar": str(c.index[-1]),
        "close": float(c.iloc[-1]),
        "sma_s": float(c.tail(config.SHORT_WINDOW).mean()) if len(c) >= config.SHORT_WINDOW else None,
        "sma_l": float(c.tail(config.LONG_WINDOW).mean()) if len(c) >= config.LONG_WINDOW else None,
        "rsi": _last_rsi(c),
    }


def _last_rsi(closes):
    try:
        v = rsi(closes.astype(float), getattr(config, "RSI_PERIOD", 14)).iloc[-1]
        return None if pd.isna(v) else float(v)
    except Exception:
        return None
def completed_closes_from_toss(candles, us_today):
    """토스 캔들 → 종가 Series. 오늘(미국 날짜) 진행 중인 봉은 제외."""
    if not candles:
        return pd.Series(dtype=float)
    ts = pd.to_datetime([c["timestamp"] for c in candles], utc=True).tz_convert(NY)
    s = pd.Series([float(c["closePrice"]) for c in candles], index=ts.date)
    s = s[~s.index.duplicated(keep="last")]
    if us_today is not None:
        s = s[[d < us_today for d in s.index]]
    return s


def fetch_signals_toss(client, symbols, us_today):
    out = {}
    for sym in symbols:
        try:
            closes = completed_closes_from_toss(client.get_daily_candles(sym, total=400), us_today)
            _remember(sym, closes)
            out[sym] = last_cross(closes, config.SHORT_WINDOW, config.LONG_WINDOW) + \
                ([str(d) for d in closes.index[-40:]], _last_rsi(closes))
            if len(closes):
                log.info(f"  {sym}: 마지막 완성 봉 {closes.index[-1]} 종가 {closes.iloc[-1]:.2f} → 상태 {out[sym][0]}, 크로스 {out[sym][2]} {out[sym][1]}일 전")
        except Exception as e:  # 한 종목 실패가 전체를 막지 않게
            log.warning(f"  {sym}: 시세 조회 실패 ({e}) → 건너뜀")
            out[sym] = (None, None, None, [])
        time.sleep(config.REQUEST_INTERVAL_SEC)
    return out


def fetch_signals_yfinance(symbols, us_today):
    import yfinance as yf
    ymap = {universe.to_yahoo(s): s for s in symbols}
    raw = yf.download(list(ymap), period="2y", auto_adjust=True, progress=False, group_by="column")
    closes = raw["Close"].rename(columns=ymap)
    out = {}
    for sym in symbols:
        s = closes[sym].dropna() if sym in closes else pd.Series(dtype=float)
        s.index = [d.date() for d in s.index]
        s = s[[d < us_today for d in s.index]]
        _remember(sym, s)
        out[sym] = last_cross(s, config.SHORT_WINDOW, config.LONG_WINDOW) + ([str(d) for d in s.index[-40:]], _last_rsi(s))
        if len(s):
            log.info(f"  {sym}: 마지막 완성 봉 {s.index[-1]} 종가 {s.iloc[-1]:.2f} → 상태 {out[sym][0]}, 크로스 {out[sym][2]} {out[sym][1]}일 전")
    return out


def refresh_names(client, symbols, holdings_raw=None):
    """종목 한글 이름을 state/names.json 에 모아둠 (대시보드 표시용). 실패해도 봇은 계속."""
    path = NAMES_PATH
    try:
        with open(path, encoding="utf-8") as f:
            names = json.load(f)
    except (OSError, ValueError):
        names = {}
    for it in (holdings_raw or {}).get("items", []):
        if it.get("symbol") and it.get("name"):
            names[it["symbol"]] = it["name"]
    missing = [s for s in symbols if s not in names]
    if missing:
        try:
            names.update(client.get_stock_names(missing))
        except Exception as e:
            log.warning(f"종목 이름 조회 실패 ({e}) → 대시보드에 코드만 표시")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(names, f, ensure_ascii=False, indent=0)
    except OSError:
        pass
    return names


def save_balance(client, raw, usd, now_kst):
    """계좌 잔고를 state/balance.json 에 저장 (대시보드 '내 계좌' 표시용)."""
    try:
        r = client._request("GET", "/api/v1/buying-power", params={"currency": "KRW"}, account=True)
        krw = float(r["cashBuyingPower"])
    except Exception:
        krw = None
    items = []
    for it in (raw or {}).get("items", []):
        mv = it.get("marketValue") or {}
        pl = it.get("profitLoss") or {}
        items.append({"symbol": it.get("symbol"), "name": it.get("name"), "country": it.get("marketCountry"),
                      "currency": it.get("currency"), "quantity": it.get("quantity"),
                      "value": float(mv.get("amount") or 0), "pl_rate": float(pl.get("rate") or 0)})
    items.sort(key=lambda x: -x["value"])
    bal = {"time_kst": now_kst.isoformat(timespec="seconds"), "usd_cash": usd, "krw_cash": krw, "items": items}
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(BALANCE_PATH, "w", encoding="utf-8") as f:
            json.dump(bal, f, ensure_ascii=False, indent=1)
    except OSError as e:
        log.warning(f"잔고 저장 실패: {e}")
    return bal


def show_balance(client, now_kst):
    """잔고 조회 전용. 주문 없음. 화면에 보여주고 저장한 뒤 대시보드를 다시 만듦."""
    bal = save_balance(client, client.get_holdings(), client.get_buying_power_usd(), now_kst)
    items, usd, krw = bal["items"], bal["usd_cash"], bal["krw_cash"]
    log.info(f"잔고 ({now_kst:%Y-%m-%d %H:%M} KST)")
    log.info(f"  달러 현금(매수 가능): ${usd:,.2f}")
    if krw is not None:
        log.info(f"  원화 현금(매수 가능): {krw:,.0f}원")
    us = [i for i in items if i["currency"] == "USD"]
    log.info(f"  미국 주식 {len(us)}종목, 평가금액 ${sum(i['value'] for i in us):,.2f}")
    for i in items:
        cur = "$" if i["currency"] == "USD" else "₩"
        log.info(f"    {i['symbol']:<6} {i['name'] or '':<16} {i['quantity']:>10}  {cur}{i['value']:,.2f}  ({i['pl_rate']:+.1%})")
    try:
        import dashboard
        dashboard.BALANCE, dashboard.LEDGER = BALANCE_PATH, LEDGER_PATH
        log.info(f"대시보드: {dashboard.build()}")
    except Exception as e:
        log.warning(f"대시보드 만들기 실패: {e}")
    return 0


def parse_holdings(raw):
    out = {}
    for it in (raw or {}).get("items", []):
        if it.get("marketCountry") not in (None, "US"):
            continue
        qty_str = str(it.get("quantity", "0"))
        q = float(qty_str)
        if q <= 0:
            continue
        mv = it.get("marketValue") or {}
        out[it["symbol"]] = {"quantity": q, "quantity_str": qty_str, "value": float(mv.get("amount") or 0)}
    return out


def market_window(calendar, now_kst, cfg=config):
    """(주문 가능 여부, 미국 오늘 날짜, 설명)"""
    today = (calendar or {}).get("today") or {}
    reg = today.get("regularMarket")
    us_date = datetime.strptime(today["date"], "%Y-%m-%d").date() if today.get("date") else None
    if not reg:
        return False, us_date, "오늘은 미국 정규장 휴장"
    start = datetime.fromisoformat(reg["startTime"]).astimezone(KST)
    end = datetime.fromisoformat(reg["endTime"]).astimezone(KST)
    w0 = start + timedelta(minutes=cfg.TRADE_WINDOW_AFTER_OPEN_MIN)
    w1 = end - timedelta(minutes=cfg.TRADE_WINDOW_BEFORE_CLOSE_MIN)
    desc = f"정규장 {start:%m-%d %H:%M}~{end:%H:%M} KST, 주문 가능 {w0:%H:%M}~{w1:%H:%M}"
    return (w0 <= now_kst <= w1), us_date, desc


# ─────────────────────────── 실행 ───────────────────────────
def _record_step(ledger, o, today, direction, order_id):
    """분할 단계 기록. 매수면 level+1, 매도면 level-1 (0이 되면 장부에서 삭제)."""
    n = max(1, int(getattr(config, "SPLIT_COUNT", 1)))
    pos = ledger["positions"].get(o.symbol)
    if getattr(o, "kind", "") == "TP":
        if pos is not None:
            pos["tp_done"] = True
            pos["last_order_id"] = order_id
        return
    if direction > 0:
        pos = pos or {"since": today, "level": 0, "invested_usd": 0.0}
        pos["level"] = min(n, int(pos.get("level", 0)) + 1)
        pos["invested_usd"] = round(float(pos.get("invested_usd", 0)) + o.amount_usd, 2)
    else:
        if pos is None:
            return
        pos["level"] = min(n, int(pos.get("level", n))) - 1
        if pos["level"] <= 0:
            ledger["positions"].pop(o.symbol, None)
            return
    pos["dir"] = direction
    pos["step_bar"] = o.step_bar
    pos["last_order_id"] = order_id
    ledger["positions"][o.symbol] = pos


def execute(client, orders, ledger, live, today, now_kst):
    mode = "LIVE" if live else "DRY-RUN"
    for i, o in enumerate(orders):
        coid = f"gc-{today.replace('-', '')}-{o.symbol.replace('.', '_')}-{o.side}"[:36]
        row = {"time_kst": now_kst.isoformat(timespec="seconds"), "mode": mode, "symbol": o.symbol,
               "side": o.side, "amount_usd": o.amount_usd or "", "quantity": o.quantity,
               "reason": o.reason, "order_id": "", "status": ""}
        what = f"{o.symbol} {'매수 $' + format(o.amount_usd, '.2f') if o.side == 'BUY' else '매도 ' + o.quantity + '주'} ({o.reason})"
        if not live:
            # 테스트 모드는 주문 기록(orders.csv)에 남기지 않음 → 실제 주문 기록만 깔끔하게 유지
            log.info(f"[테스트] 주문했을 것: {what}")
            continue
        from toss_client import TossAPIError
        # 보내기 전에 "오늘 주문함"을 먼저 기록 → 응답이 끊겨도 같은 날 다시 주문하지 않음
        ledger["last_order"][o.symbol] = today
        save_ledger(ledger)
        try:
            if o.side == "BUY":
                res = client.buy_amount_usd(o.symbol, o.amount_usd, coid)
                _record_step(ledger, o, today, +1, res.get("orderId"))
            else:
                res = client.sell_quantity_market(o.symbol, o.quantity, coid)
                _record_step(ledger, o, today, -1, res.get("orderId"))
            save_ledger(ledger)
            row.update(order_id=res.get("orderId", ""), status="submitted")
            log.info(f"[실전] 주문 접수: {what} → orderId={res.get('orderId')}")
        except TossAPIError as e:      # 토스가 명확히 거절 → 주문 없음
            row["status"] = f"rejected: {e}"
            log.error(f"[실전] 주문 거절: {what} → {e}")
        except Exception as e:         # 네트워크 끊김 등 → 접수됐을 수도 있음
            if o.side == "BUY":
                # 장부에 남겨둠: 다음 날 실제 보유가 없으면 자동 정리, 있으면 봇 종목으로 관리
                _record_step(ledger, o, today, +1, None)
                ledger["positions"][o.symbol]["uncertain"] = True
                save_ledger(ledger)
            row["status"] = f"unknown: {e}"
            log.error(f"[실전] 주문 결과 불확실: {what} → {e}. 토스증권 앱에서 확인하세요.")
        append_order_csv(row)
        if i < len(orders) - 1:
            time.sleep(config.ORDER_INTERVAL_SEC)


def explain_api_error(e):
    """토스 API 오류를 사람이 알아들을 말로. 키 값은 절대 출력하지 않음."""
    hints = {
        401: "키가 틀렸거나 만료됐어요. .env 의 TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 을 다시 확인하세요 (앞뒤 공백, 줄바꿈 주의).",
        403: "허용 IP가 아니에요. 토스증권 웹 → 설정 → Open API → 허용 IP 관리에 지금 인터넷의 공인 IP를 등록하세요 (터미널: curl ifconfig.me).",
        429: "호출이 너무 많아요. 잠시 후 다시 실행하세요.",
    }
    hint = hints.get(e.status, "")
    if not hint and "client" in str(e.code):
        hint = hints[401]
    return f"토스 API 오류 [{e.status}] {e.code} {e.message} → {hint}".strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description="골든크로스 자동매매 봇")
    ap.add_argument("--live", action="store_true", help="실전 주문 (.env 의 LIVE_TRADING=true 도 필요)")
    ap.add_argument("--data", choices=["toss", "yfinance"], default=None,
                    help="시세 출처. 기본: 추천 모드면 yfinance, 아니면 toss. yfinance 는 주문 없이 신호만")
    ap.add_argument("--ignore-hours", action="store_true", help="장 시간 확인 생략 (테스트 모드에서만)")
    ap.add_argument("--names-only", action="store_true", help="종목 한글 이름만 받아서 대시보드에 반영하고 끝냄")
    ap.add_argument("--balance", action="store_true", help="지금 잔고(달러·원화 현금, 보유 주식)만 조회해서 보여주고 끝냄")
    args = ap.parse_args(argv)

    load_env()
    now_kst = datetime.now(KST)
    setup_logging(now_kst)
    signal_only = bool(getattr(config, "SIGNAL_ONLY", False))
    if args.balance or args.names_only:
        args.data = "toss"          # 잔고·종목명 조회는 토스에서만 가능
    if args.data is None:
        args.data = "yfinance" if signal_only else "toss"

    if os.path.exists(STOP_FILE):
        log.warning("STOP 파일이 있어서 종료합니다. 다시 돌리려면 STOP 파일을 지우세요.")
        return 0

    live = (args.live and os.environ.get("LIVE_TRADING", "").lower() == "true" and args.data == "toss"
            and not signal_only)
    if args.live and signal_only:
        log.warning("config.py 의 SIGNAL_ONLY = True (추천 모드)라서 주문하지 않아요.")
    elif args.live and not live:
        log.warning("--live 를 줬지만 .env 에 LIVE_TRADING=true 가 없어서 테스트 모드로 실행합니다.")
    mode_name = "추천" if signal_only else ("실전" if live else "테스트")
    log.info(f"===== 시작 ({mode_name} 모드, 시세: {args.data}) =====")

    ledger = load_ledger()
    symbols = universe.get_symbols()
    # 목록에서 빠졌어도 봇이 산 종목은 계속 지켜봤다가 데드크로스 때 팔아요 (새로 사지는 않음)
    extra = [s for s in ledger.get("positions", {}) if s not in symbols]
    if extra:
        log.info(f"목록 밖이지만 봇이 보유 중이라 계속 관리: {', '.join(extra)}")
    symbols = symbols + extra

    desc = ""
    if args.data == "yfinance":
        ny_now = now_kst.astimezone(NY)
        us_today = ny_now.date()
        if ny_now.weekday() < 5 and (ny_now.hour, ny_now.minute) >= (16, 20):
            us_today = us_today + timedelta(days=1)   # 장 마감 후: 오늘 종가까지 포함
        signals = fetch_signals_yfinance(symbols, us_today)
        holdings, cash, open_syms = {}, config.TOTAL_BUDGET_USD, set()
        client = None
    else:
        from toss_client import TossClient
        seq = (os.environ.get("TOSS_ACCOUNT_SEQ") or "").strip()
        if seq and not seq.isdigit():
            # 값은 절대 출력하지 않음 (키가 잘못 들어갔을 수 있음)
            log.error(".env 의 TOSS_ACCOUNT_SEQ 에 숫자가 아닌 값이 들어 있어요. 키를 잘못 넣은 것 같아요. "
                      "TOSS_ACCOUNT_SEQ= 뒤는 비워두세요.")
            return 1
        cid = (os.environ.get("TOSS_CLIENT_ID") or "").strip()
        csec = (os.environ.get("TOSS_CLIENT_SECRET") or "").strip()
        if not cid or not csec:
            log.error(".env 에 TOSS_CLIENT_ID 또는 TOSS_CLIENT_SECRET 이 비어 있어요.")
            return 1
        client = TossClient(cid, csec, config.TOSS_BASE_URL, account_seq=int(seq) if seq else None)
        if args.balance:
            return show_balance(client, now_kst)
        ok, us_today, desc = market_window(client.get_us_market_calendar(), now_kst)
        log.info(desc)
        if not ok and not args.names_only:
            if live or not args.ignore_hours:
                log.info("주문 가능 시간이 아니라 종료합니다.")
                return 0
            log.info("--ignore-hours: 시간 밖이지만 테스트로 계속 진행")
        if us_today is None:
            us_today = now_kst.astimezone(NY).date()
        holdings_raw = client.get_holdings()
        holdings = parse_holdings(holdings_raw)
        refresh_names(client, symbols, holdings_raw)
        if args.names_only:
            import dashboard
            dashboard.NAMES = NAMES_PATH
            log.info(f"종목 이름 저장 완료. 대시보드: {dashboard.build()}")
            return 0
        cash = client.get_buying_power_usd()
        save_balance(client, holdings_raw, cash, now_kst)
        open_syms = {o.get("symbol") for o in client.get_open_orders()}
        log.info(f"달러 매수 가능 금액 ${cash:,.2f}, 미국주식 보유 {len(holdings)}종목, 대기 주문 {len(open_syms)}건")
        signals = fetch_signals_toss(client, symbols, us_today)

    # 사용자가 직접 판 종목은 장부에서 정리
    for sym in list(ledger["positions"]):
        info = ledger["positions"][sym] or {}
        recent = info.get("since") == now_kst.strftime("%Y-%m-%d") or \
            ledger["last_order"].get(sym) == now_kst.strftime("%Y-%m-%d")
        if args.data == "toss" and sym not in holdings and sym not in open_syms and not recent:
            log.info(f"{sym}: 봇 장부에 있지만 보유하지 않음 → 장부에서 제거")
            if live:
                ledger["positions"].pop(sym)
    if live:
        save_ledger(ledger)

    today = now_kst.strftime("%Y-%m-%d")
    orders, notes = plan_orders(signals, holdings, ledger, cash, open_syms, today)
    for n in notes:
        log.info("  " + n)
    up = sum(1 for s in signals.values() if s[0] == 1)
    log.info(f"상승 추세 {up}/{len(signals)}종목 · 이번 주문 {len(orders)}건")
    execute(client, orders, ledger, live, today, now_kst)
    write_snapshot(now_kst, live, args.data, desc, cash, holdings, ledger, signals, orders, notes)
    if signal_only:
        notify_signals(signals, orders, ledger)
    log.info("===== 끝 =====")
    return 0


def notify_signals(signals, orders, ledger):
    """추천 모드: 맥 알림으로 오늘의 매수 추천 / 매도 신호를 알려줌. 새 종가가 없으면(휴장 등) 생략."""
    bars = [sig[3][-1] for sig in signals.values() if len(sig) > 3 and sig[3]]
    last_bar = max(bars) if bars else ""
    marker = os.path.join(os.path.dirname(SNAPSHOT_PATH), "last_notified_bar.txt")
    try:
        if last_bar and open(marker).read().strip() == last_bar:
            log.info(f"{last_bar} 종가 알림은 이미 보냈어요 → 생략")
            return
    except OSError:
        pass
    owned = ledger.get("positions", {})
    buys = [o.symbol for o in orders if o.side == "BUY"]
    sells = [sym for sym, sig in signals.items()
             if sig[0] == 0 and sig[2] == "dead" and sig[1] is not None
             and (sig[1] <= config.FRESH_CROSS_DAYS or sym in owned)]
    title = f"골든크로스 봇 · {last_bar} 마감"
    parts = [f"매수 추천 {len(buys)}건" + (f": {', '.join(buys[:8])}" if buys else ""),
             f"매도 신호 {len(sells)}건" + (f": {', '.join(sells[:8])}" if sells else "")]
    msg = " · ".join(parts)
    log.info(f"알림: {title} — {msg}")
    if sys.platform == "darwin":
        import subprocess
        esc = lambda t: t.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e", f'display notification "{esc(msg)}" with title "{esc(title)}" sound name "Glass"'],
                       check=False, timeout=10)
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w") as f:
            f.write(last_bar)
    except OSError:
        pass


def write_snapshot(now_kst, live, data, desc, cash, holdings, ledger, signals, orders, notes):
    """대시보드가 읽을 이번 실행 요약을 state/last_run.json 에 저장하고 dashboard.html 을 새로 만듦."""
    note_map = {}
    for n in notes:
        if ": " in n:
            k, v = n.split(": ", 1)
            note_map[k] = v
    owned = ledger.get("positions", {})
    snap = {
        "time_kst": now_kst.isoformat(timespec="seconds"),
        "mode": "LIVE" if live else "DRY",
        "data": data,
        "market": desc,
        "cash": cash,
        "bot_value": (sum(holdings[s]["value"] for s in owned if s in holdings) if data == "toss" else None),
        "holdings": {k: {"quantity": v["quantity"], "value": v["value"]} for k, v in holdings.items() if k in owned},
        "signals": [dict(symbol=sym, state=sig[0], days=sig[1], ctype=sig[2], **DETAILS.get(sym, {}))
                    for sym, sig in signals.items()],
        "orders": [asdict(o) for o in orders],
        "notes": note_map,
        "signal_only": bool(getattr(config, "SIGNAL_ONLY", False)),
        "sell_signals": [dict(symbol=sym, days=sig[1], held=sym in owned)
                         for sym, sig in signals.items()
                         if sig[0] == 0 and sig[2] == "dead" and sig[1] is not None
                         and (sig[1] <= config.FRESH_CROSS_DAYS or sym in owned)],
    }
    try:
        path = SNAPSHOT_PATH
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False, indent=1)
        import dashboard
        dashboard.SNAPSHOT, dashboard.LEDGER, dashboard.ORDERS = path, LEDGER_PATH, ORDERS_CSV
        dashboard.NAMES, dashboard.BALANCE = NAMES_PATH, BALANCE_PATH
        log.info(f"대시보드: {dashboard.build()}")
    except Exception as e:  # 대시보드 문제로 봇이 멈추면 안 됨
        log.warning(f"대시보드 만들기 실패: {e}")


def _run():
    from toss_client import TossAPIError
    try:
        return main()
    except TossAPIError as e:
        if not log.handlers:
            setup_logging(datetime.now(KST))
        log.error(explain_api_error(e))
        return 1


if __name__ == "__main__":
    sys.exit(_run())
