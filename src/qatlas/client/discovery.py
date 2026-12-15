"""Connect the standalone discovery commands to the host's HTTP and auth policy."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

import requests
from qatlas_discovery import RequestError, match, search

from qatlas import __version__
from qatlas.client import pluginsupport
from qatlas.client.auth import get_stored_token
from qatlas.client.plugins import registry
from qatlas.client.plugins.base import CliContext


@dataclass(frozen=True)
class _Transport:
    ctx: CliContext

    @property
    def base_url(self) -> str:
        return self.ctx.server_base_url

    def request(
        self, method: str, path: str, *, json: dict | None, timeout: float
    ) -> dict:
        try:
            response = pluginsupport.server_request(
                self.ctx, method, path, json=json, timeout=timeout
            )
        except requests.Timeout as exc:
            raise RequestError("Request timed out. Try --timeout 90.") from exc
        except requests.RequestException as exc:
            raise RequestError(
                f"{type(exc).__name__}. Check your server_url and connection."
            ) from exc
        if not response.ok:
            detail = pluginsupport.format_api_error(response)
            if response.status_code == 403:
                detail += (
                    " Check the papers:read scope and sign in with a user account."
                )
            raise RequestError(detail, response.status_code)
        try:
            data = response.json()
        except ValueError as exc:
            raise RequestError("Expected a JSON response from qatlasd.") from exc
        if not isinstance(data, dict):
            raise RequestError("Invalid response from qatlasd.")
        return data


def _connect(args: argparse.Namespace, p: argparse.ArgumentParser) -> _Transport:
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
    return _Transport(ctx)


def run(command: str, argv: list[str]) -> int:
    # Leave direct DB / provider access in the old optional plugins.
    options = argv[: argv.index("--")] if "--" in argv else argv
    if "--direct" in options or (
        command == "search"
        and any(
            flag in options for flag in ("--list-scoring-capabilities", "--list-tools")
        )
    ):
        spec = registry.top_level_commands().get(command)
        if spec:
            return registry.invoke(spec, registry.build_cli_context(), argv)
        if "--list-tools" not in options:
            argparse.ArgumentParser(prog="qatlas " + command).error(
                f"local execution requires the optional qatlas-{command} plugin"
            )
    handler = {"search": search.main, "match": match.main}[command]
    try:
        return handler(argv, connect=_connect, version="qatlas-cli " + __version__)
    except SystemExit as exc:
        return int(exc.code or 0)
