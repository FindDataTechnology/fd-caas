#!/usr/bin/env python3
"""Pull the published video-metrics ontology snapshot from Zhiyantai.

    ZHIYANTAI_ONTOLOGY_TOKEN=... \
      python mcp-server/scripts/sync_content_ontology.py \
      --url https://zhiyantai.finddatatech.cloud/api/v1/distribution/video-metrics/ontology

The pull API requires a consumer token bound to the ``video-metrics`` domain.
The payload is validated before atomically replacing
``mcp-server/mcp_server/content_loop/ontology_snapshot.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mcp_server.content_loop import ontology  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("ZHIYANTAI_ONTOLOGY_URL") or "",
                    help="Zhiyantai distribution pull URL (or ZHIYANTAI_ONTOLOGY_URL)")
    ap.add_argument("--token-env", default="ZHIYANTAI_ONTOLOGY_TOKEN",
                    help="environment variable holding the X-Consumer-Token")
    ap.add_argument("--out", default=None,
                    help="destination file (default ontology_snapshot.json)")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not args.url:
        print("error: --url or ZHIYANTAI_ONTOLOGY_URL is required", file=sys.stderr)
        return 2
    token = os.environ.get(args.token_env) or ""
    if not token:
        print(f"error: {args.token_env} is empty", file=sys.stderr)
        return 2
    try:
        result = ontology.sync_snapshot(
            args.url, token, Path(args.out) if args.out else None,
        )
    except Exception as exc:  # noqa: BLE001 - CLI reports the real failure
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())