import os, sys, json, tempfile
from datetime import datetime, date
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot, config
from bot import plan_orders, completed_closes_from_toss, market_window, parse_holdings
KST = ZoneInfo("Asia/Seoul")
TODAY = "2026-11-25"

def H(q, v): return {"quantity": q, "quantity_str": str(q), "value": v}

import types
def CFG(**kw):
    base = {k: getattr(config, k) for k in dir(config) if k.isupper()}
    base.update(dict(PER_STOCK_BUDGET_USD=100, TOTAL_BUDGET_USD=5000, MIN_ORDER_USD=5,
                     SPLIT_COUNT=1, SPLIT_INTERVAL_DAYS=1, MAX_ORDERS_PER_RUN=10,
                     BUY_ONLY_ON_FRESH_CROSS=True, FRESH_CROSS_DAYS=3))
    base.update(kw)
    return types.SimpleNamespace(**base)
C1 = CFG()
def L(pos=(), last=None): return {"positions": {s: {} for s in pos}, "last_order": last or {}}

def test_sell_only_bot_owned_and_protect_manual():
    sig = {"AAPL": (0, 1, "dead"), "MSFT": (0, 1, "dead"), "NVDA": (1, 0, "golden")}
    hold = {"AAPL": H(0.5, 100), "MSFT": H(3, 1200), "NVDA": H(2, 300)}
    orders, notes = plan_orders(sig, hold, L(pos=["AAPL"]), 1000, set(), TODAY, cfg=C1)
    assert [(o.symbol, o.side) for o in orders] == [("AAPL", "SELL")]
    assert orders[0].quantity == "0.5"
    assert any("NVDA" in n and "직접 보유" in n for n in notes)

def test_fresh_cross_rule_and_budget():
    sig = {"A": (1, 0, "golden"), "B": (1, 2, "golden"), "C": (1, 30, "golden"), "D": (1, 1, "golden")}
    orders, notes = plan_orders(sig, {}, L(), buying_power_usd=250, open_order_symbols=set(), today=TODAY, cfg=C1)
    # freshest first: A(0), D(1), B(2) ; cash 250 with $100 each -> A 100, D 100, B 50 ; C stale
    assert [(o.symbol, o.amount_usd) for o in orders] == [("A", 100), ("D", 100), ("B", 50)]
    assert any(n.startswith("C:") for n in notes)

def test_total_budget_cap():
    sig = {"A": (1, 0, "golden"), "B": (1, 0, "golden")}
    hold = {"X": H(10, 4950)}
    orders, notes = plan_orders(sig, hold, L(pos=["X"]), 10_000, set(), TODAY, cfg=C1)
    assert [(o.symbol, o.amount_usd) for o in orders] == [("A", 50)]
    assert any("총 투자 한도" in n for n in notes)

def test_duplicate_and_open_order_guards():
    sig = {"A": (1, 0, "golden"), "B": (1, 0, "golden"), "C": (None, None, None)}
    orders, notes = plan_orders(sig, {}, L(last={"A": TODAY}), 1000, {"B"}, TODAY, cfg=C1)
    assert orders == []
    assert len(notes) == 3

def test_max_orders_per_run():
    sig = {f"S{i}": (1, 0, "golden") for i in range(15)}
    orders, _ = plan_orders(sig, {}, L(), 100_000, set(), TODAY, cfg=C1)
    assert len(orders) == C1.MAX_ORDERS_PER_RUN

def test_drop_incomplete_candle():
    c = [{"timestamp": "2026-11-23T09:30:00-05:00", "closePrice": "10"},
         {"timestamp": "2026-11-24T09:30:00-05:00", "closePrice": "11"},
         {"timestamp": "2026-11-25T09:30:00-05:00", "closePrice": "12"}]
    s = completed_closes_from_toss(c, date(2026, 11, 25))
    assert list(s.values) == [10.0, 11.0]

def test_market_window():
    cal = {"today": {"date": "2026-11-24", "regularMarket": {
        "startTime": "2026-11-24T23:30:00+09:00", "endTime": "2026-11-25T06:00:00+09:00"}}}
    ok, d, _ = market_window(cal, datetime(2026, 11, 25, 0, 30, tzinfo=KST))
    assert ok and d == date(2026, 11, 24)
    ok, _, _ = market_window(cal, datetime(2026, 11, 25, 5, 30, tzinfo=KST))   # within 75 min of close
    assert not ok
    ok, _, desc = market_window({"today": {"date": "2026-11-26", "regularMarket": None}}, datetime.now(KST))
    assert not ok and "휴장" in desc

