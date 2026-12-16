"""
Market Data Parser
Parses AgentCore Gateway market data responses for Backtrader.
The Gateway MCP client itself lives in tools/gateway_mcp.py
"""

import json
from datetime import datetime
from typing import Dict, Any


def extract_market_data_from_gateway_response(gateway_response: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract and transform market data from AgentCore Gateway JSON-RPC response.
    sample: {"jsonrpc":"2.0","id":1,"result":{"isError":false,"content":[{"type":"text","text":"{\"statusCode\":200,\"body\":\"{\\\"success\\\": true, \\\"metadata\\\": {\\\"symbol\\\": \\\"AMZN\\\", \\\"total_rows\\\": 100, \\\"columns\\\": [\\\"date\\\", \\\"symbol\\\", \\\"open_price\\\", \\\"high_price\\\", \\\"low_price\\\", \\\"close_price\\\", \\\"volume\\\", \\\"adj_close\\\"]}, \\\"data\\\": [{\\\"date\\\": \\\"2000-01-03\\\", \\\"symbol\\\": \\\"AMZN\\\", \\\"open_price\\\": 4.074999809265137, \\\"high_price\\\": 4.478125095367432, \\\"low_price\\\": 3.9523439407348633, \\\"close_price\\\": 4.46875, \\\"volume\\\": 322352000, \\\"adj_close\\\": 4.46875}, {\\\"date\\\": \\\"2000-01-04\\\", \\\"symbol\\\": \\\"AMZN\\\", \\\"open_price\\\": 4.268750190734863, \\\"high_price\\\": 4.574999809265137, \\\"low_price\\\": 4.087500095367432, \\\"close_price\\\": 4.096875190734863, \\\"volume\\\": 349748000, \\\"adj_close\\\": 4.096875190734863}, {\\\"date\\\": \\\"2025-06-03\\\", \\\"symbol\\\": \\\"AMZN\\\", \\\"open_price\\\": 207.11000061035156, \\\"high_price\\\": 208.9499969482422, \\\"low_price\\\": 205.02999877929688, \\\"close_price\\\": 205.7100067138672, \\\"volume\\\": 33139100, \\\"adj_close\\\": 205.7100067138672}, {\\\"date\\\": \\\"2025-06-04\\\", \\\"symbol\\\": \\\"AMZN\\\", \\\"open_price\\\": 206.5500030517578, \\\"high_price\\\": 208.17999267578125, \\\"low_price\\\": 205.17999267578125, \\\"close_price\\\": 207.22999572753906, \\\"volume\\\": 29866400, \\\"adj_close\\\": 207.22999572753906}]}\",\"headers\":{\"Content-Type\":\"application/json\"}}"}]}}

    Handles the hierarchy: result -> content -> text -> body -> data
    Transforms field names for Backtrader compatibility:
    - open_price -> open
    - high_price -> high
    - low_price -> low
    - close_price -> close
    - adj_close -> adj_close (kept as is)
    - volume -> volume (kept as is)

    Args:
        gateway_response: Raw JSON-RPC response from AgentCore Gateway

    Returns:
        Structured market data ready for Backtrader
    """
    try:
        # print("🔍 Extracting market data from gateway response...")

        # Navigate through JSON-RPC hierarchy: result -> content -> text
        result = gateway_response.get('result', {})
        content = result.get('content', [])

        # Gateway reports target-side failures (e.g. Lambda access denied) as
        # isError=true with a plain-text message — surface it instead of
        # trying to parse it as market data.
        if result.get('isError'):
            gw_msg = content[0].get('text', 'unknown gateway error') if content else 'unknown gateway error'
            raise ValueError(f"Gateway target error: {gw_msg}")

        if not content or not isinstance(content, list):
            raise ValueError("No content found in gateway response")

        # Extract text from first content item
        text_content = content[0].get('text', '')
        if not text_content:
            raise ValueError("No text content found in gateway response")

        # Parse the nested JSON in text content
        nested_data = json.loads(text_content)

        # Extract body from statusCode response
        body_str = nested_data.get('body', '')
        if not body_str:
            raise ValueError("No body found in nested response")

        # Parse the body JSON
        body_data = json.loads(body_str)

        # Verify success and extract data
        if not body_data.get('success', False):
            raise ValueError("Gateway response indicates failure")

        raw_data = body_data.get('data', [])
        metadata = body_data.get('metadata', {})

        if not raw_data:
            raise ValueError("No market data found in response")

        print(f"📊 Found {len(raw_data)} data points for {metadata.get('symbol', 'UNKNOWN')}")

        # Transform data for Backtrader compatibility
        transformed_data = []
        for item in raw_data:
            transformed_item = {
                'date': item.get('date'),
                'symbol': item.get('symbol'),
                'open': float(item.get('open_price', 0)),
                'high': float(item.get('high_price', 0)),
                'low': float(item.get('low_price', 0)),
                'close': float(item.get('close_price', 0)),
                'volume': int(item.get('volume', 0)),
                'adj_close': float(item.get('adj_close', 0))
            }
            transformed_data.append(transformed_item)

        # Structure as symbol -> daily data mapping
        symbol = metadata.get('symbol', 'UNKNOWN')
        result_data = {
            symbol: {
                'daily_data': transformed_data,
                'metadata': {
                    'symbol': symbol,
                    'total_rows': metadata.get('total_rows', len(transformed_data)),
                    'columns': metadata.get('columns', []),
                    'source': 'agentcore_gateway',
                    'timestamp': datetime.now().isoformat()
                }
            }
        }

        # print(f"✅ Successfully extracted and transformed {len(transformed_data)} data points")
        return result_data

    except Exception as e:
        print(f"❌ Error extracting market data from gateway response: {e}")
        # Propagate: callers must not treat an empty/invalid response as data
        raise
