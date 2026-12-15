"""Offline transport contract for text and original JSON without acquisition."""

import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from qatlas.client import blockapi, blockcache, paper, stored
from tests.client.mocktransport import MockTransport, make_response, mount, stub_common

PID = "qa_abc123"
REV = "pr_old"
SOURCE = "src_one"
RAW = b'{"pdf_info":[{"para_blocks":[{"type":"abstract","lines":[{"spans":[{"type":"text","content":"Proof."}]}]}]}]}\n'
DIGEST = hashlib.sha256(RAW).hexdigest()
MD = b"# Abstract\n\nThe abstract.\n\n# Introduction\nMain body"
PIN = dict(paper_id=PID, source_id=SOURCE, revision_id=REV, artifact_sha256=DIGEST)
OLD = {"detail": "no GET handler for /api/papers/stored"}


@pytest.fixture()
def api(tmp_path, monkeypatch):
    stub_common(monkeypatch)
    monkeypatch.setattr(
        stored, "base_url_from_args", lambda args: "https://example.test"
    )
    monkeypatch.setattr(blockcache, "resolve_cache_root", lambda: tmp_path / "cache")
    transport = MockTransport()
    mount(monkeypatch, transport)
    return transport


def query(req):
    return {k: v[0] for k, v in parse_qs(urlsplit(req.url).query).items()}


def markdown(data=MD):
    return make_response(
        200,
        content=data,
        headers={
            "Content-Type": "text/markdown; charset=utf-8",
            "X-QAtlas-Source-Id": SOURCE,
            "X-QAtlas-Paper-Id": PID,
            "X-QAtlas-Parse-Revision": REV,
            "X-QAtlas-Sha256": hashlib.sha256(data).hexdigest(),
        },
    )


def test_alias_json_reuses_cache_pin_and_detects_corruption(api, tmp_path):
    out = tmp_path / "out"
    gets = []

    @api.route("GET", "/api/papers/stored")
    def serve(req):
        p = query(req)
        assert p["format"] == "json"
        if p.get("describe"):
            assert p["id"] in ("10.1234/a?b", PID)
            return make_response(200, json_body=PIN)
        assert p == dict(format="json", id=PID, revision=REV, source_id=SOURCE)
        gets.append(p)
        return make_response(
            200, content=RAW, headers={"Content-Type": "application/json"}
        )

    assert paper.main(["get", "json", "10.1234/a?b", "-o", str(out)]) == 0
    assert out.read_bytes() == RAW
    args = ["json", PID, "-o", str(out)]
    assert paper.main(args) == 0
    assert len(gets) == 1
    (cache,) = (tmp_path / "cache").rglob("*.json")
    cache.write_bytes(b"broken")
    assert paper.main(args) == 0
    assert cache.read_bytes() == RAW
    assert paper.main([*args, "--force-refresh"]) == 0
    assert paper.main([*args, "--no-cache"]) == 0
    assert len(gets) == 4
    assert not list(tmp_path.rglob("*.pdf"))


@pytest.mark.parametrize("status", [401, 403, 404, 503])
def test_fail_closed(api, tmp_path, status):
    @api.route("GET", "/api/papers/stored")
    def serve(req):
        return make_response(status, json_body={"detail": "denied or missing"})

    out = tmp_path / "keep"
    out.write_bytes(b"keep")
    for cmd in ("md", "json", "abstract"):
        assert paper.main(["get", cmd, PID, "-o", str(out)]) != 0
    assert len(api.requests_seen) == 3
    assert out.read_bytes() == b"keep"


def test_wrong_digest_does_not_publish(api, tmp_path):
    @api.route("GET", "/api/papers/stored")
    def serve(req):
        if "describe" in query(req):
            return make_response(200, json_body=PIN)
        return make_response(
            200, content=b"{}", headers={"Content-Type": "application/json"}
        )

    assert (
        paper.main(["json", PID, "-o", str(tmp_path / "out")])
        == blockapi.EXIT_TRANSPORT
    )
    assert not list(tmp_path.rglob("*.json"))
    assert not (tmp_path / "out").exists()


