"""Generate the diagnosis JSON Schema from `src/ciq/diagnosis/schemas.py`.

Usage:

    uv run python scripts/generate_diagnosis_schema.py

The generated schema is written to ``docs/contracts/diagnosis-v1.schema.json``.
"""

from __future__ import annotations

import json
from pathlib import Path

from ciq.diagnosis.schemas import (
    DIAGNOSIS_SCHEMA_ID,
    DIAGNOSIS_VERSION,
    DiagnosisV1,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "docs" / "contracts" / "diagnosis-v1.schema.json"


def main() -> int:
    schema = DiagnosisV1.model_json_schema()
    schema["$id"] = DIAGNOSIS_SCHEMA_ID
    schema["title"] = "CIQ Diagnosis v1"
    schema["description"] = (
        "Versioned diagnosis output contract for CIQ GitHub Actions failure "
        "investigation. Schema id: ciq.diagnosis.v1"
    )
    schema["version"] = str(DIAGNOSIS_VERSION)

    ordered: dict[str, object] = {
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

    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(
        json.dumps(ordered, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {SCHEMA_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
