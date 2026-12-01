"""Verify that pure domain modules do not load infrastructure packages.

This test runs a subprocess that imports only domain modules and reports any
infrastructure modules that got loaded as a side effect. The subprocess is
isolated so earlier imports in the test runner cannot contaminate the result.
"""

from __future__ import annotations

import json
import subprocess
import sys

FORBIDDEN_TOP_LEVEL = {
    "fastapi",
    "sqlalchemy",
    "redis",
    "rq",
    "github",
    "httpx",
    "pydantic_settings",
}


def _subprocess_code() -> str:
    return (
        "import json, sys; "
        "import ciq.domain.types; "
        "import ciq.diagnosis.schemas; "
        "top = {m.split('.')[0] for m in sys.modules}; "
        "forbidden = sorted("
        f"{set(FORBIDDEN_TOP_LEVEL)} & top"
        "); "
        "print(json.dumps({'forbidden': forbidden}))"
    )


def test_domain_imports_do_not_load_infrastructure() -> None:
    result = subprocess.run(  # noqa: S603 - subprocess runs a fixed Python interpreter with trusted code
        [sys.executable, "-c", _subprocess_code()],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(result.stdout.strip())
    unexpected = set(report["forbidden"])
    assert not unexpected, f"Domain modules caused infrastructure packages to load: {unexpected}"
