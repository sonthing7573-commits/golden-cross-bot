"""
전략·백테스트·봇 설정.

비밀값(토스증권 client_id / client_secret)은 여기 넣지 말고 .env 파일에 넣으세요.
"""

# ── 전략 ──────────────────────────────────────────────
SHORT_WINDOW = 50    # 단기 이동평균 (일)
LONG_WINDOW = 200    # 장기 이동평균 (일)

# 종목 범위: "sp500" (S&P 500), "nasdaq100" (나스닥 100), "top50" (미국 대형주 50개), "custom" (CUSTOM_SYMBOLS 사용)
UNIVERSE = "nasdaq100"
CUSTOM_SYMBOLS = ["AAPL", "MSFT", "NVDA"]

# ── 분할 매매 ─────────────────────────────────────────
# 골든크로스 → SPLIT_COUNT번에 나눠 매수, 데드크로스 → SPLIT_COUNT번에 나눠 매도.
# 각 회차 사이는 SPLIT_INTERVAL_DAYS 거래일 이상 띄움. 방향이 바뀌면 바로 첫 회차 실행.
# SPLIT_COUNT = 1 이면 예전처럼 한 번에 다 사고 다 팔아요.
SPLIT_COUNT = 1
SPLIT_INTERVAL_DAYS = 5

# ── 익절 (절반 매도) ───────────────────────────────────
# 봇이 산 종목이 투자금 대비 TAKE_PROFIT_PCT % 이상 올랐고, 동시에 RSI(RSI_PERIOD) 가
# RSI_OVERBOUGHT 이상(단기 과매수)이면 보유분의 TAKE_PROFIT_SELL_FRACTION 만큼 한 번 팔아요.
# 나머지는 데드크로스 때 팔아요. TAKE_PROFIT_PCT = 0 이면 이 기능은 꺼져요.
TAKE_PROFIT_PCT = 30
TAKE_PROFIT_SELL_FRACTION = 0.5
RSI_PERIOD = 14
RSI_OVERBOUGHT = 70

# ── 백테스트 ──────────────────────────────────────────
BACKTEST_START = "2005-01-01"
BACKTEST_END = None                # None이면 오늘까지
INITIAL_CAPITAL_USD = 500
COMMISSION_RATE = 0.001            # 편도 수수료 (0.1%). 본인 수수료율에 맞게 바꾸세요.
SLIPPAGE_RATE = 0.0005             # 편도 슬리피지 (0.05%)
APPLY_TAX = True                   # 해외주식 양도세(22%, 연 250만원 공제) 반영
TAX_RATE = 0.22
TAX_DEDUCTION_KRW = 2_500_000
USDKRW = 1400                      # 세금 계산용 고정 환율
BENCHMARK = "QQQ"                  # 비교 기준 (나스닥 100 추종 ETF)

# ── 추천 모드 ─────────────────────────────────────────
# True 면 토스 계좌와 연동하지 않고 추천만 해요: 주문은 절대 나가지 않고(.env, --live 와 상관없이),
# 시세는 야후 파이낸스에서 받아요. 대시보드에 매수 추천 / 매도 신호만 보여줘요.
SIGNAL_ONLY = True

# ── 자동매매 봇 ───────────────────────────────────────
# 실전 주문은 .env의 LIVE_TRADING=true 와 실행 시 --live 옵션이 "둘 다" 있어야만 나갑니다.
PER_STOCK_BUDGET_USD = 5           # 자동매매용 (추천 모드에서는 안 씀)
TOTAL_BUDGET_USD = 500             # 봇이 굴릴 수 있는 최대 총액 (달러)
MIN_ORDER_USD = 1                  # 이보다 작은 매수는 건너뜀 (토스 최소 주문 금액에 맞추세요)
MAX_ORDERS_PER_RUN = 20            # 한 번 실행에 넣을 최대 주문 수 (나머지는 다음 날)
ORDER_INTERVAL_SEC = 3.0           # 주문 사이 간격 (몰아넣기 제한 회피)
REQUEST_INTERVAL_SEC = 0.3         # 시세 조회 사이 간격

# True면 "최근 FRESH_CROSS_DAYS일 안에 골든크로스가 난 종목"만 새로 매수.
# False면 50일선 > 200일선 상태인 종목을 모두 보유 대상으로 봄 (백테스트와 동일).
BUY_ONLY_ON_FRESH_CROSS = True
FRESH_CROSS_DAYS = 3

# 정규장 시작 후 몇 분 뒤부터, 마감 몇 분 전까지 주문할지
# (토스증권 금액 주문은 정규장 시작 ~ 마감 1시간 전까지만 접수)
TRADE_WINDOW_AFTER_OPEN_MIN = 15
TRADE_WINDOW_BEFORE_CLOSE_MIN = 75

TOSS_BASE_URL = "https://openapi.tossinvest.com"
