"""
봇 대시보드: dashboard.html 한 장으로 오늘 신호, 봇 보유 종목, 주문 내역, 백테스트, 매매 기준을 보여줘요.

- bot.py 와 backtest.py 가 끝날 때마다 자동으로 다시 만들어요.
- 직접 만들고 브라우저로 열기:  python dashboard.py
- 인터넷 연결 없이 열리는 파일 하나예요 (외부 라이브러리 안 씀).
"""
import csv
import html
import json
import os
import subprocess
import sys
from datetime import datetime

import config

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboard.html")
SNAPSHOT = os.path.join(HERE, "state", "last_run.json")
LEDGER = os.path.join(HERE, "state", "ledger.json")
ORDERS = os.path.join(HERE, "logs", "orders.csv")
SUMMARY = os.path.join(HERE, "results", "summary.csv")
EQUITY = os.path.join(HERE, "results", "equity.csv")
NAMES = os.path.join(HERE, "state", "names.json")
BALANCE = os.path.join(HERE, "state", "balance.json")
AI_REPORT = os.path.join(HERE, "reports", "ai_team_latest.md")
_NAMES = {}


def _sym(sym):
    """종목 코드 + 한글 이름 칸."""
    nm = _NAMES.get(sym)
    return (f'<td class="sym">{E(sym)}' + (f'<span class="nm">{E(nm)}</span>' if nm else "") + "</td>")

