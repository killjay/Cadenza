"""Portable evidence must distinguish missing artifacts and human verdicts."""
import json

import pytest

from cadenza_backend.evaluation.three_d_acceptance_report import local_link, write_report


@pytest.mark.parametrize("path", ["../secret", "/absolute", "https://example.com", "C:\\private", "folder/../../secret"])
def test_links_cannot_escape_report(path):
    with pytest.raises(ValueError):
        local_link(path)


def test_report_escapes_input_and_discloses_missing_evidence(tmp_path):
    result = dict(status="failed", cases=[dict(id="PL01", variant="small", split="development", repeat=1,
        status="failed", actions=[dict(index=1, input=dict(prompt='<script>alert("bad")</script>'),
            status="failed", error="<unsafe>", assets=dict(candidate="candidate.step"))])])
    write_report(tmp_path, result)
    page = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "missing evidence" in page and 'href="candidate.step"' not in page
    assert "Human review — pending" in page
    assert json.loads((tmp_path / "results.json").read_text()) == result


def test_partial_report_and_existing_artifact(tmp_path):
    (tmp_path / "before.step").write_bytes(b"synthetic")
    result = dict(status="interrupted", cases=[dict(id="PL01", variant="small", split="development", repeat=1,
        actions=[dict(input={}, assets=dict(before="before.step"))])])
    write_report(tmp_path, result)
    page = (tmp_path / "report.html").read_text()
    assert 'href="before.step"' in page and "interrupted" in page


def test_case_failure_without_actions_is_visible_and_escaped(tmp_path):
    write_report(tmp_path,dict(status='interrupted',cases=[dict(id='LEN01',variant='base',split='development',repeat=1,
        status='interrupted',stage='seed',error='Startup <failed>',actions=[],unattempted=[1,2])],unattempted_cases=['NEXT']))
    page=(tmp_path/'report.html').read_text()
    assert 'Startup &lt;failed&gt;' in page and 'Startup <failed>' not in page
    assert 'seed' in page and 'NEXT' in page
