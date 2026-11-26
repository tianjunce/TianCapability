from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.common import CapabilityExecutionError
from app.services.region_resolution.pest_query import get_catalog, resolve_pest_region, RegionInputError
from app.services.repositories.mysql_backend import get_engine


PEST_NAME = "稻纵卷叶螟"

REPORT_JOINS = """
FROM pest_records rec
JOIN pest_extraction_runs run ON run.extraction_run_id = rec.extraction_run_id
JOIN pest_parse_runs parsed ON parsed.parse_run_id = run.parse_run_id
JOIN pest_asset_versions version ON version.asset_version_id = parsed.asset_version_id
JOIN pest_assets asset ON asset.asset_id = version.asset_id
JOIN pest_reports report ON report.report_id = asset.report_id
"""
VERIFIED_RECORD = """
rec.pest_name = :pest_name
AND rec.scope = 'leaffolder_only'
AND rec.needs_review = 0
AND rec.quote_validation = 'passed'
AND rec.information_type IN ('observation', 'forecast', 'control_advice')
AND run.status IN ('complete', 'needs_review')
"""
LEGACY_EXTRACTION = """
NOT EXISTS (
    SELECT 1
    FROM pest_extraction_runs newer
    JOIN pest_parse_runs newer_parse ON newer_parse.parse_run_id = newer.parse_run_id
    WHERE newer_parse.asset_version_id = parsed.asset_version_id
      AND newer.status IN ('complete', 'needs_review')
      AND (
          COALESCE(newer.finished_at, newer.started_at) > COALESCE(run.finished_at, run.started_at)
          OR (
              COALESCE(newer.finished_at, newer.started_at) = COALESCE(run.finished_at, run.started_at)
              AND newer.extraction_run_id > run.extraction_run_id
          )
      )
)
"""
FACTS = text("""
    SELECT record_id, metric_text, value_text, qualifier_text
    FROM pest_facts WHERE record_id IN :record_ids
    ORDER BY record_id, ordinal, fact_id
""").bindparams(bindparam("record_ids", expanding=True))
RECORD_REGIONS = text("""
    SELECT record_id, region_code
    FROM pest_record_regions WHERE record_id IN :record_ids
    ORDER BY record_id, region_code
""").bindparams(bindparam("record_ids", expanding=True))
EVIDENCE = text("""
    SELECT record_id, `quote`, locator
    FROM pest_evidence WHERE record_id IN :record_ids
    ORDER BY record_id, evidence_id
""").bindparams(bindparam("record_ids", expanding=True))


