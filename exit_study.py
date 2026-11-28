"""
매도 방식 비교 연구 (골든크로스로 사는 건 같고, 파는 방식만 바꿔서 비교).

- 매수: 전날 종가 기준 골든크로스가 "새로" 난 종목을 다음 날 시가에 (봇과 같은 방식)
- 매도 방식 (모두 전날 종가로 판단 → 다음 날 시가에 매도, 데드크로스가 나면 무조건 매도):
    dead    : 데드크로스 때만
    trail   : 보유 중 최고 종가 대비 X% 하락
    sma50   : 종가가 50일선 아래로
    tp_full : 투자금 대비 +X% 도달 시 전량
    tp_half : +X% 이고 RSI>=70 이면 절반 (지금 봇 설정)
- 팔고 난 뒤에는 다음 골든크로스가 새로 나야 다시 삼.

실행: python exit_study.py
"""
import glob
import os
import sys

import numpy as np
import pandas as pd

import config
import universe
from backtest import metrics
from strategy import trend_state, rsi


def simulate_exit(O, C, state, sma_s, rsi_v, initial, cost, mode, x=0.0,
                  tax=True, tax_rate=0.22, deduction_krw=2_500_000, usdkrw=1400, exit_state=None):
    """state: 매수 신호 상태(0→1로 바뀌는 날 다음 시가에 매수). exit_state: 0이 되면 매도 (없으면 state)."""
    dates = C.index
    Ov, Cv = O.to_numpy(float), C.to_numpy(float)
    St = np.nan_to_num(state.to_numpy(float), nan=-1)
    Ex = np.nan_to_num(exit_state.to_numpy(float), nan=-1) if exit_state is not None else St
    SM = sma_s.to_numpy(float)
    RS = rsi_v.to_numpy(float) if rsi_v is not None else None
    T, N = Cv.shape
    S = np.zeros(N); K = np.full(N, initial / N); B = np.zeros(N)
    held = np.zeros(N, bool); peak = np.zeros(N); inv = np.zeros(N); half_done = np.zeros(N, bool)
    last_c = np.full(N, np.nan)
    eq = np.zeros(T); realized = 0.0; year = dates[0].year; trades = 0; wins = 0; ep_in = np.zeros(N); ep_out = np.zeros(N)
    for t in range(1, T):
        if dates[t].year != year:
            if tax:
                tx = max(0.0, realized * usdkrw - deduction_krw) * tax_rate / usdkrw
                if tx > 0:
                    tot = (S + K).sum(); sc = (tot - tx) / tot
                    S *= sc; K *= sc; B *= sc; ep_in *= sc; ep_out *= sc
            realized = 0.0; year = dates[t].year
        for j in range(N):
            o, c = Ov[t, j], Cv[t, j]
            if np.isnan(o) or np.isnan(c):
                continue
            if held[j] and not np.isnan(last_c[j]):
                S[j] *= o / last_c[j]
            s_prev, s_prev2 = St[t - 1, j], St[t - 2, j] if t >= 2 else -1
            pc = Cv[t - 1, j]
            if held[j]:
                frac = 0.0
                if Ex[t - 1, j] == 0:
                    frac = 1.0
                elif mode == "trail" and pc <= peak[j] * (1 - x):
                    frac = 1.0
                elif mode == "sma50" and not np.isnan(SM[t - 1, j]) and pc < SM[t - 1, j]:
                    frac = 1.0
                elif mode == "tp_full" and S[j] >= inv[j] * (1 + x):
                    frac = 1.0
                elif mode == "tp_half" and not half_done[j] and S[j] >= inv[j] * (1 + x) \
                        and RS is not None and RS[t - 1, j] >= 70:
                    frac = 0.5; half_done[j] = True
                if frac > 0:
                    sell = S[j] * frac; pro = sell * (1 - cost)
                    realized += pro - B[j] * frac; B[j] *= (1 - frac); S[j] -= sell; K[j] += pro; ep_out[j] += pro
                    if frac == 1.0:
                        held[j] = False; S[j] = 0.0; B[j] = 0.0
                        trades += 1; wins += ep_out[j] > ep_in[j]
            elif s_prev == 1 and s_prev2 == 0 and K[j] > 0:      # 새 골든크로스
                spend = K[j]; K[j] = 0.0; S[j] = spend * (1 - cost); B[j] = spend
                held[j] = True; inv[j] = spend; ep_in[j] = spend; ep_out[j] = 0.0
                peak[j] = o; half_done[j] = False
            if held[j]:
                S[j] *= c / o
                peak[j] = max(peak[j], c)
            last_c[j] = c
        eq[t] = (S + K).sum()
    eq[0] = initial
    final = (S + K).sum() - S.sum() * cost
    if tax:
        gains = realized + float((S - B)[held].sum())
        final -= max(0.0, gains * usdkrw - deduction_krw) * tax_rate / usdkrw
    e = pd.Series(eq, index=dates)
    m = metrics(e, final, initial)
    return m, trades, (wins / trades if trades else np.nan)


