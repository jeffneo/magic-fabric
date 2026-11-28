"""DataHub (system of record for assets) -> Asset / Field / Source / Owner mirror nodes.

DataHub, not the graph, owns asset metadata: every Iceberg, Trino and Postgres asset
reaches the graph through DataHub's ingestion, never by reading those systems directly.
The graph mirrors identities and adds only what DataHub does not hold.

Mirrored:
  dataset          -> (:Asset:Dataset), or (:Asset:VirtualView) for the Trino virtual layer
  schema field     -> (:Asset:Field) with HAS_FIELD
  platform         -> (:Source) with SERVED_BY
  view lineage     -> (:physical)-[:VIRTUALIZED_BY]->(:VirtualView); other lineage FEEDS
  siblings         -> SAME_AS (the Trino dataset to the native one)
  tag dc_*         -> CLASSIFIED_AS the DataClass the OPA connector mirrors
  owners           -> (:Owner) with OWNED_BY
  data products    -> (:Asset:DataProduct)

``extract()`` loads everything; ``extract_datasets(urns)`` re-mirrors a few datasets for
the change-event consumer, scoped so nothing else is retired.
"""

from __future__ import annotations

import os
import re

import httpx

from .base import Snapshot

HOME = "datahub"
GMS_GRAPHQL = os.environ.get("DATAHUB_GRAPHQL", "http://localhost:8085/api/graphql")
VIRTUAL_CATALOG = "virtual."
DATACLASS_TAG = re.compile(r"^dc_[a-z0-9_]+$")
_DATASET_URN = re.compile(r"^urn:li:dataset:\(urn:li:dataPlatform:([^,]+),(.+),([A-Z]+)\)$")

_DATASET_FIELDS = """
  urn name platform { name } origin
  properties { name description }
  subTypes { typeNames }
  status { removed }
  schemaMetadata { fields { fieldPath nativeDataType type description } }
  globalTags { tags { tag { urn name } } }
  ownership { owners { owner { __typename ... on CorpUser { urn username }
                                ... on CorpGroup { urn name } } } }
  siblings { siblings { urn } }
  up: lineage(input: {direction: UPSTREAM, start: 0, count: 200}) {
    relationships { entity { urn type } } }
  down: lineage(input: {direction: DOWNSTREAM, start: 0, count: 200}) {
    relationships { entity { urn type } } }
"""

SEARCH_DATASETS = f"""
query($start: Int!, $count: Int!) {{
  searchAcrossEntities(input: {{types: [DATASET], query: "*", start: $start, count: $count}}) {{
    total searchResults {{ entity {{ ... on Dataset {{ {_DATASET_FIELDS} }} }} }}
  }}
}}"""

GET_DATASET = f"""
query($urn: String!) {{ dataset(urn: $urn) {{ {_DATASET_FIELDS} }} }}"""

SEARCH_DATA_PRODUCTS = """
query { searchAcrossEntities(input: {types: [DATA_PRODUCT], query: "*", start: 0, count: 500}) {
  searchResults { entity { urn ... on DataProduct { properties { name description } } } } } }"""


def asset_uid(urn: str) -> str:
    return f"{HOME}:{urn}"


def parse_dataset_urn(urn: str) -> tuple[str, str, str]:
    m = _DATASET_URN.match(urn)
    if not m:
        raise ValueError(f"not a dataset urn: {urn}")
    return m.group(1), m.group(2), m.group(3)


def source_uid(platform: str) -> str:
    return f"{HOME}:source/{platform}"


def dataclass_uid(name: str) -> str:
    """DataClass identities are the OPA connector's; tags name them."""
    return f"opa:dataclass/{name}"


def _gql(query: str, variables: dict | None = None) -> dict:
    r = httpx.post(GMS_GRAPHQL, json={"query": query, "variables": variables or {}}, timeout=60)
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(f"DataHub GraphQL error: {body['errors'][:2]}")
    return body["data"]


def is_virtual_view(ds: dict) -> bool:
    platform, name, _ = parse_dataset_urn(ds["urn"])
    types = (ds.get("subTypes") or {}).get("typeNames") or []
    return platform == "trino" and name.startswith(VIRTUAL_CATALOG) and "View" in types


