"""Published ontology consumer for the video content metric system.

Canonical metric semantics live in Zhiyantai (domain ``video-metrics``, template
``data-ontology``).  fd-caas consumes the *published* pull payload — either the
bundled snapshot committed at ``ontology_snapshot.json`` (pinned to a
publication version + digest) or an explicit snapshot path via
``VAAS_ONTOLOGY_SNAPSHOT``.  Nothing in this module invents definitions: every
metric in the dictionary, scorecard, trend and report carries the ontology
``metric_id@version`` and the publication metadata.

Refresh from Zhiyantai's machine pull API with::

    python mcp-server/scripts/sync_content_ontology.py --url <url> \\
        --token-env ZHIYANTAI_ONTOLOGY_TOKEN

The pull contract is ``GET /api/v1/distribution/video-metrics/ontology`` with
header ``X-Consumer-Token``.
"""

from __future__ import annotations

import copy
import hashlib
from functools import lru_cache
import json
import os
import re
import urllib.request
from pathlib import Path

DOMAIN = "video-metrics"
TEMPLATE_NAME = "data-ontology"
SNAPSHOT_ENV = "VAAS_ONTOLOGY_SNAPSHOT"
DEFAULT_SNAPSHOT_PATH = Path(__file__).with_name("ontology_snapshot.json")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_METRIC_ATTRS = (
    "metric_id", "key", "name", "layer", "definition", "formula", "unit", "grain",
    "window", "sources", "owner", "polarity", "threshold_policy", "aggregation",
    "rounding", "null_semantics", "trust_levels", "excluded_sources",
    "comparable_dimensions", "caveats", "status", "definition_version", "order",
    "ontology_version",
)


class OntologyError(ValueError):
    """The local ontology snapshot is missing, corrupt or incoherent."""


def snapshot_path() -> Path:
    override = os.environ.get(SNAPSHOT_ENV)
    return Path(override) if override else DEFAULT_SNAPSHOT_PATH


def validate_snapshot(payload) -> dict:
    """Validate the pull payload and return it; raises :class:`OntologyError`."""
    if not isinstance(payload, dict):
        raise OntologyError("ontology snapshot must be a JSON object")
    if payload.get("domain") != DOMAIN:
        raise OntologyError(f"unexpected ontology domain: {payload.get('domain')!r}")
    if payload.get("template_name") != TEMPLATE_NAME:
        raise OntologyError(f"unexpected template_name: {payload.get('template_name')!r}")
    if not isinstance(payload.get("template_version"), int):
        raise OntologyError("template_version must be an integer")
    if not isinstance(payload.get("publication_version"), int) or payload["publication_version"] < 1:
        raise OntologyError("publication_version must be a positive integer")
    if not isinstance(payload.get("digest"), str) or not _DIGEST_RE.match(payload["digest"]):
        raise OntologyError("digest must be a 64-character lowercase sha256 hex string")
    entities = payload.get("entities")
    if not isinstance(entities, list) or not entities:
        raise OntologyError("snapshot has no entities")

    concepts = [e for e in entities if isinstance(e, dict) and e.get("kind") == "concept"]
    layer_keys = {
        e.get("external_key") for e in concepts
        if isinstance(e.get("external_key"), str) and e["external_key"].startswith("layer:")
    }
    metrics = [e for e in entities if isinstance(e, dict) and e.get("kind") == "metric"]
    if not metrics:
        raise OntologyError("snapshot has no metric entities")
    seen_keys: set[str] = set()
    for entity in metrics:
        external_key = entity.get("external_key")
        attrs = entity.get("attrs")
        if not isinstance(external_key, str) or not external_key:
            raise OntologyError("metric entity missing external_key")
        if not isinstance(attrs, dict):
            raise OntologyError(f"metric {external_key!r} has no attrs object")
        missing = [k for k in _REQUIRED_METRIC_ATTRS if attrs.get(k) in (None, "", [])]
        if missing:
            raise OntologyError(f"metric {external_key!r} missing attrs: {', '.join(missing)}")
        if attrs["metric_id"] != external_key:
            raise OntologyError(f"metric {external_key!r} attrs.metric_id mismatch")
        if attrs["key"] in seen_keys:
            raise OntologyError(f"duplicate metric key in ontology: {attrs['key']!r}")
        seen_keys.add(attrs["key"])
        layer_key = f"layer:{attrs['layer']}"
        if layer_keys and layer_key not in layer_keys:
            raise OntologyError(
                f"metric {external_key!r} references undeclared layer {attrs['layer']!r}"
            )
        if not isinstance(attrs["ontology_version"], int):
            raise OntologyError(f"metric {external_key!r} ontology_version must be an integer")
    return payload


