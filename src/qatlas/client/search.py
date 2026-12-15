"""Server-side academic search for the base qatlas-cli installation."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import replace
from typing import Any
from urllib.parse import unquote, urlsplit

import requests

from qatlas import __version__
from qatlas.client import pluginsupport
from qatlas.client.auth import get_stored_token
from qatlas.client.plugins import registry
from qatlas.client.plugins.base import CliContext

# Only rewrite a complete, unambiguous topic. Never drop unknown qualifiers,
# titles or author names. --literal also allows searching Chinese papers.
_TOPICS = {
    "量子相位估计": "quantum phase estimation",
    "量子纠错": "quantum error correction",
    "量子纠错码": "quantum error correcting codes",
    "量子机器学习": "quantum machine learning",
    "量子神经网络": "quantum neural networks",
    "量子计算": "quantum computing",
    "量子算法": "quantum algorithms",
    "量子模拟": "quantum simulation",
    "量子优化": "quantum optimization",
    "量子信息": "quantum information",
    "量子通信": "quantum communication",
    "量子纠缠": "quantum entanglement",
    "量子隐形传态": "quantum teleportation",
    "量子傅里叶变换": "quantum Fourier transform",
    "量子线性系统": "quantum linear systems",
    "量子信号处理": "quantum signal processing",
    "量子奇异值变换": "quantum singular value transformation",
    "量子振幅估计": "quantum amplitude estimation",
    "量子振幅放大": "quantum amplitude amplification",
    "量子优势": "quantum advantage",
    "哈密顿量模拟": "Hamiltonian simulation",
    "容错量子计算": "fault tolerant quantum computing",
    "表面码": "surface code",
    "表面码阈值": "surface code threshold",
    "变分量子算法": "variational quantum algorithms",
    "贫瘠高原": "barren plateaus",
}
_ARXIV = re.compile(r"(\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v\d+)?", re.I)
_DOI = re.compile(r"10\.\d{4,9}/[^\s\x00-\x1f\x7f]+")
_SOURCES = ("arxiv", "openalex", "semantic_scholar")


def _entry(query: str) -> dict[str, str]:
    """Recognize whole identifiers, including resolver URLs, never substrings."""
    text = query.strip()
    if re.match(r"https?://", text, re.I) and not re.search(r"[\s\x00-\x1f\x7f]", text):
        try:
            url = urlsplit(text)
            path = unquote(url.path.lstrip("/"), errors="strict")
        except ValueError:
            return {"text": query}
        if url.netloc.lower() in {"doi.org", "dx.doi.org"} and _DOI.fullmatch(path):
            return {"doi": path.lower()}
        if url.netloc.lower() in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            match = re.fullmatch(r"(?:abs|pdf|html)/(.+?)(?:\.pdf)?/?", path, re.I)
            if match and (aid := _ARXIV.fullmatch(match[1])):
                return {"arxiv_id": aid[1]}
    doi = re.sub(r"^doi:\s*", "", text, flags=re.I)
    if _DOI.fullmatch(doi):
        return {"doi": doi.lower()}
    if aid := _ARXIV.fullmatch(re.sub(r"^arxiv:\s*", "", text, flags=re.I)):
        return {"arxiv_id": aid[1]}
    return {"text": query}


def _parser(mode: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="qatlas search" + (" " + mode if mode else ""),
        description="Search papers by topic, DOI, arXiv or QA ID. No download is started.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  qatlas search quantum phase estimation --limit 5
  qatlas search https://arxiv.org/abs/2302.02454 --json
  qatlas search 量子纠错 --sources arxiv,openalex
  qatlas search multi "surface code" --sources arxiv,crossref
  qatlas search survey "surface code" --year-from 2022 --sort citations
  qatlas search "quantum simulation" --ids

Use --direct with the optional qatlas-search plugin for local backends.""",
    )
    p.add_argument("query", nargs="*", help="topic or identifier (quotes optional)")
    p.add_argument("--version", action="version", version="qatlas-cli " + __version__)
    p.add_argument(
        "--sources",
        "--tools",
        action="append",
        metavar="NAMES",
        help="comma-separated sources, e.g. arxiv,openalex,catalog (metered in fused mode)",
    )
    p.add_argument(
        "--limit",
        "-n",
        "--max-results",
        type=int,
        metavar="N",
        help="result limit, per source for multi (default 10, survey 25)",
    )
    p.add_argument("--top", type=int, help="show the first N results")
    p.add_argument("--literal", action="store_true", help="keep Chinese terms as typed")
    p.add_argument(
        "--timeout", "--request-timeout", type=float, default=45, metavar="SECONDS"
    )
    p.add_argument("--server", help="override the configured server URL for this query")
    p.add_argument("--token", help=argparse.SUPPRESS)  # legacy plugin option
    out = p.add_mutually_exclusive_group()
    out.add_argument(
        "--json", action="store_true", help="emit structured results as JSON"
    )
    out.add_argument(
        "--ids", action="store_true", help="one unique QuantumAtlas paper ID per line"
    )
    p.add_argument(
        "-v", "--verbose", action="store_true", help="include abstracts and diagnostics"
    )
    if mode != "multi":
        p.add_argument(
            "--agent",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="opt in to an AI summary or survey planning (metered)",
        )
    if mode == "survey":
        p.add_argument(
            "--query",
            dest="queries",
            action="append",
            help="retrieval query, repeatable",
        )
        p.add_argument("--author", dest="authors", action="append")
        p.add_argument("--venue", dest="venues", action="append")
        p.add_argument("--year-from", type=int)
        p.add_argument("--year-to", type=int)
        p.add_argument("--min-citations", type=int)
        p.add_argument("--sort", choices=["relevance", "newest", "citations"])
    return p