E = html.escape


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _read_csv(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _money(v, digits=2):
    try:
        return f"${float(v):,.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def _pct(v, digits=1, sign=False):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "-"
    return f"{f:+.{digits}%}" if sign else f"{f:.{digits}%}"


# ─────────────────────────── 섹션 ───────────────────────────
def _kpis(snap, ledger):
    owned = ledger.get("positions", {})
    if snap.get("signal_only"):
        sigs = snap.get("signals", [])
        up = sum(1 for x in sigs if x.get("state") == 1)
        tiles = [("매수 추천", f"{sum(1 for o in snap.get('orders', []) if o['side'] == 'BUY')}건", "새 골든크로스"),
                 ("매도 신호", f"{len(snap.get('sell_signals', []))}건", "새 데드크로스"),
                 ("상승 추세 종목", f"{up}/{len(sigs)}" if sigs else "-", "50일선 > 200일선"),
                 ("추천으로 산 종목", f"{len(owned)}개", "직접 관리")]
        cells = "".join(f'<div class="tile"><div class="tile-label">{E(a)}</div><div class="tile-value">{E(b)}</div>'
                        f'<div class="tile-sub">{E(c)}</div></div>' for a, b, c in tiles)
        return f'<section class="tiles">{cells}</section>'
    sigs = snap.get("signals", [])
    up = sum(1 for s in sigs if s.get("state") == 1)
    bot_value = snap.get("bot_value")
    tiles = [
        ("봇 보유 평가금액", _money(bot_value) if bot_value is not None else "-",
         f"한도 {_money(config.TOTAL_BUDGET_USD, 0)}" + ("" if bot_value is not None else " · 토스 연결 후 표시")),
        ("봇 보유 종목", f"{len(owned)}개", f"종목당 {_money(config.PER_STOCK_BUDGET_USD, 0)}"),
        ("상승 추세 종목", f"{up}/{len(sigs)}" if sigs else "-", "50일선 > 200일선"),
        ("이번 실행 주문" if snap.get("mode") == "LIVE" else "오늘 계획", f"{len(snap.get('orders', []))}건",
         snap.get("mode_label", "")),
    ]
    cells = "".join(
        f'<div class="tile"><div class="tile-label">{E(a)}</div>'
        f'<div class="tile-value">{E(b)}</div><div class="tile-sub">{E(c)}</div></div>'
        for a, b, c in tiles)
    return f'<section class="tiles">{cells}</section>'


def _md(text):
    """회의록용 아주 작은 마크다운 변환 (##, ###, -, **굵게**, 문단)."""
    import re
    out, in_list = [], False
    for raw in text.splitlines():
        line = raw.rstrip()
        b = lambda t: re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", E(t))
        if line.startswith("- ") or line.startswith("* "):
            if not in_list:
                out.append("<ul class=\"rules\">"); in_list = True
            out.append(f"<li>{b(line[2:])}</li>"); continue
        if in_list:
            out.append("</ul>"); in_list = False
        if line.startswith("### "):
            out.append(f"<h3>{b(line[4:])}</h3>")
        elif line.startswith("## "):
            out.append(f"<h3>{b(line[3:])}</h3>")
        elif line.startswith("# "):
            continue
        elif line:
            out.append(f"<p>{b(line)}</p>")
    if in_list:
        out.append("</ul>")
    return "".join(out)


def _ai_team():
    try:
        with open(AI_REPORT, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    when = datetime.fromtimestamp(os.path.getmtime(AI_REPORT)).strftime("%Y-%m-%d %H:%M")
    return (f'<section class="ai"><h2>AI 투자팀 회의록 <span class="muted small">{E(when)} 작성 · '
            f'참고용 의견이에요 · 결정 규칙은 그대로예요</span></h2>{_md(text)}</section>')


def _recommend(snap, ledger):
    """추천 모드: 오늘의 매수 추천 / 매도 신호."""
    sigs = {x["symbol"]: x for x in snap.get("signals", [])}
    owned = ledger.get("positions", {})
    buys = [o for o in snap.get("orders", []) if o["side"] == "BUY"]

    def row(sym, extra):
        x = sigs.get(sym, {})
        r = x.get("rsi")
        return (f'<tr>{_sym(sym)}<td class="nw">{E(extra)}</td><td class="num">{_money(x.get("close"))}</td>'
                f'<td class="num">{_money(x.get("sma_s"))}</td><td class="num">{_money(x.get("sma_l"))}</td>'
                f'<td class="num">{format(r, ".0f") if r is not None else "-"}</td></tr>')
    head = ('<thead><tr><th>종목</th><th>신호</th><th class="num">종가</th>'
            f'<th class="num">{config.SHORT_WINDOW}일선</th><th class="num">{config.LONG_WINDOW}일선</th>'
            '<th class="num">RSI</th></tr></thead>')
    b = "".join(row(o["symbol"], o.get("reason", "")) for o in buys)
    sells = snap.get("sell_signals", [])
    sl = "".join(row(x["symbol"], f'데드크로스 · {x["days"]}일 전' + (" · 추천으로 산 종목" if x.get("held") else ""))
                 for x in sorted(sells, key=lambda z: (not z.get("held"), z["days"])))
    buy_html = (f'<table>{head}<tbody>{b}</tbody></table>' if b else
                '<p class="muted">오늘은 새로 골든크로스가 난 종목이 없어요.</p>')
    sell_html = (f'<table>{head}<tbody>{sl}</tbody></table>' if sl else
                 '<p class="muted">새로 데드크로스가 난 종목이 없어요.</p>')
    return (f'<section><h2>매수 추천 <span class="muted small">최근 {config.FRESH_CROSS_DAYS}거래일 안에 골든크로스 · '
            f'매수 금액은 직접 정하세요</span></h2>{buy_html}</section>'
            f'<section><h2>매도 신호 <span class="muted small">최근 {config.FRESH_CROSS_DAYS}거래일 안에 데드크로스, '
            f'또는 추천으로 산 종목이 하락 추세</span></h2>{sell_html}</section>')


def _orders_now(snap):
    orders = snap.get("orders", [])
    live = snap.get("mode") == "LIVE"
    title = "이번 실행 주문" if live else "오늘 매수·매도 계획"
    if not orders:
        return (f'<section><h2>{title}</h2><p class="muted">'
                + ("이번 실행에서는 주문할 종목이 없었어요." if live else "새로 사거나 팔 종목이 없어요.")
                + '</p></section>')
    rows = ""
    for o in orders:
        side = "매수" if o["side"] == "BUY" else "매도"
        amt = _money(o["amount_usd"]) if o["side"] == "BUY" else f'{o["quantity"]}주 (전량)'
        rows += (f'<tr>{_sym(o["symbol"])}'
                 f'<td><span class="pill {"buy" if o["side"] == "BUY" else "sell"}">{side}</span></td>'
                 f'<td class="num">{E(amt)}</td><td>{E(o.get("reason", ""))}</td></tr>')
    total = sum(float(o.get("amount_usd") or 0) for o in orders if o["side"] == "BUY")
    head = (f"실제로 낸 주문 · 매수 합계 {_money(total)}" if live
            else f"실전 모드라면 다음 실행 때 낼 주문 · 매수 합계 {_money(total)}")
    return (f'<section><h2>{title} <span class="muted small">{head}</span></h2>'
            f'<table><thead><tr><th>종목</th><th>구분</th><th class="num">금액/수량</th><th>이유</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></section>')


def _short_note(note, owned, state):
    """로그용 긴 판단 문구 → 표에 들어갈 짧은 말."""
    if not note:
        if owned:
            return "보유 유지"
        return "대기" if state != 1 else "매수 안 함"
    rules = [("직접 보유", "관리 제외"), ("새로 매수하지 않음", "매수 안 함 · 크로스가 오래됨"),
             ("오늘 이미 주문", "오늘 이미 주문함"), ("체결 대기", "체결 대기 중"), ("데이터 부족", "데이터 부족"),
             ("총 투자 한도", "한도 도달 · 매수 안 함"), ("매수 가능 금액 부족", "달러 부족 · 매수 안 함"),
             ("주문 한도", "다음 실행으로 미룸"), ("분할", note), ("장부", "장부 정리"), ("익절", note)]
    for key, label in rules:
        if key in note:
            return label
    return note


def _signals(snap, ledger):
    sigs = snap.get("signals", [])
    if not sigs:
        return ""
    owned = ledger.get("positions", {})
    notes = snap.get("notes", {})
    ordered = {o["symbol"]: o for o in snap.get("orders", [])}

    def sort_key(s):
        d = s.get("days")
        return (d if d is not None else 99999, s["symbol"])

    rows = ""
    for s in sorted(sigs, key=sort_key):
        sym = s["symbol"]
        st = s.get("state")
        if st == 1:
            trend = '<span class="chip up">▲ 상승</span>'
        elif st == 0:
            trend = '<span class="chip down">▼ 하락</span>'
        else:
            trend = '<span class="chip">데이터 부족</span>'
        ct, days = s.get("ctype"), s.get("days")
        cross = "-"
        if ct:
            cross = f'{"골든" if ct == "golden" else "데드"}크로스 · {days}일 전'
        sma_s, sma_l = s.get("sma_s"), s.get("sma_l")
        gap = (sma_s / sma_l - 1) if sma_s and sma_l else None
        if sym in ordered:
            o = ordered[sym]
            judge = ("매수 추천" if o["side"] == "BUY" else "매도 신호") if getattr(config, "SIGNAL_ONLY", False) else \
                (("매수 " + _money(o["amount_usd"])) if o["side"] == "BUY" else "전량 매도")
            judge_cls = "act"
        else:
            judge = _short_note(notes.get(sym), sym in owned, st)
            judge_cls = ""
        fresh = 1 if (days is not None and days <= config.FRESH_CROSS_DAYS) else 0
        rows += (
            f'<tr data-state="{st if st is not None else -1}" data-owned="{1 if sym in owned else 0}" '
            f'data-fresh="{fresh}">'
            f'{_sym(sym)}<td>{trend}</td><td class="nw">{E(cross)}</td>'
            f'<td class="num">{_money(s.get("close"))}</td>'
            f'<td class="num">{_money(sma_s)}</td><td class="num">{_money(sma_l)}</td>'
            f'<td class="num">{_pct(gap, 1, True) if gap is not None else "-"}</td>'
            f'<td class="num{" ob" if (s.get("rsi") or 0) >= getattr(config, "RSI_OVERBOUGHT", 70) else ""}">'
            f'{format(s["rsi"], ".0f") if s.get("rsi") is not None else "-"}</td>'
            f'<td>{"봇 보유" if sym in owned else ""}</td>'
            f'<td class="{judge_cls}">{E(judge)}</td></tr>')
    last_bar = max((s.get("last_bar") or "" for s in sigs), default="")
    return f'''
<section>
  <h2>오늘의 신호 <span class="muted small">마지막 완성 봉 {E(last_bar)} 종가 기준 · 최근 크로스 순</span></h2>
  <div class="filters" role="group" aria-label="신호 필터">
    <button data-f="fresh" class="on">최근 {config.FRESH_CROSS_DAYS}일 크로스</button>
    <button data-f="all">전체 {len(sigs)}종목</button>
    <button data-f="up">상승 추세</button>
    <button data-f="down">하락 추세</button>
    <button data-f="owned">봇 보유</button>
  </div>
  <div class="scroll"><table id="sig">
    <thead><tr><th>종목</th><th>추세</th><th>마지막 크로스</th><th class="num">종가</th>
    <th class="num">{config.SHORT_WINDOW}일선</th><th class="num">{config.LONG_WINDOW}일선</th>
    <th class="num">선 간격</th><th class="num">RSI</th><th>봇</th><th>오늘 판단</th></tr></thead>
    <tbody>{rows}</tbody></table></div>
</section>'''


def _account(ledger):
    """현금과 봇 보유 금액만 보여줌. 직접 산 종목은 표시하지 않음."""
    bal = _read_json(BALANCE, {})
    if not bal:
        return ('<section><h2>내 계좌</h2><p class="muted">아직 잔고 조회 기록이 없어요. '
                '<code>python bot.py --balance</code>를 실행하세요.</p></section>')
    owned = ledger.get("positions", {})
    bot_items = [i for i in bal.get("items", []) if i.get("symbol") in owned]
    bot_val = sum(i["value"] for i in bot_items)
    krw = bal.get("krw_cash")
    tiles = [("달러 현금", _money(bal.get("usd_cash")), "봇이 쓸 수 있는 돈"),
             ("원화 현금", f"{krw:,.0f}원" if krw is not None else "-", "환전 전"),
             ("봇 보유 평가금액", _money(bot_val), f"{len(bot_items)}종목 · 한도 {_money(config.TOTAL_BUDGET_USD, 0)}")]
    t = "".join(f'<div class="tile"><div class="tile-label">{E(a)}</div><div class="tile-value">{E(b)}</div>'
                f'<div class="tile-sub">{E(c)}</div></div>' for a, b, c in tiles)
    when = bal.get("time_kst", "")[:16].replace("T", " ")
    return (f'<section><h2>내 계좌 <span class="muted small">{E(when)} KST 조회 · 직접 산 종목은 표시하지 않아요</span></h2>'
            f'<div class="tiles3" style="margin-bottom:0">{t}</div></section>')


def _positions(snap, ledger):
    owned = ledger.get("positions", {})
    holds = dict(snap.get("holdings", {}))
    for i in _read_json(BALANCE, {}).get("items", []):
        holds.setdefault(i.get("symbol"), {"value": i.get("value")})
    if not owned:
        body = '<p class="muted">봇이 산 종목이 아직 없어요.</p>'
    else:
        rows = ""
        for sym, p in sorted(owned.items()):
            h = holds.get(sym, {})
            inv = p.get("invested_usd") or p.get("amount_usd")
            val = h.get("value")
            ret = (float(val) / float(inv) - 1) if inv and val else None
            cls = "pos" if (ret or 0) > 0 else ("neg" if (ret or 0) < 0 else "")
            rows += (f'<tr>{_sym(sym)}<td>{E(p.get("since", "-"))}</td>'
                     f'<td class="num">{_money(inv)}</td><td class="num">{_money(val)}</td>'
                     f'<td class="num {cls}">{_pct(ret, 1, True) if ret is not None else "-"}</td></tr>')
        body = (f'<table><thead><tr><th>종목</th><th>매수일</th><th class="num">투자금</th>'
                f'<th class="num">평가금액</th><th class="num">수익률</th></tr></thead><tbody>{rows}</tbody></table>')
    title = "추천으로 산 종목 <span class=\"muted small\">이제 직접 관리해요 · 평가금액은 마지막 잔고 조회 기준</span>" \
        if snap.get("signal_only") else "봇 보유 종목"
    return f'<section><h2>{title}</h2>{body}</section>'


def _history():
    rows_raw = _read_csv(ORDERS)[-30:][::-1]
    if not rows_raw:
        return '<section><h2>주문 기록</h2><p class="muted">아직 주문 기록이 없어요.</p></section>'
    rows = ""
    for r in rows_raw:
        side = "매수" if r.get("side") == "BUY" else "매도"
        amt = _money(r["amount_usd"]) if r.get("amount_usd") else f'{r.get("quantity", "")}주'
        status = r.get("status", "")
        status_label = {"would_submit": "테스트", "submitted": "접수"}.get(status, status)
        rows += (f'<tr><td>{E(r.get("time_kst", "")[:16].replace("T", " "))}</td>'
                 f'{_sym(r.get("symbol", ""))}'
                 f'<td><span class="pill {"buy" if r.get("side") == "BUY" else "sell"}">{side}</span></td>'
                 f'<td class="num">{E(amt)}</td><td>{E(status_label)}</td><td>{E(r.get("reason", ""))}</td></tr>')
    return (f'<section><h2>주문 기록 <span class="muted small">최근 30건 · logs/orders.csv</span></h2>'
            f'<div class="scroll"><table><thead><tr><th>시간(KST)</th><th>종목</th><th>구분</th>'
            f'<th class="num">금액/수량</th><th>상태</th><th>이유</th></tr></thead><tbody>{rows}</tbody></table></div></section>')


SERIES = [("골든크로스 전략", "s1"), ("동일비중 그냥 보유", "s2"), (f"{config.BENCHMARK} 그냥 보유", "s3")]


def _series(eq_rows):
    """equity.csv 의 열 이름으로 시리즈 이름을 정함 (비교 기준 ETF가 바뀌어도 맞게)."""
    cols = list(eq_rows[0].keys())[1:] if eq_rows else []
    return [(n, f"s{i + 1}") for i, n in enumerate(cols[:3])] or SERIES


def _backtest():
    summ = _read_csv(SUMMARY)
    eq = _read_csv(EQUITY)
    if not summ or not eq:
        return ('<section><h2>백테스트</h2><p class="muted">아직 백테스트 결과가 없어요. '
                '<code>python backtest.py</code>를 실행하세요.</p></section>')
    series = _series(eq)
    cols = [c for c in summ[0].keys() if c]
    first = list(summ[0].keys())[0]
    names = [c for c in cols if c != first]
    want = {"최종금액(세후,전량매도가정)": ("최종 금액 (세후)", "money"), "연평균수익률(세후)": ("연평균 수익률 (세후)", "pct"),
            "최대낙폭(MDD)": ("최대 낙폭", "pct"), "샤프지수(무위험0%)": ("샤프지수", "num"),
            "매매 횟수(왕복)": ("매매 횟수", "int"), "승률": ("승률", "pct")}
    body = ""
    for r in summ:
        key = r[first]
        if key not in want:
            continue
        label, kind = want[key]
        tds = ""
        for n in names:
            v = r.get(n)
            if v in (None, ""):
                s = "-"
            elif kind == "money":
                s = _money(v, 0)
            elif kind == "pct":
                s = _pct(v)
            elif kind == "int":
                s = f"{float(v):,.0f}"
            else:
                s = f"{float(v):.2f}"
            tds += f'<td class="num">{s}</td>'
        body += f"<tr><td>{E(label)}</td>{tds}</tr>"
    head = "".join(f'<th class="num"><span class="key {k}"></span>{E(n)}</th>'
                   for n, k in series if n in names)

    # 주간 종가로 줄여서 차트 데이터
    weekly, last_week = [], None
    for r in eq:
        d = r[list(r.keys())[0]][:10]
        wk = datetime.strptime(d, "%Y-%m-%d").isocalendar()[:2]
        row = [d] + [float(r[n]) if r.get(n) else None for n, _ in series]
        if wk == last_week:
            weekly[-1] = row
        else:
            weekly.append(row)
            last_week = wk
    data = json.dumps(weekly, separators=(",", ":"))
    start = weekly[0][0] if weekly else ""
    return f'''
<section>
  <h2>백테스트 <span class="muted small">{E(start[:4])}년부터 {_money(config.INITIAL_CAPITAL_USD, 0)} 시작 · 수수료와 세금 반영</span></h2>
  <figure class="chart" aria-label="백테스트 자산 변화">
    <div class="legend">{"".join(f'<span><i class="key {k}"></i>{E(n)}</span>' for n, k in series)}</div>
    <svg id="eq" viewBox="0 0 900 360" role="img" aria-label="세 전략의 자산 변화, 로그 눈금"></svg>
    <div id="tip" class="tip" hidden></div>
    <figcaption class="muted small">세로축은 로그 눈금이에요(같은 간격 = 같은 비율). 선 끝 금액은 팔기 전 평가금액이고, 아래 표의 최종 금액은 전부 팔고 세금을 낸 뒤 금액이에요.</figcaption>
  </figure>
  <table><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table>
  <p class="muted small">지금의 시총 상위 50개로 과거를 돌려서 결과가 실제보다 좋게 나와요(생존자 편향). 두 방식의 차이를 보는 용도로 쓰세요.</p>
</section>
<script>window.EQ = {data}; window.EQN = {json.dumps([n for n, _ in series], ensure_ascii=False)};</script>'''


def _rules():
    if getattr(config, "SIGNAL_ONLY", False):
        items = [
            "<b>추천 모드</b>: 토스 계좌와 연동하지 않아요. 주문은 나가지 않고, 매일 아침 06:30에 전날 미국 종가로 추천만 보여줘요. 시세는 야후 파이낸스.",
            f"<b>매수 추천</b>: {config.SHORT_WINDOW}일선이 {config.LONG_WINDOW}일선 위로 올라선 종목(골든크로스). "
            f"크로스 후 {config.FRESH_CROSS_DAYS}거래일 동안 추천에 남아요. 살지, 얼마나 살지는 직접 정해요.",
            f"<b>매도 신호</b>: {config.SHORT_WINDOW}일선이 {config.LONG_WINDOW}일선 아래로 내려간 종목(데드크로스).",
            (f"<b>익절 참고</b>: 추천으로 산 종목이 +{config.TAKE_PROFIT_PCT}% 이상이고 RSI({config.RSI_PERIOD}) "
             f"{config.RSI_OVERBOUGHT} 이상이면 절반 매도를 고려해요." if getattr(config, "TAKE_PROFIT_PCT", 0) > 0 else
             "<b>익절</b>: 꺼져 있어요."),
            "<b>보지 않는 것</b>: 뉴스, 실적, 장중 가격. 판단은 마감 종가로만 해요.",
        ]
        return '<section><h2>추천 기준</h2><ul class="rules">' + "".join(f"<li>{i}</li>" for i in items) + "</ul></section>"
    split = getattr(config, "SPLIT_COUNT", 1)
    split_txt = ("한 번에 전부" if split <= 1 else
                 f"{split}번에 나눠 {getattr(config, 'SPLIT_INTERVAL_DAYS', 1)}거래일 간격으로")
    fresh = (f"최근 {config.FRESH_CROSS_DAYS}거래일 안에 골든크로스가 난 종목만 새로 사요."
             if config.BUY_ONLY_ON_FRESH_CROSS else "상승 추세인 종목은 모두 사요.")
    items = ([f"<b>추천 모드</b>: 토스 계좌와 연동하지 않아요. 주문은 나가지 않고, 매일 추천만 보여줘요. "
              f"시세는 야후 파이낸스, 매일 00:30에 갱신돼요."] if getattr(config, "SIGNAL_ONLY", False) else []) + [
        f"<b>매수</b>: 전날 종가 기준 {config.SHORT_WINDOW}일선이 {config.LONG_WINDOW}일선 위로 올라서면 "
        f"종목당 {_money(config.PER_STOCK_BUDGET_USD, 0)}어치를 {split_txt} 시장가로 사요. {fresh}",
        f"<b>매도</b>: 봇이 산 종목의 {config.SHORT_WINDOW}일선이 {config.LONG_WINDOW}일선 아래로 내려가면 {split_txt} 팔아요. 손절·익절 기준은 없어요.",
        (f"<b>익절</b>: 봇이 산 종목이 +{config.TAKE_PROFIT_PCT}% 이상 오르고 RSI({config.RSI_PERIOD})가 "
         f"{config.RSI_OVERBOUGHT} 이상(단기 과매수)이면 절반을 한 번 팔아요. 나머지는 데드크로스 때 팔아요."
         if getattr(config, "TAKE_PROFIT_PCT", 0) > 0 else "<b>익절</b>: 꺼져 있어요."),
        f"<b>한도</b>: 봇 전체 {_money(config.TOTAL_BUDGET_USD, 0)}, 한 번 실행에 주문 최대 {config.MAX_ORDERS_PER_RUN}건, 주문 사이 {config.ORDER_INTERVAL_SEC:g}초.",
        "<b>건드리지 않는 것</b>: 직접 산 종목, 오늘 이미 주문한 종목, 체결 대기 중인 종목. 뉴스·실적은 보지 않아요.",
        f"<b>실행 시간</b>: 미국 정규장 시작 {config.TRADE_WINDOW_AFTER_OPEN_MIN}분 후부터 마감 {config.TRADE_WINDOW_BEFORE_CLOSE_MIN}분 전까지. 휴장일엔 쉬어요.",
        "<b>안전장치</b>: 실전 주문은 .env의 LIVE_TRADING=true와 --live 옵션이 둘 다 있어야 나가요. 폴더에 STOP 파일을 만들면 즉시 멈춰요.",
    ]
    return '<section><h2>매매 기준</h2><ul class="rules">' + "".join(f"<li>{i}</li>" for i in items) + "</ul></section>"


# ─────────────────────────── 페이지 ───────────────────────────
CSS = """
.viz-root{color-scheme:light;--bg:#f6f6f4;--surface-1:#fcfcfb;--line:#e4e3df;--grid:#ecebe7;
--text-primary:#0b0b0b;--text-secondary:#52514e;--muted:#77766f;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--good:#0ca30c;--good-text:#006300;--critical:#d03b3b;--crit-text:#b02e2e;
--good-bg:#e7f4e7;--crit-bg:#fbeaea;--act-bg:#eef4fc}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;--bg:#111110;
--surface-1:#1a1a19;--line:#2e2e2b;--grid:#262624;--text-primary:#f0efec;--text-secondary:#c3c2b7;--muted:#9a998f;
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--good-text:#5fd45f;--crit-text:#f08a8a;--good-bg:#16301a;--crit-bg:#3a1c1c;--act-bg:#1a2a40}}
*{box-sizing:border-box}
body{margin:0}
.viz-root{background:var(--bg);color:var(--text-primary);min-height:100vh;
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard","Segoe UI",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 60px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:18px}
h1{font-size:22px;margin:0}
.meta{color:var(--text-secondary);font-size:13px}
.badge{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid var(--line)}
.badge.live{background:var(--crit-bg);color:var(--crit-text);border-color:transparent}
.badge.test{background:var(--act-bg);color:var(--s1);border-color:transparent}
section{background:var(--surface-1);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin-top:14px}
h2{font-size:16px;margin:0 0 12px}
.muted{color:var(--muted)} .small{font-size:12px;font-weight:400;margin-left:6px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;background:none;border:0;padding:0}
.tile{background:var(--surface-1);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.tile-label{color:var(--text-secondary);font-size:12px}
.tile-value{font-size:24px;font-weight:650;margin:2px 0;font-variant-numeric:tabular-nums}
.tile-sub{color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{font-size:12px;color:var(--text-secondary);font-weight:600;text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:8px 10px;border-bottom:1px solid var(--grid);vertical-align:top}
tr:last-child td{border-bottom:0}
.num{text-align:right;white-space:nowrap} .nw{white-space:nowrap}
.sym{font-weight:650;white-space:nowrap} .nm{display:block;font-weight:400;font-size:12px;color:var(--text-secondary);white-space:normal;max-width:180px}
.scroll{overflow-x:auto}
.chip{display:inline-block;padding:1px 8px;border-radius:6px;font-size:12px;font-weight:600;white-space:nowrap;color:var(--text-secondary);background:var(--grid)}
.chip.up{color:var(--good-text);background:var(--good-bg)}
.chip.down{color:var(--crit-text);background:var(--crit-bg)}
.pill{font-size:12px;font-weight:600}
.pill.buy{color:var(--good-text)} .pill.sell{color:var(--crit-text)}
td.act{font-weight:600;background:var(--act-bg)}
.pos{color:var(--good-text)} .neg{color:var(--crit-text)} td.ob{font-weight:650;color:var(--crit-text)}
.filters{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}
.filters button{font:inherit;font-size:12px;padding:4px 12px;border-radius:999px;border:1px solid var(--line);background:transparent;color:var(--text-secondary);cursor:pointer}
.filters button.on{background:var(--text-primary);color:var(--surface-1);border-color:var(--text-primary)}
.chart{position:relative;margin:0 0 14px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--text-secondary);margin-bottom:4px}
.key{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:6px}
.key.s1{background:var(--s1)} .key.s2{background:var(--s2)} .key.s3{background:var(--s3)}
#eq{width:100%;height:auto;display:block}
#eq text{fill:var(--muted);font-size:11px}
#eq .gl{stroke:var(--grid)} #eq .ax{stroke:var(--line)}
#eq .ln{fill:none;stroke-width:2;stroke-linejoin:round}
#eq .end{font-size:11px;font-weight:600;fill:var(--text-primary)}
.tip{position:absolute;pointer-events:none;background:var(--surface-1);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.08);white-space:nowrap}
.tip b{display:block;margin-bottom:2px}
.rules{margin:0;padding-left:18px} .rules li{margin:4px 0}
section.ai h3{font-size:14px;margin:14px 0 6px} section.ai p{margin:6px 0}
code{font-family:ui-monospace,Menlo,monospace;font-size:12px;background:var(--grid);padding:1px 5px;border-radius:4px}
.empty{text-align:center;padding:30px}
.tiles3{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:12px}
@media (max-width:760px){.tiles{grid-template-columns:repeat(2,1fr)} .tiles3{grid-template-columns:1fr}}
"""

JS = r"""
(function(){
  // 신호 필터
  const btns=document.querySelectorAll('.filters button');
  const apply=(b)=>{
    btns.forEach(x=>x.classList.toggle('on',x===b));
    const f=b.dataset.f;
    document.querySelectorAll('#sig tbody tr').forEach(tr=>{
      const st=tr.dataset.state, own=tr.dataset.owned==='1', fr=tr.dataset.fresh==='1';
      tr.hidden=!(f==='all'||(f==='up'&&st==='1')||(f==='down'&&st==='0')||(f==='owned'&&own)||(f==='fresh'&&fr));
    });
  };
  btns.forEach(b=>b.addEventListener('click',()=>apply(b)));
  const first=document.querySelector('.filters button.on'); if(first) apply(first);
  // 백테스트 차트 (로그 눈금, 호버 툴팁)
  const D=window.EQ, svg=document.getElementById('eq');
  if(!D||!svg||!D.length) return;
  const NS='http://www.w3.org/2000/svg', W=900,H=360,L=56,R=128,T=12,B=28;
  const names=window.EQN||['골든크로스 전략','동일비중 그냥 보유','기준 ETF 보유'], cls=['s1','s2','s3'];
  const t=D.map(r=>Date.parse(r[0])), t0=t[0], t1=t[t.length-1];
  let lo=Infinity,hi=-Infinity; D.forEach(r=>r.slice(1).forEach(v=>{if(v>0){lo=Math.min(lo,v);hi=Math.max(hi,v);}}));
  const X=v=>L+(v-t0)/(t1-t0)*(W-L-R), Y=v=>T+(Math.log(hi)-Math.log(v))/(Math.log(hi)-Math.log(lo))*(H-T-B);
  const el=(n,a,txt)=>{const e=document.createElementNS(NS,n);for(const k in a)e.setAttribute(k,a[k]);if(txt!=null)e.textContent=txt;svg.appendChild(e);return e;};
  // y 눈금: 1-2-5
  for(let p=Math.floor(Math.log10(lo));p<=Math.ceil(Math.log10(hi));p++){
    [1,2,5].forEach(m=>{const v=m*Math.pow(10,p); if(v<lo*0.98||v>hi*1.02)return;
      el('line',{x1:L,x2:W-R,y1:Y(v),y2:Y(v),class:'gl'});
      el('text',{x:L-8,y:Y(v)+4,'text-anchor':'end'},'$'+(v>=1000?(v/1000)+'k':v));});
  }
  // x 눈금: 연도
  const y0=new Date(t0).getUTCFullYear(), y1=new Date(t1).getUTCFullYear(), step=(y1-y0)>12?4:2;
  for(let y=Math.ceil(y0/step)*step;y<=y1;y+=step){const v=Date.UTC(y,0,1); if(v<t0)continue;
    el('line',{x1:X(v),x2:X(v),y1:H-B,y2:H-B+4,class:'ax'}); el('text',{x:X(v),y:H-8,'text-anchor':'middle'},y);}
  el('line',{x1:L,x2:W-R,y1:H-B,y2:H-B,class:'ax'});
  // 선 + 끝 라벨
  const ends=[];
  cls.forEach((c,i)=>{let d='';D.forEach((r,k)=>{const v=r[i+1];if(v>0)d+=(d?'L':'M')+X(t[k]).toFixed(1)+' '+Y(v).toFixed(1);});
    el('path',{d,class:'ln',stroke:`var(--${c})`});
    const last=D[D.length-1][i+1]; ends.push({i,y:Y(last),v:last});});
  ends.sort((a,b)=>a.y-b.y); for(let k=1;k<ends.length;k++) if(ends[k].y-ends[k-1].y<26) ends[k].y=ends[k-1].y+26;
  ends.forEach(e=>{el('circle',{cx:W-R,cy:Y(e.v),r:3.5,fill:`var(--${cls[e.i]})`});
    el('text',{x:W-R+10,y:e.y-1,class:'end'},'$'+Math.round(e.v).toLocaleString());
    el('text',{x:W-R+10,y:e.y+12},names[e.i].replace(' 그냥 보유',' 보유'));});
  // 호버
  const cross=el('line',{y1:T,y2:H-B,class:'ax',visibility:'hidden'});
  const dots=cls.map(c=>el('circle',{r:4,fill:`var(--${c})`,stroke:'var(--surface-1)','stroke-width':2,visibility:'hidden'}));
  const tip=document.getElementById('tip');
  const hit=el('rect',{x:L,y:T,width:W-L-R,height:H-T-B,fill:'transparent'});
  hit.addEventListener('mousemove',ev=>{
    const pt=svg.createSVGPoint(); pt.x=ev.clientX; pt.y=ev.clientY; const p=pt.matrixTransform(svg.getScreenCTM().inverse());
    const tv=t0+(p.x-L)/(W-L-R)*(t1-t0); let k=0,best=Infinity; t.forEach((v,j)=>{const d=Math.abs(v-tv);if(d<best){best=d;k=j;}});
    const x=X(t[k]); cross.setAttribute('x1',x);cross.setAttribute('x2',x);cross.setAttribute('visibility','visible');
    let h='<b>'+D[k][0]+'</b>';
    cls.forEach((c,i)=>{const v=D[k][i+1]; if(v>0){dots[i].setAttribute('cx',x);dots[i].setAttribute('cy',Y(v));dots[i].setAttribute('visibility','visible');
      h+=`<div><i class="key ${c}"></i>${names[i]} $${Math.round(v).toLocaleString()}</div>`;}});
    tip.innerHTML=h; tip.hidden=false;
    const box=svg.getBoundingClientRect(), sx=box.width/W;
    let left=x*sx+12; if(left+tip.offsetWidth>box.width) left=x*sx-tip.offsetWidth-12;
    tip.style.left=left+'px'; tip.style.top=(svg.offsetTop+8)+'px';
  });
  hit.addEventListener('mouseleave',()=>{tip.hidden=true;cross.setAttribute('visibility','hidden');dots.forEach(d=>d.setAttribute('visibility','hidden'));});
})();
"""


def build(open_browser=False):
    global _NAMES
    _NAMES = _read_json(NAMES, {})
    snap = _read_json(SNAPSHOT, {})
    ledger = _read_json(LEDGER, {"positions": {}, "last_order": {}})
    if snap:
        live = snap.get("mode") == "LIVE"
        sig_mode = snap.get("signal_only")
        snap["mode_label"] = "추천 모드" if sig_mode else ("실전 모드" if live else "테스트 모드")
        badge = f'<span class="badge {"live" if live else "test"}">{snap["mode_label"]}</span>'
        parts = [f'마지막 실행 {snap.get("time_kst", "")[:16].replace("T", " ")} KST',
                 "시세 " + {"toss": "토스증권", "yfinance": "야후 파이낸스 (신호만 확인)"}.get(snap.get("data"), snap.get("data", ""))]
        if snap.get("market"):
            parts.append(snap["market"])
        meta = E(" · ".join(parts))
        if sig_mode:
            top = (_kpis(snap, ledger) + _recommend(snap, ledger) + _ai_team() + _positions(snap, ledger)
                   + _signals(snap, ledger))
        else:
            top = (_kpis(snap, ledger) + _orders_now(snap) + _account(ledger) + _positions(snap, ledger)
                   + _signals(snap, ledger))
    else:
        badge = '<span class="badge">아직 실행 전</span>'
        meta = "봇을 한 번 실행하면 신호와 주문이 여기에 나와요."
        top = (_account(ledger) + '<section class="empty"><p>아직 봇 실행 기록이 없어요.</p>'
               '<p class="muted">터미널에서 <code>python bot.py --data yfinance</code>를 실행하면 오늘 신호가 채워져요.</p></section>')
    page = f'''<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>골든크로스 봇 대시보드</title><style>{CSS}</style></head>
<body><div class="viz-root"><div class="wrap">
<header><div><h1>골든크로스 봇</h1><div class="meta">{meta}</div></div>{badge}</header>
{top}
{_history()}
{_backtest()}
{_rules()}
<p class="muted small" style="margin-top:16px">만든 시각 {datetime.now():%Y-%m-%d %H:%M} · 이 페이지는 bot.py / backtest.py 실행 때마다 새로 만들어져요. 수익을 보장하지 않아요.</p>
</div></div><script>{JS}</script></body></html>'''
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(page)
    if open_browser and sys.platform == "darwin":
        subprocess.run(["open", OUT], check=False)
    return OUT


if __name__ == "__main__":
    path = build(open_browser=True)
    print(f"대시보드: {path}")
