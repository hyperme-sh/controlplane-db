"""The checkout CLI exposes the owner chains used in consumer CI."""
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def test_checkout_lists_consumer_schema_heads_without_a_database():
    result = subprocess.run(
        [sys.executable, "-P", "-m", "controlplane_db.migrations", "heads"],
        env={"PATH": os.defpath, "PYTHONPATH": str(ROOT / "src")},
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    heads = json.loads(result.stdout)
    assert heads["platform"].startswith("platform_")
    assert heads["events"].startswith("events_")
