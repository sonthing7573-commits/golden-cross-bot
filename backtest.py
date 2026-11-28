"""
골든크로스 전략 백테스트.

규칙
- 매일 종가로 50일선/200일선 비교 → 신호 발생
- 다음 거래일 "시가"에 매수/매도 (실제 봇도 다음 장 정규장에서 주문)
- 분할 매매: config.SPLIT_COUNT 번에 나눠서, SPLIT_INTERVAL_DAYS 거래일 간격으로 사고팖
- 자금을 종목 수만큼 똑같이 나눠 종목별 칸(sleeve)에 배정. 칸마다 주식 또는 현금
- 수수료 + 슬리피지, 해외주식 양도세(22%, 연 250만원 공제, 매년 말 납부) 반영
- 비교 대상: 같은 종목 동일비중으로 그냥 보유 / SPY 보유
  (보유 전략은 마지막에 전부 판다고 가정하고 그때 세금을 냄)

실행:  python backtest.py
"""
import hashlib
import os
import sys
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import config
import universe
from strategy import trend_state, rsi

RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


# ─────────────────────────── 엔진 ───────────────────────────
@dataclass
class SimResult:
    equity: pd.Series                 # 매일 총 평가금액 (세금 납부 반영, 미실현 이익 세금 제외)
    final_after_tax: float            # 마지막 날 전부 팔고 세금 낸 뒤 금액
    sleeve_final: pd.Series           # 종목별 칸 최종 금액
    trades: pd.DataFrame              # 왕복 거래 목록
    taxes_paid: float = 0.0
    tax_by_year: dict = field(default_factory=dict)


