"""
매수 조건 비교: 골든크로스 vs 이동평균 정배열 vs 세 이동평균 동시 상승.
실행: python entry_study.py
"""
import glob, os, sys
import numpy as np, pandas as pd
import config, universe
from exit_study import simulate_exit
from strategy import trend_state


def flag(cond, valid):
    out = cond.astype(float)
    out[~valid] = np.nan
    return out


def main():
    syms = universe.get_symbols()
    best = None
    for f in glob.glob(os.path.join("data", "*.pkl")):
        o, c = pd.read_pickle(f)
        n = len(set(syms) & set(c.columns))
        if best is None or n > best[0]:
            best = (n, o, c)
    _, o, c = best
    cols = [s for s in syms if s in c.columns]
    O, C = o[cols], c[cols]
    m20 = C.rolling(20, min_periods=20).mean()
    m50 = C.rolling(50, min_periods=50).mean()
    m200 = C.rolling(200, min_periods=200).mean()
    valid = m200.notna() & m200.shift(5).notna()
    gc = flag(m50 > m200, m200.notna())
    align = flag((m20 > m50) & (m50 > m200), m200.notna())
    rise3 = flag((m20 > m20.shift(5)) & (m50 > m50.shift(5)) & (m200 > m200.shift(5)), valid)
    both = flag(((m20 > m50) & (m50 > m200)) & (m20 > m20.shift(5)) & (m50 > m50.shift(5)) & (m200 > m200.shift(5)), valid)
    start = 206
    O, C, gc, align, rise3, both, m50 = (d.iloc[start:] for d in (O, C, gc, align, rise3, both, m50))
    cost = config.COMMISSION_RATE + config.SLIPPAGE_RATE
    print(f"{config.UNIVERSE} {len(cols)}종목, {C.index[0]:%Y-%m-%d} ~ {C.index[-1]:%Y-%m-%d}")
    cases = [("골든크로스 → 데드크로스 (지금)", gc, gc),
             ("정배열 시작 → 정배열 깨지면 매도", align, align),
             ("정배열 시작 → 데드크로스 때 매도", align, gc),
             ("세 선 동시 상승 → 하나라도 꺾이면 매도", rise3, rise3),
             ("세 선 동시 상승 → 데드크로스 때 매도", rise3, gc),
             ("정배열+세 선 상승 → 데드크로스 때 매도", both, gc)]
    rows = []
    for label, entry, ex in cases:
        m, n, w = simulate_exit(O, C, entry, m50, None, config.INITIAL_CAPITAL_USD, cost, "dead", 0, exit_state=ex)
        rows.append([label, m["최종금액(세후,전량매도가정)"], m["연평균수익률(세후)"], m["최대낙폭(MDD)"], m["샤프지수(무위험0%)"], n, w])
        print(f"{label:<30} ${rows[-1][1]:>9,.0f}  연 {rows[-1][2]:6.1%}  MDD {rows[-1][3]:6.1%}  샤프 {rows[-1][4]:.2f}  매매 {n:>5}회  승률 {w:.0%}", flush=True)
    pd.DataFrame(rows, columns=["방식", "최종금액", "연수익률", "최대낙폭", "샤프", "매매횟수", "승률"]).to_csv(
        os.path.join("results", "entry_study.csv"), index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