def test_abstract_prefers_registry_without_body(api, capsys):
    @api.route("GET", "/api/papers/stored")
    def serve(req):
        assert query(req) == {"id": PID, "format": "abstract"}
        return make_response(
            200,
            json_body={
                "paper_id": PID,
                "abstract": "A precise result.",
                "scope": "work",
                "source": "registry",
            },
        )

    assert paper.main(["abstract", PID]) == 0
    assert capsys.readouterr().out == "A precise result.\n"
    assert paper.main(["get", "abstract", PID, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["source"] == "registry"


@pytest.mark.parametrize("native", [True, False])
def test_abstract_fallback_uses_explicit_labels_and_provenance(api, capsys, native):
    data = RAW if native else b'{"pdf_info":[]}'

    @api.route("GET", "/api/papers/stored")
    def serve(req):
        p = query(req)
        if p["format"] == "abstract":
            return make_response(404, json_body={"code": "not_stored"})
        if p["format"] == "md":
            assert p["revision"] == REV and p["source_id"] == SOURCE
            return markdown()
        if "describe" in p:
            return make_response(
                200,
                json_body=dict(PIN, artifact_sha256=hashlib.sha256(data).hexdigest()),
            )
        return make_response(
            200, content=data, headers={"Content-Type": "application/json"}
        )

    assert paper.main(["get", "abstract", PID, "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["scope"] == "revision"
    assert body["abstract"] == ("Proof." if native else "The abstract.")
    assert body["source"] == ("mineru" if native else "markdown")


def test_legacy_server_never_gets_an_unpinned_markdown(api, tmp_path):
    @api.route("GET", "/api/papers/stored")
    def unavailable(req):
        return make_response(404, json_body=OLD)

    @api.route("GET", f"/api/papers/{PID}/parses")
    def catalog(req):
        return make_response(
            200, json_body=dict(paper_id=PID, current_revision_id=REV, parses=[PIN])
        )

    @api.route("GET", f"/api/papers/{PID}/markdown")
    def pinned(req):
        assert query(req) == dict(source_id=SOURCE, revision=REV)
        return markdown()

    @api.route("GET", f"/api/papers/{PID}/parses/{REV}/json")
    def original(req):
        return make_response(
            200, content=RAW, headers={"Content-Type": "application/json"}
        )

    out = tmp_path / "out"
    assert paper.main(["md", PID, "-o", str(out)]) == 0
    assert out.read_bytes() == MD
    assert paper.main(["json", PID, "-o", str(out)]) == 0
    assert out.read_bytes() == RAW
    assert paper.main(["md", PID, "--revision", "pr_wrong"]) != 0
    assert paper.main(["md", PID, "--legacy"]) != 0


def test_wrong_pin_rejected_before_file_write(api, tmp_path):
    @api.route("GET", "/api/papers/stored")
    def unexpected(req):
        return (
            markdown()
            if query(req)["format"] == "md"
            else make_response(200, json_body=PIN)
        )

    for kind in ("json", "md"):
        assert (
            paper.main([kind, PID, "--revision", "wrong", "-o", str(tmp_path / "out")])
            != 0
        )
    assert not (tmp_path / "out").exists()


def test_offline_has_no_http_and_handles_multiple_or_corrupt_entries(
    api, tmp_path, capsys
):
    cache = blockcache.asset_cache_path(
        tmp_path / "cache", "https://example.test", PID, "parse-json", DIGEST
    )
    cmd = ["json", PID, "--offline", "--cache-path"]
    assert paper.main(cmd) == blockapi.EXIT_NOT_FOUND
    cache.parent.mkdir(parents=True)
    cache.write_bytes(RAW)
    assert paper.main(cmd) == 0
    assert capsys.readouterr().out.strip() == str(cache)
    cache.with_name("0" * 64 + ".json").write_bytes(b"bad")
    assert paper.main(cmd) == blockapi.EXIT_USAGE
    assert paper.main([*cmd, "--sha256", DIGEST]) == 0
    cache.write_bytes(b"bad")
    assert paper.main([*cmd, "--sha256", DIGEST]) == blockapi.EXIT_TRANSPORT
    assert not api.requests_seen


def test_long_form_read_only(api, tmp_path):
    @api.route("GET", "/api/papers/stored")
    def serve(req):
        assert query(req) == {"format": "md", "id": PID}
        return markdown()

    file = tmp_path / "test.md"
    assert paper.main(["get", "markdown", PID, "--no-download", "-o", str(file)]) == 0
    assert file.read_bytes() == MD