def simulate(open_px: pd.DataFrame, close_px: pd.DataFrame, target_pos: pd.DataFrame,
             initial: float, cost_rate: float, apply_tax: bool,
             tax_rate: float, deduction_krw: float, usdkrw: float,
             n_split: int = 1, interval: int = 1,
             take_profit: float = 0.0, tp_fraction: float = 0.5,
             overbought: pd.DataFrame = None) -> SimResult:
    """
    target_pos[t, j] = 1 이면 t일 시가 기준으로 j 종목을 "보유하고 싶음" (t-1일 종가 신호).

    분할 매매: 보유 단계 L (0 ~ n_split). 목표가 1이면 L을 하나씩 올리고(매수), 0이면 내림(매도).
    한 단계 이동 후 다음 단계까지 interval 거래일 이상 띄움. 방향이 바뀌면 즉시 첫 단계 실행.
      - 매수 1회 = 칸의 남은 현금 / (n_split - L)
      - 매도 1회 = 칸의 보유 주식 / L   (마지막 회차는 전량)
    n_split=1 이면 예전처럼 한 번에 전부 사고팔아요.
    세금은 평균단가 기준으로 실현손익을 계산해요.

    익절: take_profit > 0 이면, 보유 평가금액이 이번 구간 투입금의 (1 + take_profit)배 이상인 날
    종가를 보고, 다음 날 시가에 보유분의 tp_fraction 만큼 한 번 팔아요. 나머지는 데드크로스 때 팔아요.
    overbought 를 주면 그날 종가 기준 과매수(True)일 때만 익절해요.
    """
    dates = close_px.index
    syms = list(close_px.columns)
    O = open_px.to_numpy(dtype=float)
    C = close_px.to_numpy(dtype=float)
    P = np.nan_to_num(target_pos.to_numpy(dtype=float), nan=0.0)
    OB = (overbought.reindex(index=close_px.index, columns=close_px.columns).fillna(False).to_numpy(dtype=bool)
          if overbought is not None else None)
    T, N = C.shape
    n = max(1, int(n_split))

    S = np.zeros(N)                    # 칸별 주식 평가금액
    K = np.full(N, initial / N)        # 칸별 현금
    B = np.zeros(N)                    # 칸별 보유 주식의 취득원가 (세금용)
    L = np.zeros(N, dtype=int)         # 보유 단계
    last_step = np.full(N, -10**9)     # 마지막 단계 이동한 날 (인덱스)
    last_dir = np.zeros(N, dtype=int)  # +1 매수, -1 매도
    ep_start = [None] * N              # 이번 보유 구간 시작일
    ep_in = np.zeros(N)                # 이번 구간에 넣은 현금
    ep_out = np.zeros(N)               # 이번 구간에 회수한 현금
    tp_done = np.zeros(N, dtype=bool)  # 이번 구간에 익절했는지
    tp_pending = np.zeros(N, dtype=bool)
    last_close = np.full(N, np.nan)
    realized_year = 0.0
    cur_year = dates[0].year
    taxes_paid = 0.0
    tax_by_year = {}
    equity = np.zeros(T)
    trades = []

    def pay_tax(year, gains_usd):
        nonlocal taxes_paid
        tax = max(0.0, gains_usd * usdkrw - deduction_krw) * tax_rate / usdkrw
        tax_by_year[year] = tax
        if tax > 0:
            total = (S + K).sum()
            scale = max(0.0, (total - tax) / total)
            S[:] *= scale; K[:] *= scale; B[:] *= scale
            ep_in[:] *= scale; ep_out[:] *= scale
            taxes_paid += tax

    for t in range(T):
        if dates[t].year != cur_year:
            if apply_tax:
                pay_tax(cur_year, realized_year)
            realized_year = 0.0
            cur_year = dates[t].year

        for j in range(N):
            o, c = O[t, j], C[t, j]
            if np.isnan(o) or np.isnan(c):
                continue
            # 밤사이 갭: 전일 종가 → 오늘 시가
            if S[j] > 0 and not np.isnan(last_close[j]):
                S[j] *= o / last_close[j]
            want = 1 if P[t, j] > 0 else -1
            # 익절 (전날 종가 기준으로 정해둔 것을 오늘 시가에 실행). 데드크로스로 전량 매도되는 날은 생략
            if tp_pending[j] and want == 1 and S[j] > 0:
                sell = S[j] * tp_fraction
                proceeds = sell * (1 - cost_rate)
                realized_year += proceeds - B[j] * tp_fraction
                B[j] *= (1 - tp_fraction)
                S[j] -= sell
                K[j] += proceeds
                ep_out[j] += proceeds
                tp_done[j] = True
            tp_pending[j] = False
            can_step = (last_dir[j] != want) or (t - last_step[j] >= interval)
            if want == 1 and L[j] < n and can_step:
                spend = K[j] / (n - L[j])
                if spend > 0:
                    if L[j] == 0:
                        ep_start[j] = dates[t]; ep_in[j] = 0.0; ep_out[j] = 0.0
                        tp_done[j] = False
                    K[j] -= spend
                    S[j] += spend * (1 - cost_rate)
                    B[j] += spend
                    ep_in[j] += spend
                L[j] += 1; last_step[j] = t; last_dir[j] = 1
            elif want == -1 and L[j] > 0 and can_step:
                frac = 1.0 / L[j]
                sell = S[j] * frac
                proceeds = sell * (1 - cost_rate)
                realized_year += proceeds - B[j] * frac
                B[j] *= (1 - frac)
                S[j] -= sell
                K[j] += proceeds
                ep_out[j] += proceeds
                L[j] -= 1; last_step[j] = t; last_dir[j] = -1
                if L[j] == 0:
                    S[j] = 0.0; B[j] = 0.0
                    trades.append({"symbol": syms[j], "entry": ep_start[j], "exit": dates[t],
                                   "return": ep_out[j] / ep_in[j] - 1 if ep_in[j] else np.nan,
                                   "days": (dates[t] - ep_start[j]).days})
            # 장중: 시가 → 종가
            if S[j] > 0:
                S[j] *= c / o
                if take_profit > 0 and not tp_done[j] and ep_in[j] > 0 \
                        and S[j] >= ep_in[j] * (1 - cost_rate) * (1 + take_profit) \
                        and (OB is None or OB[t, j]):
                    tp_pending[j] = True
            last_close[j] = c
        equity[t] = (S + K).sum()

    # 마지막 날 전부 판다고 가정하고 세금 계산
    held = S > 0
    liquidation_cost = float(S[held].sum()) * cost_rate
    open_gain = float((S - B)[held].sum())
    final = (S + K).sum() - liquidation_cost
    if apply_tax:
        gains = realized_year + open_gain - liquidation_cost
        tax = max(0.0, gains * usdkrw - deduction_krw) * tax_rate / usdkrw
        tax_by_year[cur_year] = tax
        taxes_paid += tax
        final -= tax
    for j in np.nonzero(held)[0]:
        value_now = S[j] * (1 - cost_rate) + ep_out[j]
        trades.append({"symbol": syms[j], "entry": ep_start[j], "exit": None,
                       "return": value_now / ep_in[j] - 1 if ep_in[j] else np.nan,
                       "days": (dates[-1] - ep_start[j]).days})

    return SimResult(
        equity=pd.Series(equity, index=dates),
        final_after_tax=float(final),
        sleeve_final=pd.Series(S + K, index=syms),
        trades=pd.DataFrame(trades),
        taxes_paid=taxes_paid,
        tax_by_year=tax_by_year,
    )


