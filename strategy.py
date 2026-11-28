"""
골든크로스 / 데드크로스 신호. 백테스트와 봇이 같은 함수를 써서 결과가 어긋나지 않게 해요.
"""
import numpy as np
import pandas as pd


def trend_state(close: pd.Series, short: int, long: int) -> pd.Series:
    """
    각 날짜 종가 기준으로 단기선 > 장기선이면 1, 아니면 0.
    장기선을 계산할 데이터가 부족한 날은 NaN.
    """
    close = close.astype(float)
    s = close.rolling(short, min_periods=short).mean()
    l = close.rolling(long, min_periods=long).mean()
    state = pd.Series(np.where(s > l, 1.0, 0.0), index=close.index)
    state[l.isna() | close.isna()] = np.nan
    return state


def last_cross(close: pd.Series, short: int, long: int):
    """
    마지막 종가 기준 상태와, 가장 최근 크로스가 며칠 전이었는지 반환.
    반환: (state, days_since_cross, cross_type)
      state: 1(단기선 위) / 0(아래) / None(데이터 부족)
      days_since_cross: 0이면 마지막 날에 크로스 발생. 크로스가 없으면 None
      cross_type: "golden" / "dead" / None
    """
    st = trend_state(close, short, long).dropna()
    if st.empty:
        return None, None, None
    cur = int(st.iloc[-1])
    changes = st.diff().fillna(0).to_numpy()
    idx = np.nonzero(changes)[0]
    if len(idx) == 0:
        return cur, None, None
    last = idx[-1]
    days = len(st) - 1 - last
    ctype = "golden" if changes[last] > 0 else "dead"
    return cur, int(days), ctype


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """와일더 방식 RSI (0~100). 70 이상이면 흔히 단기 과매수로 봐요."""
    c = close.astype(float)
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out[(dn == 0) & up.notna()] = 100.0
    return out