def _request(
    p: argparse.ArgumentParser, mode: str, args: argparse.Namespace
) -> tuple[str, dict]:
    query = " ".join(args.query).strip()
    if not query:
        p.error("enter a topic, DOI or arXiv ID")
    cap = 100 if mode == "survey" else 50
    if any(n is not None and not 1 <= n <= cap for n in (args.limit, args.top)):
        p.error(f"result counts must be between 1 and {cap}")
    if not 0 < args.timeout <= 600:
        p.error("timeout must be between 0 and 600 seconds")
    limit = args.limit or args.top or (25 if mode == "survey" else 10)
    payload: dict[str, Any] = {"max_results": limit}
    if args.sources:
        names = [n.strip().lower() for group in args.sources for n in group.split(",")]
        if not all(re.fullmatch(r"[a-z0-9_-]+", name) for name in names):
            p.error("provide sources as comma-separated names")
        payload["sources"] = list(dict.fromkeys(names))
        if len(payload["sources"]) > 32:
            p.error("at most 32 sources are supported")
    if not args.literal and query in _TOPICS:
        print(
            f"# {query} → {_TOPICS[query]}  (--literal to keep original)",
            file=sys.stderr,
        )
        query = _TOPICS[query]
    if mode == "survey":
        years = (args.year_from, args.year_to)
        if any(y is not None and not 1600 <= y <= 2100 for y in years):
            p.error("years must be in 1600..2100")
        if all(years) and args.year_from > args.year_to:
            p.error("--year-from must not exceed --year-to")
        if args.min_citations is not None and args.min_citations < 0:
            p.error("--min-citations cannot be negative")
        if args.queries and len(args.queries) > 6:
            p.error("at most 6 retrieval queries are supported")
        payload.setdefault("sources", list(_SOURCES))
        payload.update(goal=query, agentic=args.agent)
        if args.queries:
            payload["queries"] = args.queries
        keys = ("authors", "venues", "year_from", "year_to", "min_citations", "sort")
        rules = {k: vars(args)[k] for k in keys if vars(args)[k] is not None}
        if rules:
            payload["rules"] = rules
        return "/api/search/survey", payload

    if re.fullmatch(r"qa_[0-9a-z]{26}", query):
        if mode or args.agent or args.sources:
            p.error("use a plain 'qatlas search qa_…' for an exact catalog lookup")
        return "/api/papers/" + query, {}
    entry = _entry(query)
    if mode == "multi":
        # The multi endpoint accepts text and DOI only.
        if "arxiv_id" in entry:
            p.error("use 'qatlas search ID' without multi for exact arXiv lookup")
        payload.setdefault("sources", list(_SOURCES))
        return "/api/search/multi", {**entry, **payload}
    payload.update(entry)
    if args.sources or args.agent:
        return "/api/search/agentic", {**payload, "agent": args.agent}
    # Give exact titles a chance even when the caller wants just one result.
    # This is a single request, bounded by the standard ten-result page.
    if "text" in entry:
        payload["max_results"] = max(10, limit)
    return "/api/search", payload