def main():
    syms = universe.get_symbols()
    best = None
    for f in glob.glob(os.path.join("data", "*.pkl")):
        o, c = pd.read_pickle(f)
        n = len(set(syms) & set(c.columns))
        if best is None or n > best[0]:
            best = (n, o, c)
    if best is None:
        sys.exit("data/ 에 주가 데이터가 없어요. 먼저 python backtest.py 를 실행하세요.")
    _, o, c = best
    cols = [s for s in syms if s in c.columns]
    O, C = o[cols], c[cols]
    print(f"{config.UNIVERSE} 중 데이터 있는 {len(cols)}종목, {C.index[0]:%Y-%m-%d} ~ {C.index[-1]:%Y-%m-%d}")
    state = C.apply(lambda s: trend_state(s.dropna(), config.SHORT_WINDOW, config.LONG_WINDOW).reindex(s.index))
    sma_s = C.rolling(config.SHORT_WINDOW, min_periods=config.SHORT_WINDOW).mean()
    rs = C.apply(lambda s: rsi(s.dropna(), 14).reindex(s.index))
    start = config.LONG_WINDOW + 1
    O, C, state, sma_s, rs = (d.iloc[start:] for d in (O, C, state, sma_s, rs))
    cost = config.COMMISSION_RATE + config.SLIPPAGE_RATE
    cases = [("데드크로스만 (기존)", "dead", 0), ("+30% & RSI70 절반 → 데드크로스 (지금 설정)", "tp_half", 0.30),
             ("트레일링 스탑 10%", "trail", 0.10), ("트레일링 스탑 15%", "trail", 0.15),
             ("트레일링 스탑 20%", "trail", 0.20), ("트레일링 스탑 25%", "trail", 0.25),
             ("50일선 이탈", "sma50", 0), ("+30% 전량 매도", "tp_full", 0.30), ("+50% 전량 매도", "tp_full", 0.50)]
    rows = []
    for label, mode, x in cases:
        m, n, w = simulate_exit(O, C, state, sma_s, rs, config.INITIAL_CAPITAL_USD, cost, mode, x)
        rows.append([label, m["최종금액(세후,전량매도가정)"], m["연평균수익률(세후)"], m["최대낙폭(MDD)"],
                     m["샤프지수(무위험0%)"], n, w])
        print(f"{label:<28} ${rows[-1][1]:>9,.0f}  연 {rows[-1][2]:6.1%}  MDD {rows[-1][3]:6.1%}  "
              f"샤프 {rows[-1][4]:.2f}  매매 {n:>5}회  승률 {w:.0%}", flush=True)
    os.makedirs("results", exist_ok=True)
    pd.DataFrame(rows, columns=["방식", "최종금액", "연수익률", "최대낙폭", "샤프", "매매횟수", "승률"]).to_csv(
        os.path.join("results", "exit_study.csv"), index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
