from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from typing import Any

from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.common import CapabilityExecutionError
from app.services.repositories.mysql_backend import get_engine


PEST_NAME = "稻纵卷叶螟"

# Administrative codes used by the imported regional reports.
REGION_CODES = {
    "安徽": "340000",
    "大足": "500111",
    "鄂州": "420700",
    "福建": "350000",
    "广东": "440000",
    "广州": "440100",
    "赣州": "360700",
    "富阳": "330111",
    "杭州": "330100",
    "湖北": "420000",
    "湖南": "430000",
    "黄埔": "440112",
    "江苏": "320000",
    "江西": "360000",
    "连南": "441826",
    "泉州": "350500",
    "如皋": "320682",
    "上海": "310000",
    "韶关": "440200",
    "常山": "330822",
    "宣州": "341802",
    "溆浦": "431224",
    "尤溪": "350426",
    "浙江": "330000",
    "增城": "440118",
    "中山": "442000",
    "重庆": "500000",
    "江津": "500116",
    "璧山": "500120",
    "丰都": "500230",
    "云南": "530000",
    "贵州": "520000",
    "禄丰": "532302",
    "岳阳": "430600",
    "常熟": "320581",
    "泾县": "341823",
    "奉贤": "310120",
    "福州": "350100",
    "南昌": "360100",
    "阳新": "420222",
    "江阴": "320281",
    "金寨": "341524",
    "黑龙江": "230000",
    "吉林": "220000",
    "内蒙古": "150000",
    "锡林郭勒盟": "152500",
    "呼伦贝尔": "150700",
    "甘肃": "620000",
    "山丹": "620725",
    "河南": "410000",
    "巩义": "410181",
    "芜湖": "340200",
    "山东": "370000",
    "临沂": "371300",
    "陕西": "610000",
}
REGION_PREFIXES = {
    "禄丰": ("云南", "云南省", "楚雄州", "楚雄彝族自治州", "云南省楚雄彝族自治州"),
    "岳阳": ("湖南", "湖南省"),
    "常熟": ("苏州", "苏州市", "江苏苏州", "江苏省苏州市"),
    "泾县": ("安徽", "安徽省", "宣城", "宣城市", "安徽省宣城市"),
    "大足": ("重庆", "重庆市"),
    "江津": ("重庆", "重庆市"),
    "璧山": ("重庆", "重庆市"),
    "丰都": ("重庆", "重庆市"),
    "富阳": ("浙江", "浙江省", "杭州", "杭州市", "浙江杭州", "浙江省杭州市"),
    "常山": ("浙江", "浙江省", "衢州", "衢州市", "浙江省衢州市"),
    "黄埔": ("广州", "广州市", "广东广州", "广东省广州市"),
    "尤溪": ("福建", "福建省", "三明", "三明市", "福建省三明市"),
    "鄂州": ("湖北", "湖北省"),
    "宣州": ("宣城", "宣城市", "安徽宣城", "安徽省宣城市"),
    "溆浦": ("怀化", "怀化市", "湖南怀化", "湖南省怀化市"),
    "如皋": ("南通", "南通市", "江苏南通", "江苏省南通市"),
    "泉州": ("福建", "福建省"),
    "赣州": ("江西", "江西省"),
    "广州": ("广东", "广东省"),
    "增城": ("广州", "广州市", "广东广州", "广东省广州市"),
    "连南": ("清远", "清远市", "广东清远", "广东省清远市"),
    "中山": ("广东", "广东省"),
    "韶关": ("广东", "广东省"),
    "奉贤": ("上海", "上海市"),
    "福州": ("福建", "福建省"),
    "南昌": ("江西", "江西省"),
    "阳新": ("湖北", "湖北省", "黄石市", "湖北省黄石市"),
    "江阴": ("无锡", "无锡市", "江苏省无锡市"),
    "金寨": ("安徽", "安徽省", "六安市", "安徽省六安市"),
    "山丹": ("甘肃", "甘肃省", "张掖市", "甘肃省张掖市"),
    "巩义": ("河南", "河南省", "郑州市", "河南省郑州市"),
    "芜湖": ("安徽", "安徽省"),
    "临沂": ("山东", "山东省"),
    "锡林郭勒盟": ("内蒙古", "内蒙古自治区"),
    "呼伦贝尔": ("内蒙古", "内蒙古自治区"),
}
QUALIFIED_REGION_CODES = {
    prefix + name: REGION_CODES[name]
    for name, prefixes in REGION_PREFIXES.items()
    for prefix in prefixes
}
REGION_NAMES = {code: name for name, code in REGION_CODES.items()}
ADMINISTRATIVE_SUFFIXES = ("瑶族自治县", "自治区", "省", "市", "区", "县")
LOCATION_LIST = """REPLACE(REPLACE(REPLACE(REPLACE(
    REPLACE(REPLACE(rec.location_text, '、', ','), '，', ','), '；', ','),
    ';', ','), ' ', ''), '　', '')"""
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


def normalize_region(region: str) -> tuple[str | None, str]:
    if re.fullmatch(r"[1-9][0-9]{5}", region):
        return region, region
    suffix = next((suffix for suffix in ADMINISTRATIVE_SUFFIXES if region.endswith(suffix)), "")
    name = region.removesuffix(suffix)
    code = (
        REGION_CODES.get(region)
        or QUALIFIED_REGION_CODES.get(region)
        or REGION_CODES.get(name)
        or QUALIFIED_REGION_CODES.get(name)
    )
    return code, name


def date_filter(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CapabilityExecutionError(code="invalid_input", message="发布日期须为有效的 YYYY-MM-DD 日期") from exc


def query_reports(input: dict[str, Any]) -> dict[str, Any]:
    region = re.sub(r"\s+", "", input.get("region_text") or "")
    start = date_filter(input.get("publication_start"))
    end = date_filter(input.get("publication_end"))
    if start and end and start > end:
        raise CapabilityExecutionError(code="invalid_input", message="发布日期起点应早于或等于终点")
    category = input.get("information_type")
    limit = input.get("limit", 10)
    filters = [VERIFIED_RECORD]
    params: dict[str, Any] = {"pest_name": PEST_NAME, "limit": limit + 1}
    region_code = None
    match_basis = "all_regions"
    if region:
        region_code, name = normalize_region(region)
        if region_code:
            match_basis = "region_code"
            if region_code.endswith("0000"):
                condition = "rr.region_code LIKE :region_code"
                params["region_code"] = region_code[:2] + "%"
            elif region_code.endswith("00"):
                condition = "rr.region_code LIKE :region_code"
                params["region_code"] = region_code[:4] + "%"
            else:
                condition = "rr.region_code = :region_code"
                params["region_code"] = region_code
            filters.append(f"""
                EXISTS (SELECT 1 FROM pest_record_regions rr
                        WHERE rr.record_id = rec.record_id AND {condition})
            """)
        else:
            match_basis = "reported_place_name"
            aliases = {region, name}
            if name == region:
                aliases.update(name + suffix for suffix in ADMINISTRATIVE_SUFFIXES)
            place_filters = []
            for index, alias in enumerate(sorted(aliases)):
                param = f"place_{index}"
                params[param] = alias
                place_filters.append(f"FIND_IN_SET(:{param}, {LOCATION_LIST}) > 0")
            filters.append("(" + " OR ".join(place_filters) + ")")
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
                    "name": REGION_NAMES.get(code),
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
            "region_text": region or None,
            "region_code": region_code,
            "region_match_basis": match_basis,
            "date_basis": "publication",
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
