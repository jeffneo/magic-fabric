"""The connector contract: a pure extract that returns a Snapshot.

A connector reads its home system and describes the identities and crossings it
asserts. It never touches Neo4j; ``graph.sync.apply`` does that, idempotently.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from graph.model import SUBTYPE_OF, check_crossing, check_label


def content_version(obj: Any) -> str:
    """Version of a home-system object: hash of its canonical JSON."""
    blob = json.dumps(obj, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class MirrorNode:
    label: str  # primary label (the one MERGEd on)
    uid: str
    home_system: str
    external_id: str
    props: dict = field(default_factory=dict)
    extra_labels: tuple[str, ...] = ()  # subtype labels, e.g. ("VirtualView",)
    version: str = ""

    def __post_init__(self) -> None:
        check_label(self.label)
        if self.label in SUBTYPE_OF:
            raise ValueError(f"{self.label} is a subtype; MERGE on {SUBTYPE_OF[self.label]}")
        for x in self.extra_labels:
            check_label(x)
        if not self.version:
            object.__setattr__(self, "version", content_version(
                {"props": self.props, "labels": sorted(self.extra_labels)}))  # fmt: skip


@dataclass(frozen=True)
class Crossing:
    type: str
    from_label: str
    from_uid: str
    to_label: str
    to_uid: str
    props: dict = field(default_factory=dict)
    key: str = ""  # distinguishes parallel crossings of one type between two nodes
    status: str = "certified"
    method: str = "declared"
    certified_by: str | None = None

    def __post_init__(self) -> None:
        check_crossing(self.type)
        check_label(self.from_label)
        check_label(self.to_label)

    @property
    def identity(self) -> str:
        return f"{self.from_uid}|{self.to_uid}|{self.key}"

    @property
    def version(self) -> str:
        """What the source asserts. Status is deliberately excluded: the connector sets
        the initial status, people move it (certify, deprecate) without the source
        changing, and a re-sync must leave their decision alone."""
        return content_version({"props": self.props, "method": self.method})


@dataclass
class Snapshot:
    nodes: list[MirrorNode] = field(default_factory=list)
    crossings: list[Crossing] = field(default_factory=list)

    def node(self, *args, **kwargs) -> MirrorNode:
        n = MirrorNode(*args, **kwargs)
        self.nodes.append(n)
        return n

    def cross(self, *args, **kwargs) -> Crossing:
        c = Crossing(*args, **kwargs)
        self.crossings.append(c)
        return c


class Connector(Protocol):
    name: str  # also the assertedBy suffix: connector:<name>
    home_system: str
    owned_labels: tuple[str, ...]  # primary labels whose nodes this connector retires
    owned_crossings: tuple[str, ...]  # crossing types whose stale entries it ends

    def extract(self) -> Snapshot: ...
