from __future__ import annotations

import asyncio
from typing import Any

from app.capabilities.web_search.web_client import call_web_tool
from app.schemas.common import CapabilityExecutionError
from app.services.progress_writer import ProgressWriter


async def handle(input: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    action = input["action"]
    items = input["items"]
    writer = ProgressWriter.from_context(context)

    async def execute(index: int, item: dict[str, Any]) -> dict[str, Any]:
        step_id = f"web_{action}_{index}"
        label = f"{'搜索' if action == 'search' else '读取网页'} {index + 1}"
        writer.running(step_id, label)
        entry = {"index": index, "input": item}
        try:
            data = await asyncio.to_thread(call_web_tool, action, item)
        except CapabilityExecutionError as exc:
            error = {"code": exc.code, "message": exc.message}
            if hasattr(exc, "upstream_body"):
                error["upstream_body"] = exc.upstream_body
                error["http_status"] = exc.http_status
            writer.error(step_id, label)
            return {**entry, "status": "error", "error": error}
        writer.success(step_id, label)
        return {**entry, "status": "success", "data": data}

    results = await asyncio.gather(*(execute(index, item) for index, item in enumerate(items)))
    success_count = sum(entry["status"] == "success" for entry in results)
    failure_count = len(items) - success_count
    control_results = []
    for entry in results:
        facts = {key: entry[key] for key in ("index", "input", "status")}
        if entry["status"] == "error":
            facts["error"] = entry["error"]
        elif action == "search":
            facts["results"] = [
                {key: hit[key] for key in ("title", "url", "summary", "date") if key in hit}
                for hit in entry["data"]["results"]
            ]
        else:
            facts["title"] = entry["data"]["title"]
        control_results.append(facts)
    return {
        "action": action,
        "batch": True,
        "item_count": len(items),
        "success_count": success_count,
        "failure_count": failure_count,
        "results": results,
        "control_results": control_results,
        "summary": f"网页{'搜索' if action == 'search' else '读取'}完成：共 {len(items)} 项，成功 {success_count} 项，失败 {failure_count} 项。",
    }
