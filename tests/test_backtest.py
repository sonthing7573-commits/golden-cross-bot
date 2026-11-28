import numpy as np, pandas as pd, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backtest import simulate, strategy_positions, run, metrics
from strategy import trend_state, last_cross
import config

def test_hand_case():
    # 2 days hold then exit. no tax, cost 1%
    d = pd.bdate_range("2020-01-01", periods=5)
    O = pd.DataFrame({"A":[10,10,11,12,13]}, index=d, dtype=float)
    C = pd.DataFrame({"A":[10,11,12,13,14]}, index=d, dtype=float)
    P = pd.DataFrame({"A":[0,1,1,0,0]}, index=d, dtype=float)
    r = simulate(O, C, P, initial=100, cost_rate=0.01, apply_tax=False, tax_rate=0.22, deduction_krw=0, usdkrw=1)
    # day1 enter at open 10 -> close 11: 100*.99*1.1 = 108.9 ; day2 hold 12/11 -> 118.8 ; day3 exit at open 12 *0.99 -> 117.612
    assert abs(r.equity.iloc[1]-108.9)<1e-9
    assert abs(r.equity.iloc[2]-118.8)<1e-9
    assert abs(r.equity.iloc[3]-117.612)<1e-9
    assert abs(r.final_after_tax-117.612)<1e-9
    assert len(r.trades)==1 and abs(r.trades["return"][0]-0.17612)<1e-9

def test_tax_year_end():
    d = pd.to_datetime(["2020-12-30","2020-12-31","2021-01-04","2021-01-05"])
    O = pd.DataFrame({"A":[10,10,20,20]}, index=d, dtype=float)
    C = pd.DataFrame({"A":[10,10,20,20]}, index=d, dtype=float)
    P = pd.DataFrame({"A":[1,0,0,0]}, index=d, dtype=float)   # buy 12/30, sell 12/31 at 10 (no gain)
    r = simulate(O, C, P, 1000, 0.0, True, 0.22, 0, 1)
    assert r.taxes_paid == 0
    P2 = pd.DataFrame({"A":[1,1,0,0]}, index=d, dtype=float)  # sell 2021-01-04 open 20 -> gain 1000 in 2021, tax at final
    r2 = simulate(O, C, P2, 1000, 0.0, True, 0.22, 0, 1)
    assert abs(r2.taxes_paid-220)<1e-9 and abs(r2.final_after_tax-1780)<1e-9
    # deduction: 2.5M KRW at fx 1400 = 1785.7 USD > 1000 gain -> no tax
    r3 = simulate(O, C, P2, 1000, 0.0, True, 0.22, 2_500_000, 1400)
    assert r3.taxes_paid == 0

def test_buyhold_liquidation_tax():
    d = pd.bdate_range("2020-01-01", periods=3)
    O = pd.DataFrame({"A":[10,10,10]}, index=d, dtype=float)
    C = pd.DataFrame({"A":[10,15,20]}, index=d, dtype=float)
    P = pd.DataFrame({"A":[1,1,1]}, index=d, dtype=float)
    r = simulate(O, C, P, 100, 0.0, True, 0.22, 0, 1)
    assert abs(r.final_after_tax-(200-0.22*100))<1e-9

def test_signal_and_no_lookahead():
    idx = pd.bdate_range("2015-01-01", periods=600)
    up = np.r_[np.linspace(100,50,300), np.linspace(50,150,300)]
    c = pd.Series(up, index=idx)
    st = trend_state(c, 50, 200)
    assert st.iloc[:199].isna().all()
    cur, days, typ = last_cross(c, 50, 200)
    assert cur == 1 and typ == "golden"
    C = c.to_frame("A")
    pos = strategy_positions(C, 50, 200)
    first_state = st.dropna()
    flip = first_state[first_state.diff()==1].index[0]
    assert pos.loc[flip,"A"] == 0       # signal day: not yet held
    assert pos.shift(-1).loc[flip,"A"] == 1  # held from next day

