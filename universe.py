"""
종목 목록.

TOP50은 2026년 기준 미국 시가총액 상위권 대형주를 고른 고정 목록이에요.
시총 순위는 계속 바뀌니 가끔 직접 업데이트하세요.

주의(생존자 편향): 지금 큰 회사들은 지난 20년 동안 살아남아 커진 회사들이라서,
이 목록으로 과거를 백테스트하면 전략이든 단순 보유든 실제보다 성과가 좋게 나와요.
"""
import config

TOP50 = [
    "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "AVGO", "TSLA", "BRK.B", "JPM",
    "LLY", "V", "UNH", "XOM", "MA", "COST", "HD", "PG", "JNJ", "WMT",
    "NFLX", "ABBV", "BAC", "CRM", "ORCL", "KO", "MRK", "CVX", "AMD", "PEP",
    "TMO", "ADBE", "LIN", "CSCO", "ACN", "MCD", "WFC", "ABT", "DIS", "IBM",
    "QCOM", "GE", "INTU", "TXN", "CAT", "AMGN", "NOW", "PM", "ISRG", "VZ",
]


# 나스닥 100 구성 종목 (Nasdaq 공식 목록, 2026-11-02 기준, 101개 중 GOOG 제외)
# GOOG(알파벳 C주)는 GOOGL과 같은 회사라 중복을 피하려고 뺐어요.
# 나스닥 100은 매년 12월 셋째 금요일 장 마감 후 종목을 교체해요. 교체되면 이 목록도 바꿔야 해요.
NASDAQ100 = [
    "ADBE", "AMD", "ABNB", "ALNY", "GOOGL", "AMZN", "AEP", "AMGN", "ADI", "AAPL",
    "AMAT", "APP", "ARM", "ASML", "ALAB", "ADSK", "ADP", "AXON", "BKR", "BKNG",
    "AVGO", "CDNS", "CTAS", "CSCO", "CCEP", "CMCSA", "CEG", "CPRT", "CRWV", "COST",
    "CRWD", "CSX", "DDOG", "DXCM", "FANG", "DASH", "EXC", "FAST", "FER", "FTNT",
    "GEHC", "GILD", "HONA", "HON", "IDXX", "INTC", "INTU", "ISRG", "KDP", "KLAC",
    "LRCX", "LIN", "LITE", "MAR", "MRVL", "MELI", "META", "MCHP", "MU", "MSFT",
    "MRNA", "MDLZ", "MPWR", "MNST", "NBIS", "NFLX", "NVDA", "NXPI", "ORLY", "ODFL",
    "PCAR", "PLTR", "PANW", "PAYX", "PYPL", "PDD", "PEP", "QCOM", "REGN", "RKLB",
    "ROP", "ROST", "SNDK", "STX", "SHOP", "SPCX", "SBUX", "MSTR", "SNPS", "TMUS",
    "TTWO", "TER", "TSLA", "TXN", "TRI", "VRTX", "WMT", "WDC", "WDAY", "XEL",
]