def _rank_text(data: dict, query: str, limit: int) -> None:
    """Promote exact titles and complete phrases, keeping provider order on ties."""

    def words(value: str) -> str:
        return " ".join(re.findall(r"\w+", value.casefold()))

    target = words(query)

    def priority(row: dict) -> tuple[int, int]:
        title = words(_text(row["hit"].get("title")))
        if title == target:
            # Same-titled preprints, chapters and commentaries can all score 1.
            year = row["hit"].get("year")
            return 0, year if isinstance(year, int) and year > 0 else 9999
        if target and f" {target} " in f" {title} ":
            return 1, 0
        return 2, 0

    unique = []
    seen = set()
    for row in sorted(data["results"], key=priority):
        key = row.get("paper_id")
        if key:
            if not isinstance(key, str):
                raise ValueError("invalid paper id")
            if key in seen:
                continue
            seen.add(key)
        unique.append(row)
    data["results"] = unique[:limit]
    data["candidates"] = (data.get("candidates") or [])[: max(0, limit - len(unique))]


def _catalog_result(record: dict) -> dict:
    if not record.get("paper_id"):
        raise ValueError("missing paper id")
    hit = {
        k: record[k] for k in ("title", "authors", "arxiv_id", "doi") if record.get(k)
    }
    hit.update(source="catalog", year=_text(record.get("publication_date"))[:4])
    return {"results": [{"paper_id": record["paper_id"], "hit": hit}], "candidates": []}


def _groups(data: dict, mode: str) -> dict[str, list[dict]]:
    """Group the three response shapes without losing unanchored candidates."""
    raw = data.get("hits" if mode == "survey" else "results")
    if mode == "multi":
        if not isinstance(raw, dict):
            raise ValueError("expected per-source results")
        groups = {name: [] if rows is None else rows for name, rows in raw.items()}
    elif mode == "survey":
        groups = {"": raw}
    else:
        if not isinstance(raw, list) or not all(
            isinstance(r, dict) and isinstance(r.get("hit"), dict) for r in raw
        ):
            raise ValueError("expected ranked results")
        groups = {
            "": [{**row["hit"], **row} for row in raw],
            "Candidates": data.get("candidates") or [],
        }
    for rows in groups.values():
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("invalid hit list")
    return groups


def _text(value: Any) -> str:
    # A remote title or abstract may contain terminal control characters.
    return " ".join(
        "".join(c for c in str(value or "") if c.isprintable() or c.isspace()).split()
    )


def _print_hit(row: dict, n: int, base: str, verbose: bool) -> None:
    paper_id = _text(row.get("paper_id"))
    print(f"{n:2}. {_text(row.get('title')) or '(untitled)'}")
    authors = row.get("authors")
    by = ""
    if isinstance(authors, list):
        by = ", ".join(_text(a) for a in authors[:3]) + (
            " et al." if len(authors) > 3 else ""
        )
    fields = [
        by,
        _text(row.get("year")),
        _text(row.get("venue")),
        _text(row.get("source")),
    ]
    if row.get("citations") is not None:
        fields.append(f"{_text(row['citations']) or '0'} citations")
    if any(fields):
        print("    " + " · ".join(filter(None, fields)))
    ids = [
        label + _text(row.get(key))
        for label, key in (("doi:", "doi"), ("arXiv:", "arxiv_id"))
        if row.get(key)
    ]
    if row.get("has_pdf"):
        ids.append("PDF")
    if row.get("has_md"):
        ids.append("Markdown")
    if ids:
        print("    " + " · ".join(ids))
    link = _text(row.get("url"))
    if paper_id:
        link = f"{base.rstrip('/')}/zh/papers/{paper_id}"
    elif not link and row.get("doi"):
        link = "https://doi.org/" + _text(row["doi"])
    elif not link and row.get("arxiv_id"):
        link = "https://arxiv.org/abs/" + _text(row["arxiv_id"])
    if link.startswith(("https://", "http://")):
        print("    " + link)
    if verbose and row.get("abstract"):
        print("    " + _text(row["abstract"]))


