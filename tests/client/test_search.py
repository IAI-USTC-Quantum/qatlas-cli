"""Offline server-mode tests: no private plugin, network, or user config needed."""

import json

import pytest
import requests

from qatlas.client import search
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


@pytest.mark.parametrize(
    "query, expected",
    [
        ("https://doi.org/10.1234%2FABC?x=y#fig", {"doi": "10.1234/abc"}),
        ("doi:10.1234/abc.a(1)", {"doi": "10.1234/abc.a(1)"}),
        ("arXiv:2302.02454v2", {"arxiv_id": "2302.02454"}),
        ("quant-ph/9508027", {"arxiv_id": "quant-ph/9508027"}),
        ("https://arxiv.org/pdf/2302.02454v3.pdf", {"arxiv_id": "2302.02454"}),
        ("https://arxiv.org/abs/quant-ph/9508027v1", {"arxiv_id": "quant-ph/9508027"}),
        ("cites 10.1234/abc", {"text": "cites 10.1234/abc"}),
        ("https://fake.test/10.1234/a", {"text": "https://fake.test/10.1234/a"}),
    ],
)
def test_identifiers_are_whole_queries(api, query, expected):
    calls = api({"results": []})
    assert search.main([query]) == 0
    assert calls[0][1:] == ("POST", "/api/search", {**expected, "max_results": 10})


def test_qa_identifier_lookup(api, capsys):
    calls = api({"paper_id": ID, "title": "Quantum", "publication_date": "2020-01-05"})
    assert search.main([ID, "--json"]) == 0
    assert calls[0][1:] == ("GET", "/api/papers/" + ID, None)
    assert json.loads(capsys.readouterr().out)["results"][0]["hit"]["year"] == "2020"


def test_search_prioritises_exact_titles_and_collapses_duplicates(api, capsys):
    calls = api(
        {
            "results": [
                {"hit": {"title": "Extending quantum search"}, "paper_id": "other"},
                {"hit": {"title": "Quantum Search!"}, "paper_id": ID},
                {"hit": {"title": "Quantum search"}, "paper_id": ID},
            ]
        }
    )
    assert search.main(["quantum", "search", "--limit", "1", "--json"]) == 0
    assert len(calls) == 1 and calls[0][3]["text"] == "quantum search"
    assert [r["paper_id"] for r in json.loads(capsys.readouterr().out)["results"]] == [
        ID
    ]


def test_chinese_topics_are_transparent_and_opt_out(api, capsys):
    calls = api({"results": []})
    assert search.main(["量子纠错", "--json"]) == 0
    result = capsys.readouterr()
    assert "quantum error correction" in result.err
    assert json.loads(result.out)["results"] == []
    assert search.main(["量子纠错", "--literal"]) == 0
    assert search.main(["量子纠错 综述"]) == 0
    assert [call[3]["text"] for call in calls] == [
        "quantum error correction",
        "量子纠错",
        "量子纠错 综述",
    ]


def test_sources_preserved_and_agent_is_opt_in(api, capsys):
    calls = api(
        {
            "results": [],
            "candidates": [
                {"title": "Unregistered", "url": "https://example.test/paper"}
            ],
            "errors": {"arxiv": "timeout"},
        }
    )
    assert (
        search.main(
            ["topic", "--tools", "arxiv, OpenAlex", "--sources", "arxiv", "-n", "4"]
        )
        == 0
    )
    out = capsys.readouterr()
    assert "Unregistered" in out.out and "https://example.test/paper" in out.out
    assert "arxiv" in out.err
    assert calls[0][2:] == (
        "/api/search/agentic",
        {
            "text": "topic",
            "sources": ["arxiv", "openalex"],
            "max_results": 4,
            "agent": False,
        },
    )
    assert search.main(["topic", "--agent"]) == 0
    assert calls[-1][3]["agent"] is True


def test_multi_survey_and_ids(api, capsys):
    hit = {"paper_id": ID, "title": "test"}
    calls = api({"results": {"a": [hit], "b": [hit]}})
    assert search.main(["multi", "topic", "--ids"]) == 0
    assert capsys.readouterr().out == ID + "\n"
    assert calls[0][2] == "/api/search/multi" and calls[0][3]["sources"]
    api({"hits": [hit]})
    assert (
        search.main(
            [
                "survey",
                "surface",
                "code",
                "--author",
                "Ada",
                "--year-from",
                "2022",
                "--sort",
                "citations",
            ]
        )
        == 0
    )
    assert calls[-1][2] == "/api/search/survey"
    assert calls[-1][3]["rules"] == {
        "authors": ["Ada"],
        "year_from": 2022,
        "sort": "citations",
    }
    assert calls[-1][3]["agentic"] is False


@pytest.mark.parametrize(
    "args",
    [
        [],
        [" "],
        ["q", "--limit", "0"],
        ["q", "--sources", ","],
        ["q", "--limit", "51"],
        ["q", "--timeout", "nan"],
        ["survey", "q", "--year-from", "2025", "--year-to", "2020"],
    ],
)
def test_usage_errors_do_not_send_requests(api, args):
    calls = api({})
    with pytest.raises(SystemExit, match="2"):
        search.main(args)
    assert not calls


def test_override_never_reuses_configured_secret(context, api, monkeypatch):
    calls = api({"results": []})
    monkeypatch.setattr(search, "get_stored_token", lambda url: "")
    with pytest.raises(SystemExit, match="2"):
        search.main(["q", "--server", "https://another.test"])
    assert not calls
    assert (
        search.main(["q", "--server", "https://another.test", "--token", "override"])
        == 0
    )
    assert calls[0][0].token == "override"


def test_failure_vs_empty(api, capsys):
    api({"results": [], "errors": {"arxiv": "timeout"}})
    assert search.main(["q"]) == 1
    assert "No matches" not in capsys.readouterr().out
    api({"results": []})
    assert search.main(["q"]) == 0
    assert "No matches" in capsys.readouterr().out
    api({"results": [{}]})
    assert search.main(["q"]) == 1
    api({"detail": "expired"}, 401)
    assert search.main(["q"]) == 1
    assert "auth login" in capsys.readouterr().err


def test_optional_plugin_receives_direct_only(api, monkeypatch):
    spec = CommandSpec(handler=lambda ctx, args: 7, summary="test")
    monkeypatch.setattr(search.registry, "top_level_commands", lambda: {"search": spec})
    calls = api({"results": []})
    assert search.main(["q", "--direct"]) == 7
    assert not calls
    assert search.main(["q"]) == 0
    assert len(calls) == 1


def test_older_exact_title_before_same_named_commentary(api, capsys):
    api(
        {
            "results": [
                {"hit": {"title": "A paper", "year": 2025}, "paper_id": "later"},
                {"hit": {"title": "A paper"}, "paper_id": "missing"},
                {"hit": {"title": "A PAPER", "year": 2017}, "paper_id": ID},
            ]
        }
    )
    assert search.main(["A paper", "--limit", "1", "--ids"]) == 0
    assert capsys.readouterr().out.strip() == ID