# S&P 500 구성 종목 (2026-11-04 오클라 편입 반영 기준, 503개 중 GOOG·FOX·NWS 제외 → 500개)
# 같은 회사의 두 번째 주식(GOOG, FOX, NWS)은 중복을 피하려고 뺐어요.
# S&P 500은 분기마다(3·6·9·12월) 그리고 수시로 종목이 바뀌어요. 바뀌면 이 목록도 업데이트하세요.
SP500 = [
    "MMM", "AOS", "ABT", "ABBV", "ACN", "ADBE", "AMD", "AES", "AFL", "A", "APD", "ABNB", "AKAM",
    "ALB", "ARE", "ALGN", "ALLE", "LNT", "ALL", "GOOGL", "MO", "AMZN", "AMCR", "AEE", "AEP", "AXP",
    "AIG", "AMT", "AWK", "AMP", "AME", "AMGN", "APH", "ADI", "AON", "APA", "APO", "AAPL", "AMAT",
    "APP", "APTV", "ACGL", "ADM", "ARES", "ANET", "AJG", "AIZ", "T", "ATO", "ADSK", "ADP", "AZO",
    "AVY", "AXON", "BKR", "BALL", "BAC", "BAX", "BDX", "BRK.B", "BBY", "TECH", "BIIB", "BLK", "BX",
    "XYZ", "BE", "BNY", "BA", "BKNG", "BSX", "BMY", "AVGO", "BR", "BRO", "BF.B", "BG", "BXP",
    "CHRW", "CDNS", "CPT", "COF", "CAH", "CCL", "CARR", "CVNA", "CASY", "CAT", "CBOE", "CBRE",
    "CDW", "COR", "CNC", "CNP", "CF", "CRL", "SCHW", "CHTR", "CVX", "CMG", "CB", "CHD", "CIEN",
    "CI", "CINF", "CTAS", "CSCO", "C", "CFG", "CLX", "CME", "CMS", "KO", "CTSH", "COHR", "COIN",
    "CL", "CMCSA", "FIX", "COP", "ED", "STZ", "CEG", "COO", "CPRT", "GLW", "CPAY", "CSGP", "COST",
    "CRH", "CRWD", "CCI", "CSX", "CMI", "CVS", "DHR", "DRI", "DDOG", "DVA", "DECK", "DE", "DELL",
    "DAL", "DVN", "DXCM", "FANG", "DLR", "DG", "DLTR", "D", "DPZ", "DASH", "DOV", "DOW", "DHI",
    "DTE", "DUK", "DD", "ETN", "EBAY", "ECHO", "ECL", "EIX", "EW", "ELV", "EME", "EMR", "ETR",
    "EOG", "EQT", "EFX", "EQIX", "ERIE", "ESS", "EL", "EG", "EVRG", "P", "ES", "EXC", "EXE", "EXPE",
    "EXPD", "EXR", "XOM", "FFIV", "FDS", "FICO", "FAST", "FRT", "FDX", "FDXF", "FERG", "FIS",
    "FITB", "FSLR", "FE", "FISV", "FLEX", "F", "FTNT", "FTV", "FOXA", "BEN", "FCX", "GRMN", "IT",
    "GE", "GEHC", "GEV", "GEN", "GNRC", "GD", "GIS", "GM", "GPC", "GILD", "GPN", "GL", "GDDY", "GS",
    "HAL", "HIG", "HAS", "HCA", "DOC", "HSIC", "HSY", "HPE", "HLT", "HD", "HONA", "HON", "HRL",
    "HST", "HWM", "HPQ", "HUBB", "HUM", "HBAN", "HII", "IBM", "IEX", "IDXX", "ITW", "ILMN", "INCY",
    "IR", "PODD", "INTC", "IBKR", "ICE", "IFF", "IP", "INTU", "ISRG", "IVZ", "INVH", "IQV", "IRM",
    "JBHT", "JBL", "JKHY", "J", "JNJ", "JCI", "JPM", "KDP", "KEY", "KEYS", "KMB", "KIM", "KMI",
    "KKR", "KLAC", "KHC", "KR", "LHX", "LH", "LRCX", "LVS", "LDOS", "LEN", "LII", "LLY", "LIN",
    "LYV", "LMT", "L", "LOW", "LULU", "LITE", "LYB", "MTB", "MPC", "MAR", "MRSH", "MLM", "MRVL",
    "MAS", "MA", "MKC", "MCD", "MCK", "MDT", "MRK", "META", "MET", "MTD", "MGM", "MCHP", "MU",
    "MSFT", "MAA", "MRNA", "MDLZ", "MPWR", "MNST", "MCO", "MS", "MOS", "MSI", "MSCI", "NDAQ",
    "NTAP", "NFLX", "NEM", "NWSA", "NEE", "NKE", "NI", "NDSN", "NSC", "NTRS", "NOC", "NCLH", "NRG",
    "NUE", "NVDA", "NVR", "NXPI", "ORLY", "OXY", "OKTA", "ODFL", "OMC", "ON", "OKE", "ORCL", "OTIS",
    "PCAR", "PKG", "PLTR", "PANW", "PH", "PAYX", "PYPL", "PNR", "PEP", "PFE", "PCG", "PM", "PSX",
    "PNW", "PNC", "PPG", "PPL", "PFG", "PG", "PGR", "PLD", "PRU", "PTC", "PEG", "PSA", "PHM", "Q",
    "QCOM", "PWR", "DGX", "RL", "RJF", "RDDT", "O", "REG", "REGN", "RF", "RSG", "RMD", "RVTY",
    "HOOD", "ROK", "ROL", "ROP", "ROST", "RCL", "RTX", "SPGI", "CRM", "SNDK", "SBAC", "SLB", "STX",
    "SRE", "NOW", "SHW", "SPG", "SKYD", "SWKS", "SJM", "SW", "SNA", "SOLV", "SO", "LUV", "SWK",
    "SBUX", "STT", "STLD", "STE", "SYK", "SMCI", "SYF", "SNPS", "SYY", "TMUS", "TROW", "TTWO",
    "TPR", "TRGP", "TGT", "TEL", "TDY", "TER", "TSLA", "TXN", "TPL", "TXT", "TMO", "TJX", "TKO",
    "TSCO", "TT", "TDG", "TRV", "TRMB", "TFC", "TWLO", "TYL", "TSN", "USB", "UBER", "UDR", "ULTA",
    "UNP", "UAL", "UPS", "URI", "UNH", "UHS", "VLO", "VEEV", "VTR", "VLTO", "VRSN", "VRSK", "VZ",
    "VRTX", "VRT", "VTRS", "VICI", "V", "VST", "VMRK", "VMC", "VYLR", "WRB", "GWW", "WAB", "WMT",
    "DIS", "WM", "WAT", "WEC", "WFC", "WELL", "WST", "WDC", "WY", "WSM", "WMB", "WTW", "WDAY",
    "WYNN", "XEL", "XYL", "YUM", "ZBRA", "ZBH", "ZTS"
]


def get_symbols():
    if config.UNIVERSE == "top50":
        return list(TOP50)
    if config.UNIVERSE == "sp500":
        return list(SP500)
    if config.UNIVERSE == "nasdaq100":
        return list(NASDAQ100)
    if config.UNIVERSE == "custom":
        return list(config.CUSTOM_SYMBOLS)
    raise ValueError(f"알 수 없는 UNIVERSE 설정: {config.UNIVERSE}")


def to_yahoo(symbol: str) -> str:
    """토스/일반 표기(BRK.B) → 야후 표기(BRK-B)."""
    return symbol.replace(".", "-")