def load_snapshot() -> tuple[dict, str]:
    """Read and validate the active snapshot; returns ``(payload, sha256)``."""
    path = snapshot_path()
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise OntologyError(f"cannot read ontology snapshot {path}: {exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OntologyError(f"ontology snapshot {path} is not valid JSON: {exc}") from exc
    validated = validate_snapshot(payload)
    return validated, hashlib.sha256(raw).hexdigest()


def publication_meta() -> dict:
    """Publication identity attached to every metric-facing response."""
    payload, snapshot_sha = load_snapshot()
    metric_count = sum(1 for e in payload["entities"] if e.get("kind") == "metric")
    return {
        "source": "zhiyantai",
        "domain": payload["domain"],
        "template_name": payload["template_name"],
        "template_version": payload["template_version"],
        "publication_version": payload["publication_version"],
        "digest": payload["digest"],
        "snapshot_sha256": snapshot_sha,
        "metric_count": metric_count,
    }


def metric_defs() -> list[dict]:
    """Metric definitions straight from the published snapshot (ordered).

    Each returned dict is the ontology ``attrs`` payload plus ``ontology_ref``
    (``<metric_id>@<definition_version>``) so consumers can cite the exact
    semantic version they computed with.
    """
    payload, _ = load_snapshot()
    metrics = []
    for entity in payload["entities"]:
        if entity.get("kind") != "metric":
            continue
        attrs = copy.deepcopy(entity["attrs"])
        attrs["ontology_ref"] = f"{attrs['metric_id']}@{attrs['ontology_version']}"
        metrics.append(attrs)
    metrics.sort(key=lambda m: int(m.get("order", 0)))
    return metrics


def metric_definition(metric_id: str) -> dict | None:
    for metric in metric_defs():
        if metric.get("metric_id") == metric_id:
            return metric
    return None


def document() -> dict:
    """Full read view for the console / agents: publication + layers + metrics."""
    payload, sha = load_snapshot()
    meta = publication_meta()
    layer_concepts = []
    for entity in payload["entities"]:
        if entity.get("kind") != "concept":
            continue
        attrs = entity.get("attrs") or {}
        layer_concepts.append({
            "key": entity["external_key"],
            "name": attrs.get("name") or entity["external_key"],
            "definition": attrs.get("definition") or "",
            "order": attrs.get("order", 0),
        })
    layer_concepts.sort(key=lambda x: int(x.get("order", 0)))
    metrics = metric_defs()
    return {
        "ok": True,
        "ontology": meta,
        "layers": layer_concepts,
        "metrics": metrics,
        "relationships": copy.deepcopy(payload.get("relationships") or []),
        "snapshot_sha256": sha,
    }


@lru_cache(maxsize=8)
def _source_policy_for(_cache_key) -> dict:
    metrics = metric_defs()
    trusted = sorted({
        pattern for metric in metrics
        for pattern in (metric.get("trust_levels") or [])
        if isinstance(pattern, str) and pattern != "internal_db"
    })
    excluded = sorted({
        pattern for metric in metrics
        for pattern in (metric.get("excluded_sources") or [])
        if isinstance(pattern, str)
    })
    return {
        "trusted_patterns": trusted,
        "excluded_patterns": excluded,
        "rule": "only trusted snapshot sources enter default stats, alerts and weekly reports",
    }


def source_policy() -> dict:
    """Trust rules derived from the published metric definitions.

    ``trust_levels`` on the snapshot metrics declare which snapshot sources are
    allowed (``fetch:<platform>`` and ``manual:*``); ``excluded_sources`` names
    patterns that must never enter default stats, alerts or weekly reports
    (``demo:*``, ``seed:*``).  This is the single place both the read paths and
    the audit summaries take their rules from.
    """
    path = snapshot_path()
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(path), None, None)
    return _source_policy_for(key)


def _source_matches(pattern: str, source: str, platform: str | None = None) -> bool:
    if pattern == "fetch:<platform>":
        return bool(platform) and source == f"fetch:{platform}"
    if pattern.endswith(":*"):
        return source.startswith(pattern[:-1])
    return source == pattern


def source_status(source, platform: str | None = None) -> dict:
    """Classify one ``metrics_snapshots.source`` against the ontology policy."""
    value = "" if source is None else str(source).strip()
    platform_value = str(platform).strip() if platform is not None else ""
    if not value:
        return {"trusted": False, "reason": "missing_source"}
    for pattern in source_policy()["excluded_patterns"]:
        if _source_matches(pattern, value, platform_value):
            return {"trusted": False, "reason": "excluded_source", "pattern": pattern}
    for pattern in source_policy()["trusted_patterns"]:
        if _source_matches(pattern, value, platform_value):
            return {"trusted": True, "reason": "ok", "pattern": pattern}
    return {"trusted": False, "reason": "untrusted_source"}


def is_trusted_source(source, platform: str | None = None) -> bool:
    return bool(source_status(source, platform)["trusted"])


def summarize_rejected_snapshots(rejected, included_rows: int = 0) -> dict:
    """Summarize a rejected-row list from the read paths for reporting."""
    by_source: dict[str, int] = {}
    reasons: dict[str, int] = {}
    for row in rejected or []:
        source = row.get("source") if isinstance(row, dict) else None
        reason = row.get("reason") if isinstance(row, dict) else None
        source_key = str(source) if source not in (None, "") else "(missing)"
        by_source[source_key] = by_source.get(source_key, 0) + 1
        reason_key = str(reason or "untrusted_source")
        reasons[reason_key] = reasons.get(reason_key, 0) + 1
    return {
        "included_rows": int(included_rows),
        "excluded_rows": len(rejected or []),
        "excluded_by_source": dict(sorted(by_source.items())),
        "excluded_reasons": dict(sorted(reasons.items())),
    }


def pull_payload(url: str, token: str, *, timeout: float = 20.0) -> dict:
    """Fetch the published payload from Zhiyantai's distribution pull API."""
    if not url:
        raise OntologyError("url is required")
    if not token:
        raise OntologyError("consumer token is required")
    req = urllib.request.Request(
        url,
        headers={"X-Consumer-Token": token, "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - configured URL
        payload = json.loads(resp.read().decode("utf-8"))
    return validate_snapshot(payload)


def sync_snapshot(url: str, token: str, destination: Path | None = None) -> dict:
    """Pull the Zhiyantai publication and atomically replace the local snapshot."""
    payload = validate_snapshot(pull_payload(url, token))
    target = Path(destination) if destination is not None else snapshot_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return {
        "ok": True,
        "path": str(target),
        "publication_version": payload["publication_version"],
        "digest": payload["digest"],
        "template_version": payload["template_version"],
        "metrics": sum(1 for e in payload["entities"] if e.get("kind") == "metric"),
    }