"""Offline server-mode tests: no private plugin, network, or user config needed."""

import json

import pytest
import requests

from qatlas import cli
from qatlas.client import discovery as search
from qatlas.client.plugins.base import CliContext, CommandSpec

ID = "qa_01m0qvdxaf5jbmsjs9rpbn6wjg"


@pytest.fixture
def context(monkeypatch):
    ctx = CliContext(server_base_url="https://atlas.test", token="fixture")
    monkeypatch.setattr(search.registry, "build_cli_context", lambda: ctx)
    monkeypatch.setattr(search.registry, "top_level_commands", lambda: {})
    return ctx


@pytest.fixture
def api(context, monkeypatch):
    calls = []

    def setup(body, status=200):
        def respond(ctx, method, path, **kwargs):
            calls.append((ctx, method, path, kwargs["json"]))
            resp = requests.Response()
            resp.status_code = status
            resp._content = json.dumps(body).encode()
            return resp

        monkeypatch.setattr(search.pluginsupport, "server_request", respond)
        return calls

    return setup


def test_override_never_reuses_configured_secret(context, api, monkeypatch):
    calls = api({"results": []})
    monkeypatch.setattr(search, "get_stored_token", lambda url: "")
    assert cli.main(["search", "q", "--server", "https://another.test"]) == 2
    assert not calls
    assert (
        cli.main(
            ["search", "q", "--server", "https://another.test", "--token", "override"]
        )
        == 0
    )
    assert calls[0][0].token == "override"


def test_optional_plugin_receives_direct_only(api, monkeypatch):
    spec = CommandSpec(handler=lambda ctx, args: 7, summary="test")
    monkeypatch.setattr(search.registry, "top_level_commands", lambda: {"search": spec})
    calls = api({"results": []})
    assert cli.main(["search", "q", "--direct"]) == 7
    assert not calls
    assert cli.main(["search", "q"]) == 0
    assert len(calls) == 1


def test_credential_and_transport_wiring(api, capsys):
    calls = api({"results": []})
    assert cli.main(["search", "quantum error correction"]) == 0
    assert calls[0][0].token == "fixture"
    assert calls[0][2] == "/api/search"
    api({"detail": "expired"}, 401)
    assert cli.main(["search", "q"]) == 1
    assert "auth login" in capsys.readouterr().err


def test_match_dispatch_handles_typed_ids(api, capsys):
    calls = api(
        {"results": [{"input": "1706.03762", "matched": True, "qatlas_id": ID}]}
    )
    assert cli.main(["match", "1706.03762", "--ids", "--strict"]) == 0
    assert calls[0][2:] == ("/api/papers/match", {"inputs": ["1706.03762"]})
    assert capsys.readouterr().out.strip() == ID