def strategy_positions(close_px: pd.DataFrame, short: int, long: int) -> pd.DataFrame:
    """t-1일 종가 신호 → t일 보유 여부."""
    states = close_px.apply(lambda s: trend_state(s.dropna(), short, long).reindex(s.index))
    return states.shift(1)


def buyhold_positions(close_px: pd.DataFrame) -> pd.DataFrame:
    return close_px.notna().astype(float)


def metrics(equity: pd.Series, final_after_tax: float, initial: float) -> dict:
    eq = equity[equity > 0]
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    daily = eq.pct_change().dropna()
    dd = eq / eq.cummax() - 1
    return {
        "최종금액(세후,전량매도가정)": final_after_tax,
        "연평균수익률(세후)": (final_after_tax / initial) ** (1 / years) - 1 if years > 0 else np.nan,
        "연평균수익률(세전)": (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 else np.nan,
        "최대낙폭(MDD)": dd.min(),
        "연변동성": daily.std() * np.sqrt(252),
        "샤프지수(무위험0%)": daily.mean() / daily.std() * np.sqrt(252) if daily.std() > 0 else np.nan,
    }


# ─────────────────────────── 데이터 ───────────────────────────
def load_prices(symbols, start, end):
    """야후 파이낸스에서 수정주가(분할·배당 반영) 시가/종가를 받음. data/ 폴더에 캐시."""
    os.makedirs(DATA_DIR, exist_ok=True)
    digest = hashlib.md5(",".join(sorted(symbols)).encode()).hexdigest()[:8]
    key = f"prices_{start}_{end or 'today'}_{digest}.pkl"
    path = os.path.join(DATA_DIR, key)
    if os.path.exists(path) and end is not None:
        return pd.read_pickle(path)
    try:
        import yfinance as yf
    except ImportError:
        sys.exit("yfinance가 필요해요:  pip install yfinance")
    ymap = {universe.to_yahoo(s): s for s in symbols}
    raw = yf.download(list(ymap), start=start, end=end, auto_adjust=True,
                      progress=False, group_by="column", threads=True)
    if raw.empty:
        sys.exit("주가 데이터를 받지 못했어요. 인터넷 연결을 확인하세요.")
    o = raw["Open"].rename(columns=ymap)
    c = raw["Close"].rename(columns=ymap)
    missing = [s for s in symbols if s not in c.columns or c[s].dropna().empty]
    if missing:
        print(f"[경고] 데이터 없음, 제외: {missing}")
    keep = [s for s in symbols if s not in missing]
    o, c = o[keep], c[keep]
    c = c.dropna(how="all")
    o = o.reindex(c.index)
    pd.to_pickle((o, c), path)
    return o, c


# ─────────────────────────── 실행 ───────────────────────────
def run(open_px, close_px, bench_open, bench_close, cfg=config):
    cost = cfg.COMMISSION_RATE + cfg.SLIPPAGE_RATE
    common = dict(initial=cfg.INITIAL_CAPITAL_USD, cost_rate=cost, apply_tax=cfg.APPLY_TAX,
                  tax_rate=cfg.TAX_RATE, deduction_krw=cfg.TAX_DEDUCTION_KRW, usdkrw=cfg.USDKRW)

    # 200일선이 처음 생기는 시점부터 비교해야 공정함 → 그 전 데이터는 신호 계산에만 사용
    pos = strategy_positions(close_px, cfg.SHORT_WINDOW, cfg.LONG_WINDOW)
    ob = None
    if getattr(cfg, "TAKE_PROFIT_PCT", 0) > 0 and getattr(cfg, "RSI_OVERBOUGHT", 0) > 0:
        ob = close_px.apply(lambda c: rsi(c.dropna(), getattr(cfg, "RSI_PERIOD", 14)).reindex(c.index)) \
            >= cfg.RSI_OVERBOUGHT
    start_idx = cfg.LONG_WINDOW + 1
    sl = slice(start_idx, None)

    res_gc = simulate(open_px.iloc[sl], close_px.iloc[sl], pos.iloc[sl], **common,
                      n_split=getattr(cfg, "SPLIT_COUNT", 1), interval=getattr(cfg, "SPLIT_INTERVAL_DAYS", 1),
                      take_profit=getattr(cfg, "TAKE_PROFIT_PCT", 0) / 100.0,
                      tp_fraction=getattr(cfg, "TAKE_PROFIT_SELL_FRACTION", 0.5),
                      overbought=(ob.iloc[sl] if ob is not None else None))
    res_bh = simulate(open_px.iloc[sl], close_px.iloc[sl], buyhold_positions(close_px.iloc[sl]), **common)
    out = {"골든크로스 전략": res_gc, "동일비중 그냥 보유": res_bh}
    if bench_close is not None:
        bo = bench_open.reindex(close_px.index).iloc[sl].to_frame("B")
        bc = bench_close.reindex(close_px.index).iloc[sl].to_frame("B")
        out[f"{cfg.BENCHMARK} 그냥 보유"] = simulate(bo, bc, buyhold_positions(bc), **common)
    return out


def report(results, cfg=config):
    os.makedirs(RESULTS_DIR, exist_ok=True)
    rows = {}
    for name, r in results.items():
        m = metrics(r.equity, r.final_after_tax, cfg.INITIAL_CAPITAL_USD)
        closed = r.trades.dropna(subset=["exit"]) if not r.trades.empty else r.trades
        m["낸 세금 합계"] = r.taxes_paid
        m["매매 횟수(왕복)"] = len(closed)
        m["승률"] = (closed["return"] > 0).mean() if len(closed) else np.nan
        m["평균 보유일"] = closed["days"].mean() if len(closed) else np.nan
        rows[name] = m
    summary = pd.DataFrame(rows)
    summary.to_csv(os.path.join(RESULTS_DIR, "summary.csv"), encoding="utf-8-sig")

    eq = pd.DataFrame({k: v.equity for k, v in results.items()})
    eq.to_csv(os.path.join(RESULTS_DIR, "equity.csv"), encoding="utf-8-sig")
    gc, bh = results["골든크로스 전략"], results["동일비중 그냥 보유"]
    gc.trades.to_csv(os.path.join(RESULTS_DIR, "trades.csv"), index=False, encoding="utf-8-sig")

    n = len(gc.sleeve_final)
    per = pd.DataFrame({
        "전략 수익률(세전)": gc.sleeve_final / (cfg.INITIAL_CAPITAL_USD / n) - 1,
        "보유 수익률(세전)": bh.sleeve_final / (cfg.INITIAL_CAPITAL_USD / n) - 1,
    })
    tcount = gc.trades.groupby("symbol").size() if not gc.trades.empty else pd.Series(dtype=int)
    per["매매 횟수"] = tcount.reindex(per.index).fillna(0).astype(int)
    per["전략이 이김"] = per["전략 수익률(세전)"] > per["보유 수익률(세전)"]
    per.sort_values("보유 수익률(세전)", ascending=False).to_csv(
        os.path.join(RESULTS_DIR, "per_symbol.csv"), encoding="utf-8-sig")

    _plot(eq, cfg)
    return summary, per


def _plot(eq, cfg):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(11, 7), sharex=True,
                                 gridspec_kw={"height_ratios": [3, 1.3]})
    names = {"골든크로스 전략": "Golden cross", "동일비중 그냥 보유": "Equal-weight buy & hold"}
    for col in eq.columns:
        label = names.get(col, col.replace(" 그냥 보유", " buy & hold"))
        a1.plot(eq.index, eq[col], label=label, lw=1.4)
        a2.plot(eq.index, eq[col] / eq[col].cummax() - 1, lw=1.0)
    a1.set_yscale("log")
    a1.set_ylabel("Portfolio value (USD, log)")
    a1.legend(frameon=False)
    a1.grid(alpha=0.25)
    a2.set_ylabel("Drawdown")
    a2.grid(alpha=0.25)
    fig.suptitle(f"SMA {cfg.SHORT_WINDOW}/{cfg.LONG_WINDOW} cross vs buy & hold "
                 f"(costs {cfg.COMMISSION_RATE + cfg.SLIPPAGE_RATE:.2%}/side"
                 f"{', 22% KR tax' if cfg.APPLY_TAX else ''})")
    fig.tight_layout()
    fig.savefig(os.path.join(RESULTS_DIR, "equity.png"), dpi=130)
    plt.close(fig)


