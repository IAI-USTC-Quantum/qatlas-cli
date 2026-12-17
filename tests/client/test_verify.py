import json
from pathlib import Path

import pytest

from qatlas.client import verify


def test_multifile_recovery(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("A.lean").write_bytes(b"import B\r\n")
    Path("B.lean").write_text("example : True := True.intro\n")
    results = {}
    writes = []
    def submit(args, path, *, json_body, expect_status, **kwargs):
        assert path == "/api/verifier/jobs" and expect_status == (202,)
        writes.append(json_body)
        return {"id": results.setdefault(json_body["key"], f"{len(results):032x}")}
    monkeypatch.setattr(verify.blockapi, "post_json", submit)
    rev = "a"*40
    def invoke(files):
        assert verify.main(["submit", "--revision", rev, *files]) == 0
        return json.loads(capsys.readouterr().out)["id"]
    first = invoke(["A.lean", "B.lean"])
    assert invoke(["B.lean", "A.lean"]) == first and writes[0] == writes[1]
    assert writes[0]["files"]["A.lean"] == "import B\r\n"
    Path("B.lean").write_text("example : 1 = 1 := rfl\n")
    assert invoke(["B.lean", "A.lean"]) != first


def test_input_is_rejected_before_http(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("A.lean").write_text("example : True := True.intro")
    with pytest.raises(ValueError, match="duplicate"):
        verify.submission("1"*40, [Path("A.lean")]*2)
    with pytest.raises(ValueError, match="relative"):
        verify.submission("1"*40, [Path("../A.lean")])
    assert verify.main(["status", "../other"]) == 2
