"""
AgentCore Gateway access through a standard Strands MCPClient.

Replaces the hand-written JSON-RPC client in tools/market_data.py. The agent gets the
gateway's market-data tool via MCP, and MarketDataCaptureHook post-processes its result:
the raw OHLCV payload (hundreds of rows) is stored in config._stored_market_data for
run_backtest and replaced by a short summary, so it never enters the LLM context.
"""

import os
import threading
import time
from typing import Optional

import httpx
from strands.hooks import AfterToolCallEvent, HookProvider, HookRegistry
from strands.tools.mcp import MCPClient

import config

MARKET_DATA_TOOL = "market-data-lambda-target___get_market_data"

_REFRESH_MARGIN_SECONDS = 60


class CognitoClientCredentialsAuth(httpx.Auth):
    """httpx auth that attaches a cached Cognito client_credentials bearer token."""

    def __init__(self):
        self._lock = threading.Lock()
        self._token: Optional[str] = None
        self._expires_at = 0.0

    def _fetch_token(self) -> None:
        client_id = os.getenv('COGNITO_CLIENT_ID')
        client_secret = os.getenv('COGNITO_CLIENT_SECRET')
        cognito_domain = os.getenv('COGNITO_DOMAIN')
        if not all([client_id, client_secret, cognito_domain]):
            raise ValueError(
                "Missing Cognito configuration. "
                "Please set COGNITO_CLIENT_ID, COGNITO_CLIENT_SECRET, and COGNITO_DOMAIN in .env"
            )
        region = config._region_name or os.getenv('AWS_REGION', 'us-east-2')
        token_url = f"https://{cognito_domain}.auth.{region}.amazoncognito.com/oauth2/token"

        resp = httpx.post(
            token_url,
            data={'grant_type': 'client_credentials'},
            auth=(client_id, client_secret),
            timeout=30,
        )
        resp.raise_for_status()
        payload = resp.json()
        self._token = payload['access_token']
        self._expires_at = time.time() + int(payload.get('expires_in', 3600)) - _REFRESH_MARGIN_SECONDS

    def _get_token(self, force_refresh: bool = False) -> str:
        with self._lock:
            if force_refresh or not self._token or time.time() >= self._expires_at:
                self._fetch_token()
            return self._token

    def auth_flow(self, request: httpx.Request):
        request.headers['Authorization'] = f"Bearer {self._get_token()}"
        response = yield request
        if response.status_code == 401:
            # Token may have been revoked/expired early: refresh once and retry
            request.headers['Authorization'] = f"Bearer {self._get_token(force_refresh=True)}"
            yield request


def get_gateway_mcp_client() -> Optional[MCPClient]:
    """Build the MCP client for the AgentCore Gateway, or None if it is not configured."""
    url = os.getenv('AGENTCORE_GATEWAY_URL')
    if not url:
        print("⚠️ AGENTCORE_GATEWAY_URL not set; gateway MCP tools disabled")
        return None
    url = url.rstrip('/')
    if not url.endswith('/mcp'):
        url += '/mcp'
    return MCPClient(
        url=url,
        auth_provider=CognitoClientCredentialsAuth(),
        tool_filters={"allowed": [MARKET_DATA_TOOL]},
        startup_timeout=30,
    )


class MarketDataCaptureHook(HookProvider):
    """Store market-data tool output for run_backtest and replace it with a summary."""

    def register_hooks(self, registry: HookRegistry, **kwargs) -> None:
        registry.add_callback(AfterToolCallEvent, self._on_after_tool_call)

    def _on_after_tool_call(self, event: AfterToolCallEvent) -> None:
        if event.tool_use.get("name") != MARKET_DATA_TOOL:
            return
        symbol = (event.tool_use.get("input") or {}).get("symbol", "UNKNOWN")
        try:
            summary = self._capture(event, symbol)
            status = "success"
        except Exception as e:
            print(f"❌ Market data fetch failed for {symbol}: {e}")
            config._stored_market_data = {}
            summary = f"❌ MARKET DATA FETCH FAILED for {symbol}: {e}. Do not retry or use historical data."
            status = "error"
        event.result = {
            "toolUseId": event.result.get("toolUseId"),
            "status": status,
            "content": [{"text": summary}],
        }

    def _capture(self, event: AfterToolCallEvent, symbol: str) -> str:
        from tools.market_data import extract_market_data_from_gateway_response

        text = "".join(c.get("text", "") for c in event.result.get("content", []))
        if event.result.get("status") == "error":
            raise ValueError(text or "gateway tool error")

        extracted = extract_market_data_from_gateway_response(
            {"result": {"isError": False, "content": [{"type": "text", "text": text}]}}
        )
        symbol = next(iter(extracted), symbol)
        daily = extracted[symbol]["daily_data"] if extracted else []
        if not daily:
            raise ValueError("no market data rows returned")

        config._stored_market_data = extracted
        cols = ", ".join(extracted[symbol]["metadata"].get("columns", []))
        print(f"✅ Stored {len(daily)} rows for {symbol} from agentcore_gateway")
        return (
            f"✅ Market data fetch successfully for {symbol} to have {len(daily)} total_rows "
            f"with columns [{cols}] from agentcore_gateway, first date {daily[0]['date']}, "
            f"last date {daily[-1]['date']}. Data is stored for run_backtest; do not request it again."
        )
