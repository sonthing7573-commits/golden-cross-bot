"""
토스증권 Open API 최소 클라이언트 (공식 OpenAPI 명세 기준).

- 인증: OAuth2 client credentials. 토큰은 클라이언트당 1개만 유효하고 재발급하면 이전 토큰이
  바로 무효가 되므로, 만료 전까지 .token_cache.json 에 저장해 다시 씀.
- 429(호출 한도 초과)·5xx 는 잠깐 쉬었다가 재시도.
- 주문(POST /api/v1/orders)은 재시도하지 않음. 중복 주문 방지는 clientOrderId(멱등성 키)로 처리.
"""
import json
import os
import stat
import time

import requests

TOKEN_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".token_cache.json")


class TossAPIError(Exception):
    def __init__(self, status, code, message, data=None, request_id=None):
        super().__init__(f"[{status}] {code}: {message}")
        self.status, self.code, self.message, self.data, self.request_id = status, code, message, data, request_id


class TossClient:
    def __init__(self, client_id, client_secret, base_url="https://openapi.tossinvest.com",
                 account_seq=None, timeout=15):
        if not client_id or not client_secret:
            raise ValueError("TOSS_CLIENT_ID / TOSS_CLIENT_SECRET 이 .env 에 없어요.")
        self.client_id = client_id
        self.client_secret = client_secret
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self._token = None
        self._token_exp = 0
        self.account_seq = account_seq

    # ── 인증 ──
    def _load_cached_token(self):
        try:
            with open(TOKEN_CACHE) as f:
                d = json.load(f)
            if d.get("client_id") == self.client_id and d["exp"] - 60 > time.time():
                self._token, self._token_exp = d["token"], d["exp"]
                return True
        except (OSError, ValueError, KeyError):
            pass
        return False

    def _issue_token(self):
        r = self.session.post(f"{self.base}/oauth2/token", timeout=self.timeout, data={
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        })
        if r.status_code != 200:
            self._raise(r)
        d = r.json()
        self._token = d["access_token"]
        self._token_exp = time.time() + int(d["expires_in"])
        with open(TOKEN_CACHE, "w") as f:
            json.dump({"client_id": self.client_id, "token": self._token, "exp": self._token_exp}, f)
        os.chmod(TOKEN_CACHE, stat.S_IRUSR | stat.S_IWUSR)   # 본인만 읽기/쓰기

    def _auth_header(self):
        if not self._token or self._token_exp - 60 < time.time():
            if not self._load_cached_token():
                self._issue_token()
        return {"Authorization": f"Bearer {self._token}"}

    # ── 공통 요청 ──
    @staticmethod
    def _raise(r):
        """토스 에러 응답 → TossAPIError. 두 가지 형식을 모두 처리:
        - 일반 API: {"error": {"code", "message", "data", "requestId"}}
        - OAuth2 토큰 발급: {"error": "invalid_client", "error_description": "..."}"""
        try:
            body = r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        e = body.get("error")
        rid = r.headers.get("X-Request-Id")
        if isinstance(e, dict):
            raise TossAPIError(r.status_code, e.get("code", "unknown"), e.get("message", ""),
                               e.get("data"), e.get("requestId") or rid)
        code = e if isinstance(e, str) else "unknown"
        msg = body.get("error_description") or body.get("message") or ""
        raise TossAPIError(r.status_code, code, msg, None, rid)

    def _request(self, method, path, params=None, json_body=None, account=False, retry=True):
        headers = self._auth_header()
        if account:
            if self.account_seq is None:
                self.account_seq = self.get_default_account_seq()
            headers["X-Tossinvest-Account"] = str(self.account_seq)
        attempts = 4 if retry else 1
        for i in range(attempts):
            r = self.session.request(method, f"{self.base}{path}", params=params, json=json_body,
                                     headers=headers, timeout=self.timeout)
            if r.status_code == 401 and i == 0:
                self._issue_token()
                headers.update(self._auth_header())
                continue
            if retry and (r.status_code == 429 or r.status_code >= 500) and i < attempts - 1:
                wait = r.headers.get("Retry-After") or r.headers.get("X-RateLimit-Reset")
                try:
                    wait = min(float(wait), 30)
                except (TypeError, ValueError):
                    wait = 2 ** i
                time.sleep(max(wait, 1))
                continue
            if r.status_code >= 400:
                self._raise(r)
            return r.json().get("result")
        self._raise(r)

    # ── 계좌 ──
    def get_accounts(self):
        return self._request("GET", "/api/v1/accounts")

    def get_default_account_seq(self):
        accts = self.get_accounts() or []
        brokerage = [a for a in accts if a.get("accountType") == "BROKERAGE"]
        if not brokerage:
            raise RuntimeError("종합매매(BROKERAGE) 계좌를 찾지 못했어요.")
        if len(brokerage) > 1:
            raise RuntimeError("계좌가 여러 개예요. .env 에 TOSS_ACCOUNT_SEQ 를 지정하세요: "
                               + ", ".join(str(a["accountSeq"]) for a in brokerage))
        return brokerage[0]["accountSeq"]

    def get_holdings(self):
        return self._request("GET", "/api/v1/holdings", account=True)

    def get_buying_power_usd(self):
        r = self._request("GET", "/api/v1/buying-power", params={"currency": "USD"}, account=True)
        return float(r["cashBuyingPower"])

    def get_open_orders(self):
        r = self._request("GET", "/api/v1/orders", params={"status": "OPEN"}, account=True)
        if isinstance(r, dict):
            return r.get("orders") or r.get("items") or []
        return r or []

    # ── 시세 ──
    def get_daily_candles(self, symbol, total=400):
        """최신순으로 받아서 날짜 오름차순 리스트로 반환 (수정주가)."""
        out, before = [], None
        while len(out) < total:
            params = {"symbol": symbol, "interval": "1d", "count": min(200, total - len(out)),
                      "adjusted": "true"}
            if before:
                params["before"] = before
            r = self._request("GET", "/api/v1/candles", params=params)
            out.extend(r.get("candles") or [])
            before = r.get("nextBefore")
            if not before:
                break
        out.sort(key=lambda x: x["timestamp"])
        return out

    def get_stock_names(self, symbols):
        """종목 한글 이름 {symbol: 이름}. 200개씩 나눠서 조회."""
        out = {}
        symbols = list(symbols)
        for i in range(0, len(symbols), 200):
            chunk = symbols[i:i + 200]
            res = self._request("GET", "/api/v1/stocks", params={"symbols": ",".join(chunk)}) or []
            for it in res:
                if it.get("symbol") and (it.get("name") or it.get("englishName")):
                    out[it["symbol"]] = it.get("name") or it.get("englishName")
            time.sleep(0.3)
        return out

    def get_us_market_calendar(self):
        return self._request("GET", "/api/v1/market-calendar/US")

    # ── 주문 (재시도 없음) ──
    def buy_amount_usd(self, symbol, amount_usd, client_order_id):
        body = {"symbol": symbol, "side": "BUY", "orderType": "MARKET",
                "orderAmount": f"{amount_usd:.2f}", "clientOrderId": client_order_id}
        return self._request("POST", "/api/v1/orders", json_body=body, account=True, retry=False)

    def sell_quantity_market(self, symbol, quantity: str, client_order_id):
        body = {"symbol": symbol, "side": "SELL", "orderType": "MARKET",
                "quantity": quantity, "clientOrderId": client_order_id}
        return self._request("POST", "/api/v1/orders", json_body=body, account=True, retry=False)