def test_parse_holdings():
    raw = {"items": [{"symbol": "AAPL", "marketCountry": "US", "quantity": "0.25", "marketValue": {"amount": "60.5"}},
                     {"symbol": "005930", "marketCountry": "KR", "quantity": "3", "marketValue": {"amount": "200000"}}]}
    h = parse_holdings(raw)
    assert list(h) == ["AAPL"] and h["AAPL"]["value"] == 60.5

class FakeClient:
    def __init__(self, closes):
        self.closes, self.orders = closes, []
    def get_us_market_calendar(self):
        return {"today": {"date": "2026-11-24", "regularMarket": {
            "startTime": "2026-11-24T23:30:00+09:00", "endTime": "2026-11-25T06:00:00+09:00"}}}
    def get_holdings(self): return {"items": [{"symbol": "MSFT", "marketCountry": "US", "quantity": "2", "marketValue": {"amount": "800"}}]}
    def get_buying_power_usd(self): return 1000.0
    def get_open_orders(self): return []
    def get_daily_candles(self, sym, total=400):
        s = self.closes[sym]
        return [{"timestamp": f"{d}T09:30:00-05:00", "closePrice": str(v)} for d, v in s.items()]
    def buy_amount_usd(self, *a): self.orders.append(("BUY",) + a); return {"orderId": "o1"}
    def sell_quantity_market(self, *a): self.orders.append(("SELL",) + a); return {"orderId": "o2"}

def test_end_to_end_dry_and_live(monkeypatch=None):
    tmp = tempfile.mkdtemp()
    bot.LEDGER_PATH = os.path.join(tmp, "ledger.json"); bot.ORDERS_CSV = os.path.join(tmp, "orders.csv")
    bot.LOG_DIR = tmp; bot.STOP_FILE = os.path.join(tmp, "STOP")
    bot.SNAPSHOT_PATH = os.path.join(tmp, "last_run.json")
    bot.BALANCE_PATH = os.path.join(tmp, "balance.json"); bot.NAMES_PATH = os.path.join(tmp, "names.json")
    import dashboard; dashboard.OUT = os.path.join(tmp, "dashboard.html")
    config.REQUEST_INTERVAL_SEC = 0; config.ORDER_INTERVAL_SEC = 0
    config.UNIVERSE = "custom"; config.CUSTOM_SYMBOLS = ["AAPL", "MSFT"]
    config.PER_STOCK_BUDGET_USD = 100; config.TOTAL_BUDGET_USD = 5000; config.SPLIT_COUNT = 1; config.MIN_ORDER_USD = 5
    config.SIGNAL_ONLY = False; config.TAKE_PROFIT_PCT = 0
    idx = pd.bdate_range(end="2026-11-23", periods=300).date
    golden = pd.Series(np.r_[np.linspace(100, 60, 260), np.linspace(60, 140, 40)], index=idx)  # fresh golden near end?
    from strategy import last_cross
    # craft series whose golden cross is on the last day
    base = np.r_[np.linspace(100, 60, 250), np.linspace(60, 60, 0)]
    s = pd.Series(np.linspace(100, 60, 300), index=idx)
    for k in range(1, 120):
        test = s.copy(); test.iloc[-k:] = np.linspace(60, 60 + 3 * k, k)
        st = last_cross(test, 50, 200)
        if st[0] == 1 and st[1] == 0:
            s = test; break
    assert last_cross(s, 50, 200)[:2] == (1, 0)
    fc = FakeClient({"AAPL": s, "MSFT": s})
    import toss_client
    toss_client.TossClient = lambda *a, **k: fc
    bot.load_env = lambda *a, **k: None      # 실제 .env 를 읽지 않게 (테스트 격리)
    os.environ.pop("LIVE_TRADING", None)
    bot.datetime = type("D", (datetime,), {"now": staticmethod(lambda tz=None: datetime(2026, 11, 25, 0, 30, tzinfo=KST))})
    os.environ["TOSS_CLIENT_ID"] = "x"; os.environ["TOSS_CLIENT_SECRET"] = "y"
    bot.main(["--live"])           # no LIVE_TRADING -> dry run
    assert fc.orders == []
    os.environ["LIVE_TRADING"] = "true"
    bot.main(["--live"])
    assert fc.orders == [("BUY", "AAPL", 100.0, "gc-20261125-AAPL-BUY")], fc.orders   # MSFT manual -> untouched
    led = json.load(open(bot.LEDGER_PATH))
    snap = json.load(open(bot.SNAPSHOT_PATH))
    assert snap["mode"] == "LIVE" and snap["signals"][0]["sma_l"] and snap["orders"][0]["symbol"] == "AAPL"
    page = open(dashboard.OUT, encoding="utf-8").read()
    assert "AAPL" in page and "골든크로스" in page
    assert "AAPL" in led["positions"] and led["last_order"]["AAPL"] == "2026-11-25"
    bot.main(["--live"])           # same day rerun -> no dup (AAPL not in holdings → ledger cleanup? it's pending)
    open(bot.STOP_FILE, "w").close()
    n = len(fc.orders); bot.main(["--live"]); assert len(fc.orders) == n
    os.remove(bot.STOP_FILE)
    # 추천 모드: LIVE_TRADING=true + --live + --data toss 여도 주문 절대 없음
    config.SIGNAL_ONLY = True
    json.dump({"positions": {}, "last_order": {}}, open(bot.LEDGER_PATH, "w"))
    n = len(fc.orders); bot.main(["--live", "--data", "toss"]); assert len(fc.orders) == n
    snap = json.load(open(bot.SNAPSHOT_PATH)); assert snap["signal_only"] and snap["mode"] == "DRY"
    config.SIGNAL_ONLY = False
    print("orders:", fc.orders)