def datasets_to_snapshot(datasets: list[dict], data_products: list[dict] | None = None) -> Snapshot:
    snap = Snapshot()
    live = [d for d in datasets if d and not (d.get("status") or {}).get("removed")]
    views = {d["urn"] for d in live if is_virtual_view(d)}
    platforms: set[str] = set()

    def lineage(up: str, down: str) -> None:
        rel = "VIRTUALIZED_BY" if down in views else "FEEDS"
        snap.cross(rel, "Asset", asset_uid(up), "Asset", asset_uid(down))

    for ds in live:
        urn = ds["urn"]
        platform, name, env = parse_dataset_urn(urn)
        platforms.add(platform)
        props = ds.get("properties") or {}
        subtypes = (ds.get("subTypes") or {}).get("typeNames") or []
        snap.node("Asset", asset_uid(urn), HOME, urn, {
            "name": ds.get("name") or props.get("name") or name, "qualifiedName": name,
            "platform": platform, "env": env, "subTypes": subtypes,
            "description": props.get("description") or "",
        }, extra_labels=("VirtualView",) if urn in views else ("Dataset",))  # fmt: skip
        snap.cross("SERVED_BY", "Asset", asset_uid(urn), "Source", source_uid(platform))

        for f in (ds.get("schemaMetadata") or {}).get("fields") or []:
            fuid = f"{asset_uid(urn)}#{f['fieldPath']}"
            snap.node("Asset", fuid, HOME, f"{urn}#{f['fieldPath']}", {
                "name": f["fieldPath"], "nativeDataType": f.get("nativeDataType") or "",
                "type": f.get("type") or "", "description": f.get("description") or "",
            }, extra_labels=("Field",))  # fmt: skip
            snap.cross("HAS_FIELD", "Asset", asset_uid(urn), "Asset", fuid)

        for t in (ds.get("globalTags") or {}).get("tags") or []:
            tag = t["tag"].get("name") or t["tag"]["urn"].removeprefix("urn:li:tag:")
            if DATACLASS_TAG.match(tag):
                snap.cross("CLASSIFIED_AS", "Asset", asset_uid(urn), "DataClass",
                           dataclass_uid(tag), {"tag": t["tag"]["urn"]})  # fmt: skip

        for o in (ds.get("ownership") or {}).get("owners") or []:
            owner = o["owner"]
            snap.node("Owner", f"{HOME}:{owner['urn']}", HOME, owner["urn"], {
                "name": owner.get("username") or owner.get("name") or owner["urn"],
                "kind": owner.get("__typename", ""),
            })  # fmt: skip
            snap.cross("OWNED_BY", "Asset", asset_uid(urn), "Owner", f"{HOME}:{owner['urn']}")

        for s in (ds.get("siblings") or {}).get("siblings") or []:
            # One direction per pair: from the Trino dataset to the native one.
            a, b = sorted([urn, s["urn"]], key=lambda u: parse_dataset_urn(u)[0] != "trino")
            snap.cross("SAME_AS", "Asset", asset_uid(a), "Asset", asset_uid(b))

        for r in (ds.get("up") or {}).get("relationships") or []:
            if r["entity"]["type"] == "DATASET":
                lineage(r["entity"]["urn"], urn)
        for r in (ds.get("down") or {}).get("relationships") or []:
            if r["entity"]["type"] == "DATASET":
                lineage(urn, r["entity"]["urn"])

    for p in sorted(platforms):
        snap.node("Source", source_uid(p), HOME, f"urn:li:dataPlatform:{p}", {"platform": p})

    for dp in data_products or []:
        props = dp.get("properties") or {}
        snap.node("Asset", asset_uid(dp["urn"]), HOME, dp["urn"], {
            "name": props.get("name") or dp["urn"], "description": props.get("description") or "",
        }, extra_labels=("DataProduct",))  # fmt: skip

    # De-duplicate crossings seen from both ends (lineage, siblings).
    seen, unique = set(), []
    for c in snap.crossings:
        if (c.type, c.identity) not in seen:
            seen.add((c.type, c.identity))
            unique.append(c)
    snap.crossings = unique
    return snap


def fetch_all_datasets(page: int = 200) -> list[dict]:
    out, start = [], 0
    while True:
        res = _gql(SEARCH_DATASETS, {"start": start, "count": page})["searchAcrossEntities"]
        out += [r["entity"] for r in res["searchResults"]]
        start += page
        if start >= res["total"]:
            return out


class DataHubConnector:
    name = "datahub"
    home_system = HOME
    owned_labels = ("Asset", "Source", "Owner")
    owned_crossings = ("SERVED_BY", "HAS_FIELD", "CLASSIFIED_AS", "OWNED_BY", "SAME_AS",
                       "VIRTUALIZED_BY", "FEEDS")  # fmt: skip

    def extract(self) -> Snapshot:
        found = _gql(SEARCH_DATA_PRODUCTS)["searchAcrossEntities"]["searchResults"]
        products = [r["entity"] for r in found]
        return datasets_to_snapshot(fetch_all_datasets(), products)

    def extract_datasets(self, urns: list[str]) -> tuple[Snapshot, list[str]]:
        """Re-mirror some datasets. Returns the snapshot and the uid prefixes it covers."""
        datasets = [_gql(GET_DATASET, {"urn": u})["dataset"] for u in urns]
        snap = datasets_to_snapshot([d for d in datasets if d])
        return snap, [asset_uid(u) for u in urns]
