from __future__ import annotations

from typing import Any

import requests

from app.schemas.common import CapabilityExecutionError
from app.services.env_config import get_config_value


def call_web_tool(action: str, item: dict[str, Any]) -> dict[str, Any]:
    """One upstream call; leave search syntax, options and response content intact."""
    api_key = get_config_value("DEEPSEEK_API_KEY")
    if not api_key:
        raise CapabilityExecutionError(code="missing_configuration", message="DEEPSEEK_API_KEY is not configured")
    base_url = get_config_value("DEEPSEEK_SEARCH_BASE_URL", "https://api.deepseek.com").rstrip("/")
    endpoint = f"{base_url}/v1/tools/{action}"
    try:
        response = requests.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=item,
            timeout=60,
        )
    except requests.RequestException as exc:
        raise CapabilityExecutionError(code="upstream_request_error", message=str(exc)) from exc

    try:
        body = response.json()
    except ValueError as exc:
        raise CapabilityExecutionError(
            code="upstream_invalid_json", message=f"DeepSeek returned non-JSON data (HTTP {response.status_code})"
        ) from exc
    if not response.ok:
        error = CapabilityExecutionError(code=f"upstream_http_{response.status_code}", message=f"DeepSeek HTTP {response.status_code}")
        error.upstream_body = body
        error.http_status = response.status_code
        raise error
    return body