def date_filter(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CapabilityExecutionError(code="invalid_input", message="发布日期须为有效的 YYYY-MM-DD 日期") from exc


def query_reports(input: dict[str, Any]) -> dict[str, Any]:
    try:
        region_query = resolve_pest_region(input.get("region_text"))
    except RegionInputError as exc:
        raise CapabilityExecutionError(code=exc.code, message=str(exc)) from exc
    start = date_filter(input.get("publication_start"))
    end = date_filter(input.get("publication_end"))
    if start and end and start > end:
        raise CapabilityExecutionError(code="invalid_input", message="发布日期起点应早于或等于终点")
    category = input.get("information_type")
    limit = input.get("limit", 10)
    filters = [VERIFIED_RECORD]
    params: dict[str, Any] = {"pest_name": PEST_NAME, "limit": limit + 1}
    if region_query.code:
        filters.append("""
            EXISTS (SELECT 1 FROM pest_record_regions rr
                    WHERE rr.record_id = rec.record_id AND rr.region_code IN :region_codes)
        """)
        params["region_codes"] = list(region_query.codes)
    if start is not None:
        filters.append("report.publication_date >= :publication_start")
        params["publication_start"] = start
    if end is not None:
        filters.append("report.publication_date <= :publication_end")
        params["publication_end"] = end
    if category:
        filters.append("rec.information_type = :information_type")
        params["information_type"] = category

    with get_engine().connect() as connection:
        joins = REPORT_JOINS
        if inspect(connection).has_table("pest_report_current"):
            joins += " LEFT JOIN pest_report_current current_version ON current_version.report_id = report.report_id "
            filters.append(
                "(current_version.extraction_run_id = run.extraction_run_id "
                "OR (current_version.report_id IS NULL AND " + LEGACY_EXTRACTION + "))"
            )
        else:
            filters.append(LEGACY_EXTRACTION)
        statement = text("""
            SELECT rec.record_id, rec.information_type, rec.location_text, rec.time_text,
                   rec.generation_text, rec.summary, report.report_id, report.title,
                   report.publisher_text, report.publication_date, report.original_url
            """ + joins + " WHERE " + " AND ".join(filters) + """
            ORDER BY report.publication_date DESC, report.report_id, rec.ordinal, rec.record_id
            LIMIT :limit
        """)
        if region_query.code:
            statement = statement.bindparams(bindparam("region_codes", expanding=True))
        rows = connection.execute(statement, params).mappings().all()
        selected = rows[:limit]
        records = {}
        references = {}
        for row in selected:
            report = {
                "report_id": row["report_id"],
                "title": row["title"],
                "publisher": row["publisher_text"],
                "publication_date": row["publication_date"].isoformat() if row["publication_date"] else None,
                "url": row["original_url"],
            }
            records[row["record_id"]] = {
                "record_id": row["record_id"],
                "information_type": row["information_type"],
                "location_text": row["location_text"],
                "covered_regions": [],
                "time_text": row["time_text"],
                "generation_text": row["generation_text"],
                "summary": row["summary"],
                "report": report,
                "facts": [],
                "evidence": [],
            }
            references[report["report_id"]] = {"title": report["title"], "url": report["url"]}
        if records:
            ids = {"record_ids": list(records)}
            for row in connection.execute(RECORD_REGIONS, ids).mappings():
                code = row["region_code"]
                records[row["record_id"]]["covered_regions"].append({
                    "code": code,
                    "name": get_catalog().regions[code].name if code in get_catalog().regions else None,
                })
            for row in connection.execute(FACTS, ids).mappings():
                records[row["record_id"]]["facts"].append({
                    "metric": row["metric_text"],
                    "value": row["value_text"],
                    "qualifier": row["qualifier_text"],
                })
            for row in connection.execute(EVIDENCE, ids).mappings():
                locator = row["locator"]
                records[row["record_id"]]["evidence"].append({
                    "quote": row["quote"],
                    "locator": json.loads(locator) if isinstance(locator, str) else locator,
                })

    result = f"查到 {len(records)} 条已收录虫情记录" if records else "当前收录资料中未找到符合条件的虫情记录"
    return {
        "result": result,
        "records": list(records.values()),
        "reference_list": list(references.values()),
        "query_interpretation": {
            **region_query.interpretation,
            "date_basis": "publication",
            "result_scope": "latest_records",
            "record_limit": limit,
            "covered_region_names_complete": all(
                region["name"] is not None
                for record in records.values() for region in record["covered_regions"]
            ),
            "publication_start": input.get("publication_start"),
            "publication_end": input.get("publication_end"),
            "information_type": category,
        },
        "has_more": len(rows) > limit,
    }


async def handle(input: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    request_id = json.dumps(context.get("request_id"), ensure_ascii=False)
    print(
        f"[query_pest_reports] request_id={request_id} params={json.dumps(input, ensure_ascii=False)}",
        flush=True,
    )
    try:
        result = await asyncio.to_thread(query_reports, input)
    except SQLAlchemyError as exc:
        raise CapabilityExecutionError(
            code="pest_reports_query_failed",
            message="暂时无法访问虫情报告数据库",
        ) from exc
    print(
        f"[query_pest_reports] request_id={request_id} final_result={json.dumps(result, ensure_ascii=False)}",
        flush=True,
    )
    return result
