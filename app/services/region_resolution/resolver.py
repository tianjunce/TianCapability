from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Tuple


ALL_TERMS = frozenset({"全国", "全国各地", "全国范围", "所有地区", "全部地区", "不限地区", "中国"})
SUFFIXES = ("特别行政区", "自治区", "自治州", "自治县", "省", "市", "区", "县", "盟", "旗")


def normalized(value: str) -> str:
    return re.sub(r"\s+", "", value)


@dataclass(frozen=True)
class Region:
    code: str
    name: str
    level: str
    parent_code: Optional[str] = None
    aliases: Tuple[str, ...] = ()


@dataclass(frozen=True)
class RegionRequest:
    # all / named / unspecified; no implicit reuse of a prior turn.
    scope: str = "unspecified"
    text: Optional[str] = None
    code: Optional[str] = None
    parent_code: Optional[str] = None


@dataclass(frozen=True)
class Resolution:
    status: str
    dataset_version: str
    regions: Tuple[Region, ...] = ()
    reason: str = ""
    protocol_version: str = "1"

    def to_dict(self) -> dict:
        return asdict(self)


class RegionCatalog:
    """Immutable snapshot. Unknown names never become an unrestricted query."""

    def __init__(self, regions, *, version: str, source: str):
        if not version or not source:
            raise ValueError("dataset version and source are required")
        self.version, self.source = version, source
        self.regions = {}
        for region in regions:
            if not re.fullmatch(r"[1-9][0-9]{5}", region.code):
                raise ValueError("invalid administrative code")
            if region.code in self.regions or region.level not in {"province", "city", "county"}:
                raise ValueError("duplicate code or invalid level")
            if not region.name or region.name != normalized(region.name):
                raise ValueError("invalid region name")
            if any(not alias or not normalized(alias) for alias in region.aliases):
                raise ValueError("empty alias")
            self.regions[region.code] = region
        ranks = {"province": 0, "city": 1, "county": 2}
        for region in self.regions.values():
            parent = self.regions.get(region.parent_code)
            if region.level == "province":
                if region.parent_code is not None:
                    raise ValueError("province must be a root")
            elif parent is None or ranks[parent.level] >= ranks[region.level]:
                raise ValueError("missing parent or invalid hierarchy")
        self._names = {code: self._aliases(region) for code, region in self.regions.items()}
        # Build qualified paths from actual ancestry, including skipped intermediate levels.
        self._paths = {}
        for region in sorted(self.regions.values(), key=lambda r: ranks[r.level]):
            paths = set(self._names[region.code])
            parent_code = region.parent_code
            while parent_code:
                for prefix in self._paths[parent_code]:
                    paths.update(prefix + name for name in self._names[region.code])
                parent_code = self.regions[parent_code].parent_code
            self._paths[region.code] = frozenset(paths)

    @classmethod
    def from_json(cls, path: Path) -> RegionCatalog:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("schema_version") != 1:
            raise ValueError("unsupported dataset schema")
        return cls(
            [Region(**{**row, "aliases": tuple(row.get("aliases", ()))}) for row in data["regions"]],
            version=data["version"], source=data["source"],
        )

    @staticmethod
    def _aliases(region: Region) -> frozenset:
        values = {region.name, *(normalized(a) for a in region.aliases)}
        # Ethnic autonomous names require curated aliases; avoid destructive stripping.
        if not any(marker in region.name for marker in ("自治", "特别行政")):
            for suffix in SUFFIXES:
                if region.name.endswith(suffix) and len(region.name) > len(suffix):
                    values.add(region.name[:-len(suffix)])
                    break
        return frozenset(values)

    def is_within(self, code: str, ancestor_code: str) -> bool:
        """Membership through stored parent links, never numeric prefix guessing."""
        if code not in self.regions or ancestor_code not in self.regions:
            return False
        current = code
        while current:
            if current == ancestor_code:
                return True
            current = self.regions[current].parent_code
        return False

    def descendant_codes(self, code: str) -> tuple:
        if code not in self.regions:
            raise ValueError("unknown administrative code")
        return tuple(sorted(c for c in self.regions if self.is_within(c, code)))

    def resolve(self, request: RegionRequest) -> Resolution:
        def result(status, regions=(), reason=""):
            return Resolution(status, self.version, tuple(regions), reason)

        if request.scope not in {"all", "named", "unspecified"}:
            return result("invalid_input", reason="unsupported scope")
        text = normalized(request.text or "")
        code = request.code
        if request.scope == "all":
            if code or request.parent_code or (text and text not in ALL_TERMS):
                return result("invalid_input", reason="all scope conflicts with a named region")
            return result("all_regions")
        if text in ALL_TERMS:
            if code or request.parent_code:
                return result("invalid_input", reason="national expression conflicts with regional constraints")
            return result("all_regions")
        if not text and not code:
            if request.scope == "named" or request.parent_code:
                return result("invalid_input", reason="named region requires text or code")
            return result("unspecified")
        if request.parent_code and request.parent_code not in self.regions:
            return result("unrecognized", reason="unknown parent code in this dataset")
        if re.fullmatch(r"[1-9][0-9]{5}", text):
            if code and code != text:
                return result("invalid_input", reason="conflicting codes")
            code, text = text, ""
        if code:
            region = self.regions.get(code)
            if region is None:
                return result("unrecognized", reason="unknown code in this dataset")
            if text and text not in self._paths[code]:
                return result("invalid_input", reason="name and code disagree")
            candidates = [region]
        else:
            candidates = [r for c, r in self.regions.items() if text in self._paths[c]]
        if request.parent_code:
            candidates = [r for r in candidates if self.is_within(r.code, request.parent_code)]
        candidates.sort(key=lambda r: r.code)
        if not candidates:
            return result("unrecognized", reason="no match in this dataset; query must not broaden")
        return result("resolved" if len(candidates) == 1 else "ambiguous", candidates)

    def resolve_legacy(self, region_text: Optional[str]) -> Resolution:
        """Compatibility adapter. Missing text stays unspecified, never implicitly national."""
        return self.resolve(RegionRequest(text=region_text))