def _display(args: argparse.Namespace, mode: str, base: str, data: dict) -> int:
    groups = _groups(data, mode)
    errors = data.get("errors") or {}
    if not isinstance(errors, dict):
        raise ValueError("invalid search errors")
    found = any(groups.values())
    if errors:
        print(
            "# warning: search failed for " + ", ".join(map(_text, errors)),
            file=sys.stderr,
        )
        if "agent" in errors and found:
            print(
                "# AI summary unavailable. Paper results are still available.",
                file=sys.stderr,
            )
        if args.verbose:
            for name, detail in errors.items():
                print(f"# {_text(name)}: {_text(detail)[:250]}", file=sys.stderr)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.ids:
        ids = dict.fromkeys(
            row["paper_id"]
            for rows in groups.values()
            for row in rows[: args.top]
            if row.get("paper_id")
        )
        for paper_id in ids:
            print(_text(paper_id))
        if found and not ids:
            print(
                "# No QuantumAtlas IDs. Omit --ids to see candidates.", file=sys.stderr
            )
    else:
        if data.get("conclusion"):
            print(_text(data["conclusion"]), end="\n\n")
        for name, rows in groups.items():
            if not rows:
                continue
            if name:
                print(f"\n{_text(name)} ({len(rows[: args.top])})")
            for index, row in enumerate(rows[: args.top], 1):
                _print_hit(row, index, base, args.verbose)
        if not found and not errors:
            print(
                "No matches. Try a shorter title, an English phrase, a DOI or an arXiv ID."
            )
    if (args.verbose or getattr(args, "agent", False)) and data.get("usage"):
        print("# usage: " + json.dumps(data["usage"]), file=sys.stderr)
    return int(bool(errors) and not found)


def _context(args: argparse.Namespace, p: argparse.ArgumentParser) -> CliContext:
    ctx = registry.build_cli_context()
    if args.server and args.server.rstrip("/") != ctx.server_base_url.rstrip("/"):
        base = args.server.rstrip("/")
        try:
            url = urlsplit(base)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username is not None
                or url.query
                or url.fragment
            ):
                raise ValueError
        except ValueError:
            p.error(
                "use a valid http(s) server URL without credentials, query or fragment"
            )
        # An override must never silently receive the configured host's PAT.
        token = get_stored_token(base) if url.scheme == "https" else ""
        ctx = replace(ctx, server_base_url=base, token=token, insecure=False)
    if args.token:
        ctx = replace(ctx, token=args.token)
    if not ctx.server_base_url or not ctx.token:
        p.error(
            "sign in first: qatlas config set server_url https://qatlas.chenzhaoyun.com "
            "and then qatlas auth login (papers:read)"
        )
    return ctx


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    mode = argv.pop(0) if argv and argv[0] in {"multi", "survey"} else ""
    p = _parser(mode)
    # Keep local provider execution and scoring in the optional plugin.
    if not mode and any(
        flag in argv
        for flag in ("--direct", "--list-scoring-capabilities", "--list-tools")
    ):
        spec = registry.top_level_commands().get("search")
        if spec:
            return registry.invoke(spec, registry.build_cli_context(), argv)
        if "--list-tools" in argv:
            print("Common server sources (availability varies by server):")
            print(
                "arxiv openalex semantic_scholar crossref catalog pubmed europepmc dblp doaj openaire rag"
            )
            return 0
        p.error(
            "local execution requires the optional qatlas-search plugin; omit --direct for server search"
        )
    args = p.parse_intermixed_args(argv)
    path, payload = _request(p, mode, args)
    ctx = _context(args, p)
    method = "POST" if payload else "GET"
    if args.verbose:
        print(f"# {method} {path}", file=sys.stderr)
    try:
        response = pluginsupport.server_request(
            ctx, method, path, json=payload or None, timeout=args.timeout
        )
    except requests.Timeout:
        print(
            "Search timed out. Try --timeout 90 or select fewer sources.",
            file=sys.stderr,
        )
        return 1
    except requests.RequestException as exc:
        print(
            f"Search failed ({type(exc).__name__}). Check your server_url and connection.",
            file=sys.stderr,
        )
        return 1
    if not response.ok:
        print(pluginsupport.format_api_error(response), file=sys.stderr)
        if response.status_code == 403:
            print(
                "Check the papers:read scope and sign in with a user account.",
                file=sys.stderr,
            )
        if response.status_code in (429, 502, 503) and path != "/api/search":
            print(
                "Try a plain 'qatlas search QUERY' without --agent or source filters.",
                file=sys.stderr,
            )
        return 1
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        if method == "GET":
            data = _catalog_result(data)
        if path == "/api/search" and "text" in payload:
            _groups(data, mode)  # validate the wire format before ranking
            _rank_text(data, payload["text"], args.limit or args.top or 10)
        return _display(args, mode, ctx.server_base_url, data)
    except ValueError:
        print(
            "Invalid search response. Check server_url and the server version.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