BARS = ["2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23"]

def test_split_buy_progression():
    cfg = CFG(SPLIT_COUNT=3, SPLIT_INTERVAL_DAYS=2, PER_STOCK_BUDGET_USD=30, MIN_ORDER_USD=1)
    sig = {"A": (1, 0, "golden", BARS)}
    o, _ = plan_orders(sig, {}, L(), 1000, set(), TODAY, cfg)
    assert [(x.side, x.amount_usd) for x in o] == [("BUY", 10.0)] and "1/3" in o[0].reason
    # after 1st tranche recorded on bar 11-20: only 1 bar since -> wait
    led = {"positions": {"A": {"level": 1, "dir": 1, "step_bar": "2026-11-20"}}, "last_order": {}}
    o, notes = plan_orders(sig, {"A": H(1, 10)}, led, 1000, set(), TODAY, cfg)
    assert o == [] and "1거래일" in notes[0]
    led["positions"]["A"]["step_bar"] = "2026-11-19"   # 2 bars since -> 2nd tranche
    o, _ = plan_orders(sig, {"A": H(1, 10)}, led, 1000, set(), TODAY, cfg)
    assert [(x.side, x.amount_usd) for x in o] == [("BUY", 10.0)] and "2/3" in o[0].reason
    led["positions"]["A"]["level"] = 3
    o, _ = plan_orders(sig, {"A": H(3, 30)}, led, 1000, set(), TODAY, cfg)
    assert o == []

def test_split_sell_progression_and_reversal():
    cfg = CFG(SPLIT_COUNT=3, SPLIT_INTERVAL_DAYS=2, PER_STOCK_BUDGET_USD=30, MIN_ORDER_USD=1)
    dead = {"A": (0, 0, "dead", BARS)}
    led = {"positions": {"A": {"level": 3, "dir": 1, "step_bar": "2026-11-23"}}, "last_order": {}}
    o, _ = plan_orders(dead, {"A": H(0.9, 27)}, led, 0, set(), TODAY, cfg)   # direction change -> immediate
    assert o[0].side == "SELL" and o[0].quantity == "0.3"
    led["positions"]["A"].update(level=1, dir=-1, step_bar="2026-11-19")
    o, _ = plan_orders(dead, {"A": H(0.3, 9)}, led, 0, set(), TODAY, cfg)
    assert o[0].quantity == "0.3" and "전량" in o[0].reason
    # golden again while partially sold -> buy immediately
    led["positions"]["A"].update(level=2, dir=-1, step_bar="2026-11-23")
    o, _ = plan_orders({"A": (1, 0, "golden", BARS)}, {"A": H(0.6, 18)}, led, 100, set(), TODAY, cfg)
    assert o[0].side == "BUY" and "3/3" in o[0].reason

def test_record_step_ledger():
    config.SPLIT_COUNT = 3
    led = {"positions": {}, "last_order": {}}
    bot._record_step(led, bot.Order("A", "BUY", 3.33, step_bar="2026-11-23"), TODAY, +1, "x")
    bot._record_step(led, bot.Order("A", "BUY", 3.33, step_bar="2026-11-24"), TODAY, +1, "y")
    assert led["positions"]["A"]["level"] == 2 and led["positions"]["A"]["invested_usd"] == 6.66
    bot._record_step(led, bot.Order("A", "SELL", quantity="1", step_bar="2026-11-25"), TODAY, -1, "z")
    assert led["positions"]["A"]["level"] == 1 and led["positions"]["A"]["dir"] == -1
    bot._record_step(led, bot.Order("A", "SELL", quantity="1", step_bar="2026-11-26"), TODAY, -1, "w")
    assert "A" not in led["positions"]

