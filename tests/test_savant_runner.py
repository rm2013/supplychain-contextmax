from __future__ import annotations

import os
from types import SimpleNamespace
import pytest

savant_runner = pytest.importorskip("src.savant_runner")
env_loader = pytest.importorskip("src.env_loader")


def test_dotenv_loading_without_export(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('SUBQ_API_KEY="env-test-key"\nSUBQ_MODEL=subq-savant-1.4\n', encoding="utf-8")
    monkeypatch.delenv("SUBQ_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)

    env_loader.load_env_file()
    assert os.environ.get("SUBQ_API_KEY") == "env-test-key"


def test_json_repair_and_fallback(monkeypatch):
    noisy_json = """```json
    {
      "executive_brief": "Line 1
Line 2",
      "findings": [
        {
          "finding_id": "F-1",
          "category": "bom_cascade",
          "severity": "high",
          "summary": "Wire delay",
          "cited_ids": ["RAW-WIRE-99"],
          "recommended_action": "Expedite",
        }
      ],
      "missing_data_gaps": [],
    }
    ```"""
    parsed = savant_runner._extract_json_payload(noisy_json)
    assert parsed["findings"][0]["finding_id"] == "F-1"

    monkeypatch.setattr(
        savant_runner,
        "get_client",
        lambda: SimpleNamespace(
            responses=SimpleNamespace(
                create=lambda **kwargs: SimpleNamespace(
                    output_text="not valid json at all",
                    usage=None,
                )
            )
        ),
    )
    out = savant_runner.run_savant_packet("SAMPLE_PACKET")
    assert out["assessment"]["findings"] == []
    assert len(out["assessment"]["missing_data_gaps"]) == 1