def _print(summary, per):
    pct = ["연평균수익률(세후)", "연평균수익률(세전)", "최대낙폭(MDD)", "연변동성", "승률"]
    show = summary.copy().astype(object)
    for r in show.index:
        for c in show.columns:
            v = summary.loc[r, c]
            if pd.isna(v):
                show.loc[r, c] = "-"
            elif r in pct:
                show.loc[r, c] = f"{v:.1%}"
            elif r.startswith("최종금액") or r.startswith("낸 세금"):
                show.loc[r, c] = f"${v:,.0f}"
            elif r == "샤프지수(무위험0%)":
                show.loc[r, c] = f"{v:.2f}"
            else:
                show.loc[r, c] = f"{v:,.0f}"
    print("\n" + show.to_string())
    won = int(per["전략이 이김"].sum())
    print(f"\n종목별로 보면 전략이 그냥 보유보다 나았던 종목: {won}/{len(per)}개")
    print(f"결과 파일: {RESULTS_DIR}/ (summary.csv, per_symbol.csv, trades.csv, equity.png)")


def main():
    symbols = universe.get_symbols()
    print(f"{len(symbols)}개 종목, {config.BACKTEST_START} ~ {config.BACKTEST_END or '오늘'} 데이터 받는 중...")
    o, c = load_prices(symbols + [config.BENCHMARK], config.BACKTEST_START, config.BACKTEST_END)
    bench = config.BENCHMARK
    bo, bc = (o[bench], c[bench]) if bench in c.columns else (None, None)
    so, sc = o.drop(columns=[bench], errors="ignore"), c.drop(columns=[bench], errors="ignore")
    results = run(so, sc, bo, bc)
    summary, per = report(results)
    _print(summary, per)
    try:
        import dashboard
        print(f"대시보드: {dashboard.build()}  (열기: open dashboard.html)")
    except Exception as e:
        print(f"[경고] 대시보드 만들기 실패: {e}")


if __name__ == "__main__":
    main()
