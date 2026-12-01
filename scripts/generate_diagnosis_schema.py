"""Generate and verify the diagnosis JSON Schema from `src/ciq/diagnosis/schemas.py`.

Usage:

    uv run python scripts/generate_diagnosis_schema.py          # write schema
    uv run python scripts/generate_diagnosis_schema.py --check  # verify no drift

The generated schema is written to ``docs/contracts/diagnosis-v1.schema.json``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ciq.diagnosis.schemas import (
    DIAGNOSIS_SCHEMA_ID,
    DIAGNOSIS_VERSION,
    DiagnosisV1,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "docs" / "contracts" / "diagnosis-v1.schema.json"


def _generate_schema() -> dict:
    schema = DiagnosisV1.model_json_schema()
    schema["$id"] = DIAGNOSIS_SCHEMA_ID
    schema["title"] = "CIQ Diagnosis v1"
    schema["description"] = (
        "Versioned diagnosis output contract for CIQ GitHub Actions failure "
        "investigation. Schema id: ciq.diagnosis.v1"
    )
    schema["version"] = str(DIAGNOSIS_VERSION)

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": schema["$id"],
        "title": schema["title"],
        "description": schema["description"],
        "version": schema["version"],
        "type": schema["type"],
        "required": schema.get("required", []),
        "properties": schema["properties"],
        "additionalProperties": schema.get("additionalProperties", False),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate or check the diagnosis JSON Schema.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the committed schema matches the generated schema; exit non-zero on drift.",
    )
    args = parser.parse_args()

    generated = _generate_schema()

    if args.check:
        if not SCHEMA_PATH.exists():
            print(f"ERROR: {SCHEMA_PATH} does not exist.")
            return 1
        committed = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        if committed != generated:
            print(f"ERROR: Schema drift detected in {SCHEMA_PATH}.")
            print("Run: uv run python scripts/generate_diagnosis_schema.py")
            return 1
        print(f"Schema drift check passed: {SCHEMA_PATH}")
        return 0

    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(
        json.dumps(generated, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {SCHEMA_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