def test_removed_symbol_still_sold():
    # 목록(UNIVERSE)에서 빠진 종목도 장부에 있으면 시세를 받아 데드크로스 때 팔아야 함
    import tempfile
    tmp = tempfile.mkdtemp()
    bot.LEDGER_PATH = os.path.join(tmp, "ledger.json"); bot.ORDERS_CSV = os.path.join(tmp, "orders.csv")
    bot.LOG_DIR = tmp; bot.STOP_FILE = os.path.join(tmp, "STOP"); bot.SNAPSHOT_PATH = os.path.join(tmp, "s.json")
    bot.BALANCE_PATH = os.path.join(tmp, "b.json"); bot.NAMES_PATH = os.path.join(tmp, "n.json")
    import dashboard; dashboard.OUT = os.path.join(tmp, "d.html")
    config.UNIVERSE = "custom"; config.CUSTOM_SYMBOLS = ["AAPL"]; config.SPLIT_COUNT = 1
    json.dump({"positions": {"OLD": {"level": 1}}, "last_order": {}}, open(bot.LEDGER_PATH, "w"))
    seen = {}
    def fake(symbols, us_today):
        seen["s"] = list(symbols)
        return {s: (0, 2, "dead", ["2026-11-20"]) for s in symbols}
    orig = bot.fetch_signals_yfinance
    bot.load_env = lambda *a, **k: None
    bot.fetch_signals_yfinance = fake
    try:
        bot.main(["--data", "yfinance"])
    finally:
        bot.fetch_signals_yfinance = orig
    assert "OLD" in seen["s"]

def test_take_profit_half_with_rsi():
    cfg = CFG(TAKE_PROFIT_PCT=30, TAKE_PROFIT_SELL_FRACTION=0.5, RSI_OVERBOUGHT=70, PER_STOCK_BUDGET_USD=1, MIN_ORDER_USD=0.5)
    led = {"positions": {"A": {"level": 1, "dir": 1, "invested_usd": 1.0}}, "last_order": {}}
    hold = {"A": H(0.02, 1.4)}
    o, _ = plan_orders({"A": (1, 50, "golden", BARS, 75.0)}, hold, led, 10, set(), TODAY, cfg)
    assert len(o) == 1 and o[0].kind == "TP" and o[0].quantity == "0.01"
    o, _ = plan_orders({"A": (1, 50, "golden", BARS, 65.0)}, hold, led, 10, set(), TODAY, cfg)   # not overbought
    assert o == []
    o, _ = plan_orders({"A": (1, 50, "golden", BARS, 75.0)}, {"A": H(0.02, 1.2)}, led, 10, set(), TODAY, cfg)  # +20% only
    assert o == []
    led["positions"]["A"]["tp_done"] = True
    o, _ = plan_orders({"A": (1, 50, "golden", BARS, 80.0)}, hold, led, 10, set(), TODAY, cfg)  # only once
    assert o == []
    # record: TP keeps position, marks done
    led2 = {"positions": {"A": {"level": 1, "dir": 1}}, "last_order": {}}
    bot._record_step(led2, bot.Order("A", "SELL", quantity="0.01", kind="TP"), TODAY, -1, "x")
    assert led2["positions"]["A"]["tp_done"] and led2["positions"]["A"]["level"] == 1

if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)

def test_network_error_marks_ledger():
    import tempfile, requests
    tmp = tempfile.mkdtemp()
    bot.LEDGER_PATH = os.path.join(tmp, "l.json"); bot.ORDERS_CSV = os.path.join(tmp, "o.csv")
    class C:
        def buy_amount_usd(self, *a): raise requests.ConnectionError("timeout")
    from toss_client import TossAPIError
    class R:
        def buy_amount_usd(self, *a): raise TossAPIError(422, "insufficient-buying-power", "x")
    led = {"positions": {}, "last_order": {}}
    bot.execute(C(), [bot.Order("A", "BUY", 50, "", "t")], led, True, TODAY, datetime.now(KST))
    assert led["positions"]["A"]["uncertain"] and led["last_order"]["A"] == TODAY
    led2 = {"positions": {}, "last_order": {}}
    bot.execute(R(), [bot.Order("B", "BUY", 50, "", "t")], led2, True, TODAY, datetime.now(KST))
    assert "B" not in led2["positions"] and led2["last_order"]["B"] == TODAY



if __name__ == "__main__":
    test_network_error_marks_ledger(); print("ok test_network_error_marks_ledger")
