"""Read existing derivatives only. Never use a lazy acquisition endpoint."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from urllib.parse import urlencode

from qatlas.client import blockapi, blockcache, blocks
from qatlas.client._common import add_common_http_args, base_url_from_args

_ENDPOINT = "/api/papers/stored"


def _invalid(message: str) -> blockapi.ApiError:
    return blockapi.ApiError(
        message, kind="bad_content", exit_code=blockapi.EXIT_TRANSPORT
    )


def _absent(message: str) -> blockapi.ApiError:
    return blockapi.ApiError(
        message, kind="not_found", exit_code=blockapi.EXIT_NOT_FOUND
    )


def _old_service(exc: blockapi.ApiError) -> bool:
    return (
        exc.status == 404
        and isinstance(exc.body, dict)
        and exc.body.get("detail") == f"no GET handler for {_ENDPOINT}"
    )


def _old_pin(args, base: str, params: dict) -> tuple[dict, str]:
    """0.39.0 has immutable originals. Never retry unpinned /markdown."""
    if params.get("legacy"):
        raise _absent("Legacy export requires a server with /api/papers/stored.")
    listing = blocks.fetch_parses(args, base)
    pid = listing.get("paper_id")
    if not isinstance(pid, str) or not re.fullmatch(r"qa_[0-9a-z]+", pid):
        raise _invalid("Invalid canonical paper id in parse list.")
    rows = blocks._list_items(listing, "parses", "parse list")
    source = params.get("source_id")
    revision = params.get("revision")
    version = params.get("version")
    ref = args.paper_id.lower()
    if re.fullmatch(r"(?:arxiv:)?(?:[a-z.-]+/\d{7}|\d{4}\.\d{4,5}|\d{7})v\d+", ref):
        explicit = ref[ref.rindex("v") :]
        if version and version.lstrip("v") != explicit[1:]:
            raise ValueError("Conflicting arXiv versions.")
        version = explicit
    if version:
        wanted = "v" + version.removeprefix("v")
        sources = blocks._source_items(blocks.fetch_sources(args, base))
        candidates = {
            s.get("source_id")
            for s in sources
            if re.fullmatch(
                r"arxiv:(?:.*\d)?" + re.escape(wanted), str(s.get("origin", ""))
            )
        }
        rows = [r for r in rows if r.get("source_id") in candidates]
    if source:
        rows = [r for r in rows if r.get("source_id") == source]
    if revision:
        rows = [r for r in rows if r.get("revision_id") == revision]
    else:
        current = [
            r
            for r in rows
            if r.get("revision_id") == listing.get("current_revision_id")
        ]
        if current or not (source or version):
            rows = current
    if len(rows) != 1:
        raise _absent(
            "No unique stored parse. Use paper parse-list and --revision. No PDF requested."
        )
    row = dict(rows[0], paper_id=pid)
    rev = row.get("revision_id")
    if not isinstance(rev, str) or not re.fullmatch(r"[\w-]+", rev):
        raise _invalid("Invalid parse revision.")
    return row, f"/api/papers/{pid}/parses/{rev}"


def _json_bytes(args, base: str, params: dict) -> tuple[bytes, dict]:
    try:
        meta = blockapi.get_json(
            args,
            _ENDPOINT,
            params={**params, "describe": "1"},
            what="stored parse identity",
            base_url=base,
        )
    except blockapi.ApiError as exc:
        if not _old_service(exc):
            raise
        meta, root = _old_pin(args, base, params)
        path = root + "/json"
    else:
        # Keep the exact revision across a change to the current pointer.
        path = (
            _ENDPOINT
            + "?"
            + urlencode(
                {
                    "format": "json",
                    "id": meta.get("paper_id"),
                    "source_id": meta.get("source_id"),
                    "revision": meta.get("revision_id"),
                }
            )
        )
    for key in ("paper_id", "revision_id", "source_id", "artifact_sha256"):
        if not isinstance(meta.get(key), str) or not meta[key]:
            raise _invalid(f"Missing parse identity field {key}.")
    for option, field in (("revision", "revision_id"), ("source_id", "source_id")):
        if params.get(option) and params[option] != meta[field]:
            raise _invalid(f"Server substituted another {field}.")
    data, _ = blockcache.cached_download(
        args,
        base_url=base,
        paper_id=meta["paper_id"],
        kind="parse-json",
        sha256=meta["artifact_sha256"],
        url_path=path,
        what="stored MinerU JSON",
        expected_content_prefixes=("application/json",),
        force_refresh=getattr(args, "force_refresh", False),
        use_cache=not getattr(args, "no_cache", False),
        log=lambda msg: print(msg, file=sys.stderr),
    )
    return data, meta


def _markdown(args, base: str, params: dict) -> tuple[bytes, dict]:
    try:
        data, response = blockapi.download_bytes(
            args,
            _ENDPOINT,
            what="stored Markdown",
            base_url=base,
            params=params,
            expected_content_prefixes=("text/markdown",),
        )
    except blockapi.ApiError as exc:
        if not _old_service(exc):
            raise
        pin, _ = _old_pin(args, base, params)
        if not pin.get("source_id"):
            raise _invalid("No pinned source for this Markdown.")
        # 0.39.0 rejects missing pinned content instead of starting acquisition.
        params = {"source_id": pin["source_id"], "revision": pin["revision_id"]}
        data, response = blockapi.download_bytes(
            args,
            f"/api/papers/{pin['paper_id']}/markdown",
            params=params,
            base_url=base,
            what="pinned Markdown",
            expected_content_prefixes=("text/markdown",),
        )
    h = response.headers
    meta = {
        "paper_id": h.get("X-QAtlas-Paper-Id"),
        "source_id": h.get("X-QAtlas-Source-Id"),
        "revision_id": h.get("X-QAtlas-Parse-Revision"),
    }
    sha = h.get("X-QAtlas-Sha256")
    if params.get("legacy"):
        if h.get("X-QAtlas-Legacy") != "unverified":
            raise _invalid("Legacy export was not identified.")
        print(
            "Historical Markdown, not verified against a frozen PDF.", file=sys.stderr
        )
    elif (
        not all(meta.values())
        or params.get("revision", meta["revision_id"]) != meta["revision_id"]
        or params.get("source_id", meta["source_id"]) != meta["source_id"]
    ):
        raise _invalid("Unexpected Markdown source or revision.")
    if not data or hashlib.sha256(data).hexdigest() != sha:
        raise _invalid("Stored Markdown hash mismatch.")
    return data, meta


def _mineru_abstract(data: bytes) -> str:
    """Read only explicitly labelled native MinerU abstract blocks."""
    try:
        obj = json.loads(data)
        parts = []
        for page in obj.get("pdf_info", []):
            for block in page.get("para_blocks", []):
                if block.get("type") != "abstract":
                    continue
                lines = [
                    "".join(s.get("content", "") for s in line["spans"]).strip()
                    for line in block["lines"]
                ]
                parts.append(" ".join(lines).strip())
        return "\n\n".join(parts).strip()
    except (ValueError, KeyError, AttributeError, TypeError):
        return ""


def _abstract(args, base: str, params: dict) -> bytes:
    try:
        body = blockapi.get_json(
            args, _ENDPOINT, params=params, base_url=base, what="abstract"
        )
    except blockapi.ApiError as exc:
        if not (
            _old_service(exc)
            or (
                exc.status == 404
                and isinstance(exc.body, dict)
                and exc.body.get("code") == "not_stored"
            )
        ):
            raise
        data, meta = _json_bytes(args, base, {**params, "format": "json"})
        text = _mineru_abstract(data)
        origin = "mineru"
        if not text:
            data, _ = _markdown(
                args,
                base,
                {
                    "id": meta["paper_id"],
                    "format": "md",
                    "source_id": meta["source_id"],
                    "revision": meta["revision_id"],
                },
            )
            match = re.search(
                r"(?im)^#{1,6}[ \t]+(?:abstract|摘要)[ \t]*[:：]?[ \t]*\r?\n"
                r"([\s\S]{1,8000}?)(?=^#{1,6}[ \t]+|^[ \t]*(?:key[ \t]*words?|关键词)[ \t]*[:：]|\Z)",
                data.decode("utf-8"),
            )
            if not match or not match[1].strip():
                raise _absent("No explicit abstract in the registry or stored parse.")
            text, origin = match[1].strip(), "markdown"
        body = {k: meta[k] for k in ("paper_id", "source_id", "revision_id")}
        body.update(abstract=text, source=origin, scope="revision")
        print(
            f"Abstract from stored {origin} ({meta['revision_id']}).", file=sys.stderr
        )
    if not isinstance(body.get("abstract"), str) or not body["abstract"].strip():
        raise _invalid("Missing abstract text.")
    text = (
        json.dumps(body, ensure_ascii=False, indent=2)
        if args.json
        else body["abstract"]
    )
    return (text.rstrip() + "\n").encode()


def _cached_json(args, base: str):
    """Offline reads name already downloaded data, never assert it is current."""
    root = blockcache.resolve_cache_root()
    if not re.fullmatch(r"qa_[a-z0-9]+", args.paper_id):
        raise ValueError("--offline requires a canonical qa_ id.")
    if not args.sha256:
        directory = blockcache.asset_cache_path(
            root, base, args.paper_id, "parse-json", "0" * 64
        ).parent
        files = [
            p for p in directory.glob("*.json") if re.fullmatch(r"[0-9a-f]{64}", p.stem)
        ]
        if not files:
            raise _absent("No verified JSON in the local cache.")
        if len(files) != 1:
            raise ValueError(
                f"Multiple cached revisions. Choose --sha256 from {directory}."
            )
        args.sha256 = files[0].stem
    path = blockcache.asset_cache_path(
        root, base, args.paper_id, "parse-json", args.sha256
    )
    if not path.is_file():
        raise _absent("Requested JSON is not cached.")
    data = path.read_bytes()
    if blockapi.sha256_hex(data) != args.sha256:
        raise _invalid("Cached JSON is corrupt. Run without --offline to refresh it.")
    print(f"Offline copy, current revision not checked: {path}", file=sys.stderr)
    return data, path


def main(kind: str, argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog=f"qatlas paper get {kind}",
        description="Read stored data only. No PDF download, acquisition or conversion.",
    )
    p.add_argument("paper_id", help="qa_ id, arXiv id or DOI")
    blocks._output_arg(p)
    add_common_http_args(p)
    if kind == "abstract":
        p.add_argument(
            "--json", action="store_true", help="Include provenance and scope."
        )
    else:
        p.add_argument("--revision", help="Pin this immutable parse revision.")
        p.add_argument(
            "--source", "--source-id", dest="source_id", help="Pin a source."
        )
        p.add_argument("--version", metavar="vN", help="Pin an arXiv version.")
        if kind == "json":
            blocks._cache_args(p)
            p.add_argument(
                "--cache-path",
                action="store_true",
                help="Print the verified local file path instead of its contents.",
            )
            p.add_argument(
                "--offline",
                action="store_true",
                help="Only read locally cached JSON for a canonical qa_ id. Does not check the current server revision.",
            )
            p.add_argument(
                "--sha256",
                help="Select a hash when multiple revisions are cached offline.",
            )
        else:
            p.add_argument(
                "--legacy",
                action="store_true",
                help="Explicitly export older unverified Markdown.",
            )
    args = p.parse_args(argv)
    args.paper_id = args.paper_id.strip()
    if not args.paper_id or args.paper_id in (".", ".."):
        p.error("paper id is required")
    if (
        kind != "abstract"
        and args.version is not None
        and not re.fullmatch(r"v?[1-9]\d*", args.version)
    ):
        p.error("--version must be a positive arXiv version")
    if kind == "json":
        if args.offline and (
            args.no_cache
            or args.force_refresh
            or args.source_id
            or args.version
            or args.revision
        ):
            p.error("--offline selects cached bytes by hash, not by online options")
        if args.sha256 and not args.offline:
            p.error("--sha256 requires --offline")
        if args.no_cache and (args.cache_path or args.force_refresh):
            p.error("--no-cache conflicts with --cache-path and --force-refresh")
        if args.cache_path and args.output:
            p.error("--cache-path conflicts with --output")
    if kind == "md" and args.legacy and (args.revision or args.source_id):
        p.error("--legacy cannot be combined with immutable pins")
    params = {"id": args.paper_id, "format": kind}
    for k in ("source_id", "revision", "version", "legacy"):
        value = getattr(args, k, None)
        if value is not None and value is not False:
            params[k] = "1" if value is True else value

    def run(args):
        base = base_url_from_args(args)
        if kind == "md":
            data, _ = _markdown(args, base, params)
        elif kind == "json":
            if args.offline:
                data, path = _cached_json(args, base)
            else:
                data, meta = _json_bytes(args, base, params)
                path = blockcache.asset_cache_path(
                    blockcache.resolve_cache_root(),
                    base,
                    meta["paper_id"],
                    "parse-json",
                    meta["artifact_sha256"],
                )
            if args.cache_path:
                if not path.is_file() or (
                    not args.offline
                    and blockapi.sha256_hex(path.read_bytes())
                    != meta["artifact_sha256"]
                ):
                    raise _invalid("No verified cache file was published.")
                print(path)
                return 0
        else:
            data = _abstract(args, base, params)
        blockcache.stream_out(data, args.output)
        return 0

    try:
        return blockapi.run_cli(run, args)
    except OSError as exc:
        print(f"File error: {exc}", file=sys.stderr)
        return blockapi.EXIT_TRANSPORT
