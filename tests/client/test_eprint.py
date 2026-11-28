import gzip
import hashlib
from types import SimpleNamespace

import requests

from qatlas.client import eprint, paper


def test_source_cli_verifies_and_preserves_exact_bytes(tmp_path, monkeypatch, capsys):
    content = gzip.compress(b"source fixture")
    digest = hashlib.sha256(content).hexdigest()
    destination = tmp_path / "paper.source"

    def fetch(arxiv_id, timeout):
        assert arxiv_id == "quant-ph/9508027v2"
        assert timeout == 30
        return content

    monkeypatch.setattr(eprint, "_fetch_source", fetch)
    assert paper.main(
        ["get", "source", "arXiv:quant-ph/9508027v2", "--sha256", digest, "-o", str(destination)]
    ) == 0
    assert destination.read_bytes() == content
    assert f"sha256={digest}" in capsys.readouterr().err

    assert paper.main(
        ["get", "source", "quant-ph/9508027v2", "--sha256", "a" * 64, "-o", str(destination)]
    ) == 1
    assert destination.read_bytes() == content
    assert "hash mismatch" in capsys.readouterr().err
    assert paper.main(["get", "source", "quant-ph/9508027"]) == 2


def test_upstream_redirect_must_keep_explicit_edition(monkeypatch, capsys):
    with requests.Response() as response:
        response.status_code = 302
        response.headers["Location"] = "https://export.arxiv.org/e-print/2508.15170v2"
        response.raw = SimpleNamespace(close=lambda: None, release_conn=lambda: None)
        observed = []

        def get(session, url, **kwargs):
            assert session.trust_env is False
            assert kwargs["allow_redirects"] is False
            observed.append(url)
            return response

        monkeypatch.setattr(requests.Session, "get", get)
        assert paper.main(["get", "source", "2508.15170v1"]) == 1
        assert observed == ["https://arxiv.org/e-print/2508.15170v1"]
        assert "redirected outside the pinned source" in capsys.readouterr().err
