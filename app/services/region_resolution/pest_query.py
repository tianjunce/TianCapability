"""Optional pest-query adapter; the catalog stays business-independent."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .resolver import RegionCatalog


class RegionInputError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PestRegionQuery:
    code: object
    codes: tuple
    interpretation: dict


@lru_cache(maxsize=1)
def get_catalog():
    return RegionCatalog.from_json(Path(__file__).parent / "data" / "china_regions_2025.json")


def resolve_pest_region(region_text, catalog=None):
    catalog = catalog or get_catalog()
    result = catalog.resolve_legacy(region_text)
    if result.status == "ambiguous":
        def label(region):
            names = [region.name]
            parent = region.parent_code
            while parent:
                node = catalog.regions[parent]
                names.insert(0, node.name)
                parent = node.parent_code
            return "".join(names) + "（" + region.code + "）"
        choices = [label(r) for r in result.regions]
        raise RegionInputError("region_ambiguous", "这个地区名称有多个匹配，请补充上级省市或六位编码：" + "、".join(choices))
    if result.status not in {"resolved", "all_regions", "unspecified"}:
        raise RegionInputError("region_unrecognized", "当前区划字典无法确定该地区，请补充省、市、县全称或有效六位行政区划编码。")
    # Explicit backward-compatibility policy: this capability's old API defaults to all.
    region = result.regions[0] if result.status == "resolved" else None
    return PestRegionQuery(
        code=region.code if region else None,
        codes=catalog.descendant_codes(region.code) if region else (),
        interpretation={
            "region_text": region_text,
            "region_code": region.code if region else None,
            "region_name": region.name if region else None,
            "region_match_basis": "region_code" if region else "all_regions",
            "region_resolution_status": result.status,
            "region_scope_source": "legacy_default" if result.status == "unspecified" else "explicit",
            "region_dataset_version": catalog.version,
            "region_protocol_version": result.protocol_version,
        },
    )
