"""Generate or verify the committed OpenAPI contract.

Usage:
    uv run python scripts/export_openapi.py            # write contract
    uv run python scripts/export_openapi.py --check    # fail on drift
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ciq.api.app import create_app

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "docs/contracts/openapi-v1.json"


def _contract() -> str:
    schema = create_app().openapi()
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare without writing")
    args = parser.parse_args()

    generated = _contract()
    if args.check:
        if not CONTRACT_PATH.exists():
            print(f"missing contract: {CONTRACT_PATH}")
            return 1
        if CONTRACT_PATH.read_text(encoding="utf-8") != generated:
            print("OpenAPI contract drift detected; regenerate with export_openapi.py")
            return 1
        print(f"OpenAPI contract matches {CONTRACT_PATH}")
        return 0

    CONTRACT_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONTRACT_PATH.write_text(generated, encoding="utf-8")
    print(f"wrote {CONTRACT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
