"""Contract tests for the diagnosis JSON v1 schema.

Validates that `src/ciq/diagnosis/schemas.py` produces a deterministic schema
and that valid/invalid diagnosis payloads behave as expected.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from ciq.diagnosis.schemas import (
    DIAGNOSIS_SCHEMA_ID,
    DIAGNOSIS_VERSION,
    DiagnosisV1,
)
from ciq.domain.types import (
    DiagnosisStatus,
    FailureCategory,
    SupportLevel,
)

VALID_DIAGNOSIS = {
    "diagnosis_version": 1,
    "status": "diagnosed",
    "run_summary": "Several jobs failed during dependency installation.",
    "failure_clusters": [
        {
            "cluster_key": "cluster-1",
            "job_ids": ["job-uuid-1", "job-uuid-2"],
            "primary_category": "DEPENDENCY",
            "title": "Dependency version cannot be resolved",
            "explanation": "The package manager reports that the requested "
            "version range cannot be satisfied.",
            "observed_facts": [
                {
                    "text": "The install step exited with a non-zero status.",
                    "evidence_ids": ["ev_01", "ev_02"],
                }
            ],
            "likely_cause": {
                "text": "The lockfile or version constraint may be incompatible.",
                "evidence_ids": ["ev_02", "ev_03"],
            },
            "support_level": "moderate",
            "alternative_causes": [
                {
                    "category": "NETWORK_SERVICE",
                    "explanation": "A temporary registry error remains possible.",
                    "evidence_ids": ["ev_04"],
                }
            ],
            "related_changes": [
                {
                    "commit_sha": "abc123def456",
                    "path": "pnpm-lock.yaml",
                    "relationship": "temporally_related_not_proven_causal",
                    "evidence_ids": ["ev_05"],
                }
            ],
            "recommended_actions": [
                {
                    "priority": "high",
                    "action": "Verify the package version constraint.",
                    "evidence_ids": ["ev_02", "ev_05"],
                    "human_review_required": True,
                }
            ],
            "regression_checks": [
                {
                    "suggestion": "Run dependency install from a clean checkout.",
                    "evidence_ids": ["ev_02"],
                    "human_review_required": True,
                }
            ],
            "limitations": ["Logs do not prove registry unavailability."],
        }
    ],
    "overall_limitations": [],
    "analysis_notes": {
        "retrieval_config": "hybrid-v1",
        "corpus_scope": "same_repository",
    },
}


def _valid() -> dict:
    return copy.deepcopy(VALID_DIAGNOSIS)


def test_diagnosis_schema_id() -> None:
    assert DIAGNOSIS_SCHEMA_ID == "ciq.diagnosis.v1"
    assert DIAGNOSIS_VERSION == 1


def test_valid_diagnosis_parses() -> None:
    model = DiagnosisV1.model_validate(_valid())
    assert model.diagnosis_version == 1
    assert model.status == DiagnosisStatus.DIAGNOSED
    assert len(model.failure_clusters) == 1
    assert model.failure_clusters[0].primary_category == FailureCategory.DEPENDENCY
    assert model.failure_clusters[0].support_level == SupportLevel.MODERATE


def test_insufficient_evidence_diagnosis() -> None:
    payload = _valid()
    payload["status"] = "insufficient_evidence"
    model = DiagnosisV1.model_validate(payload)
    assert model.status == DiagnosisStatus.INSUFFICIENT_EVIDENCE


def test_unsupported_category_rejected() -> None:
    payload = _valid()
    payload["failure_clusters"][0]["primary_category"] = "NOT_A_CATEGORY"
    try:
        DiagnosisV1.model_validate(payload)
    except Exception:
        return
    raise AssertionError("Unsupported category should be rejected")


def test_invalid_support_level_rejected() -> None:
    payload = _valid()
    payload["failure_clusters"][0]["support_level"] = "certain"
    try:
        DiagnosisV1.model_validate(payload)
    except Exception:
        return
    raise AssertionError("Invalid support level should be rejected")


def test_missing_required_field_rejected() -> None:
    payload = _valid()
    del payload["run_summary"]
    try:
        DiagnosisV1.model_validate(payload)
    except Exception:
        return
    raise AssertionError("Missing required field should be rejected")


def test_unknown_field_rejected() -> None:
    payload = _valid()
    payload["chain_of_thought"] = "should not exist"
    try:
        DiagnosisV1.model_validate(payload)
    except Exception:
        return
    raise AssertionError("Unknown field should be rejected (extra='forbid')")


def test_claim_without_evidence_rejected() -> None:
    payload = _valid()
    payload["failure_clusters"][0]["observed_facts"] = [
        {"text": "Unsupported claim.", "evidence_ids": []}
    ]
    try:
        DiagnosisV1.model_validate(payload)
    except Exception:
        return
    raise AssertionError("Claim with zero evidence IDs should be rejected")


def test_diagnosis_serializes_back() -> None:
    model = DiagnosisV1.model_validate(_valid())
    data = model.model_dump()
    assert data["diagnosis_version"] == 1
    assert data["status"] == "diagnosed"
    roundtrip = DiagnosisV1.model_validate(data)
    assert roundtrip == model


def test_empty_failure_clusters_rejected() -> None:
    payload = _valid()
    payload["failure_clusters"] = []
    try:
        DiagnosisV1.model_validate(payload)
    except Exception:
        return
    raise AssertionError("Empty failure clusters should be rejected")


def test_schema_has_expected_id() -> None:
    schema_path = (
        Path(__file__).resolve().parents[2] / "docs" / "contracts" / "diagnosis-v1.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    assert schema.get("$id") == DIAGNOSIS_SCHEMA_ID


def test_schema_drift_check_matches_generated() -> None:
    """The committed schema must match the generated schema exactly.

    This establishes genuine contract drift detection: any meaningful schema
    change (field added/removed, type changed, enum changed, constraint
    changed, etc.) causes this test to fail.
    """
    import importlib.util

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "generate_diagnosis_schema.py"
    spec = importlib.util.spec_from_file_location("generate_diagnosis_schema", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    generated = module._generate_schema()

    schema_path = (
        Path(__file__).resolve().parents[2] / "docs" / "contracts" / "diagnosis-v1.schema.json"
    )
    committed = json.loads(schema_path.read_text(encoding="utf-8"))

    assert (
        committed == generated
    ), "Schema drift detected: committed schema does not match generated schema"