def test_full_run_random():
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2010-01-01", periods=2000)
    cols = list("ABCDE")
    rets = rng.normal(0.0004, 0.015, (2000,5))
    C = pd.DataFrame(100*np.exp(np.cumsum(rets,0)), index=idx, columns=cols)
    C.iloc[:500, 4] = np.nan   # late IPO
    O = C.shift(1) * (1 + rng.normal(0, 0.003, C.shape))
    O.iloc[0] = C.iloc[0]
    b = C.mean(axis=1)
    res = run(O, C, b, b)
    for k,v in res.items():
        assert np.isfinite(v.final_after_tax) and v.final_after_tax > 0, k
        m = metrics(v.equity, v.final_after_tax, config.INITIAL_CAPITAL_USD)
        assert -1 <= m["최대낙폭(MDD)"] <= 0
    print({k: round(v.final_after_tax) for k,v in res.items()})

def test_split_steps_and_tax():
    d = pd.bdate_range("2020-01-01", periods=8)
    px = [10, 10, 20, 20, 20, 20, 40, 40]
    O = pd.DataFrame({"A": px}, index=d, dtype=float)
    C = O.copy()
    P = pd.DataFrame({"A": [1, 1, 1, 1, 0, 0, 0, 0]}, index=d, dtype=float)
    r = simulate(O, C, P, 100, 0.0, True, 0.5, 0, 1, n_split=2, interval=2)
    eq = r.equity.round(6).tolist()
    # day0 buy $50 @10 (5sh) ; day2 buy $50 @20 (2.5sh) -> 7.5sh ; value @20 = 150
    assert eq[0] == 100 and eq[2] == 150 and eq[3] == 150
    # day4 sell half (3.75sh @20 = 75), basis 50 -> gain 25 ; day6 sell rest @40 = 150, basis 50 -> gain 100
    assert eq[4] == 150 and eq[6] == 225
    assert len(r.trades) == 1 and abs(r.trades["return"][0] - 1.25) < 1e-9   # in 100, out 225
    assert abs(r.taxes_paid - 0.5 * 125) < 1e-9 and abs(r.final_after_tax - (225 - 62.5)) < 1e-9

def test_split_reverses_immediately():
    d = pd.bdate_range("2020-01-01", periods=4)
    O = pd.DataFrame({"A": [10, 10, 10, 10]}, index=d, dtype=float); C = O.copy()
    P = pd.DataFrame({"A": [1, 0, 1, 1]}, index=d, dtype=float)
    r = simulate(O, C, P, 90, 0.0, False, 0, 0, 1, n_split=3, interval=10)
    # day0 buy 1/3, day1 sell it all (dir change), day2 buy 1/3 again (dir change), day3 wait (interval)
    assert len(r.trades) == 2  # one closed + one open

def test_take_profit_half():
    d = pd.bdate_range("2020-01-01", periods=5)
    O = pd.DataFrame({"A": [10, 10, 13, 13, 13]}, index=d, dtype=float)
    C = pd.DataFrame({"A": [10, 13, 13, 13, 13]}, index=d, dtype=float)
    P = pd.DataFrame({"A": [1, 1, 1, 1, 0]}, index=d, dtype=float)
    r = simulate(O, C, P, 100, 0.0, False, 0, 0, 1, take_profit=0.2, tp_fraction=0.5)
    # day1 close 130 >= 120 -> day2 open sell half (65 cash, 65 stock) ; day4 exit at 13 -> 65 ; total 130
    eq = r.equity.round(6).tolist()
    assert eq[2] == 130 and eq[4] == 130
    assert len(r.trades) == 1 and abs(r.trades["return"][0] - 0.3) < 1e-9
    r0 = simulate(O, C, P, 100, 0.0, False, 0, 0, 1)
    assert r0.equity.round(6).tolist()[4] == 130   # same here since price flat after

if __name__ == "__main__":
    for n,f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)
