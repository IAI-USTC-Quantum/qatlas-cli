"""Download exact-version arXiv source bytes directly from arXiv."""

from __future__ import annotations

import argparse
import hashlib
import math
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from urllib3.exceptions import HTTPError as UpstreamStreamingError

from qatlas import __version__
from qatlas.client.blockcache import publish_atomic

_VERSIONED_ID = re.compile(r"(?:[a-z][a-z.-]*/[0-9]{7}|[0-9]{4}\.[0-9]{4,5})v[1-9][0-9]*")
_MAX_SOURCE_BYTES = 64 << 20
_ARXIV_SOURCE_HOSTS = {"arxiv.org", "export.arxiv.org"}


def build_get_source_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qatlas paper get source",
        description="Download source files directly from arXiv using an explicit vN identifier.",
    )
    parser.add_argument("arxiv_id", help="versioned arXiv ID, e.g. 2508.15170v1")
    parser.add_argument("-o", "--output", default="-", help="write source bytes to FILE or '-' for stdout")
    parser.add_argument("--sha256", help="require this SHA-256 before writing any output")
    parser.add_argument("--request-timeout", type=float, default=30, help="upstream request timeout in seconds")
    parser.set_defaults(func=cmd_get_source)
    return parser


def _fetch_source(arxiv_id: str, timeout: float) -> bytes:
    allowed_paths = {f"/e-print/{arxiv_id}", f"/src/{arxiv_id}"}
    url = f"https://arxiv.org/e-print/{arxiv_id}"
    with requests.Session() as session:
        session.trust_env = False
        session.headers.update({
            "User-Agent": f"QuantumAtlas/{__version__} (Research Tool)",
            "Accept-Encoding": "identity",
        })
        for _ in range(4):
            with session.get(url, timeout=timeout, stream=True, allow_redirects=False) as response:
                if response.is_redirect:
                    location = urljoin(url, response.headers["Location"])
                    target = urlsplit(location)
                    if (
                        target.scheme != "https"
                        or target.netloc not in _ARXIV_SOURCE_HOSTS
                        or target.path not in allowed_paths
                        or target.query
                        or target.fragment
                    ):
                        raise requests.RequestException("arXiv redirected outside the pinned source")
                    url = location
                    continue
                response.raise_for_status()
                if response.status_code != 200:
                    raise requests.RequestException(f"arXiv returned HTTP {response.status_code}")
                content = bytearray()
                try:
                    for chunk in response.raw.stream(65536, decode_content=False):
                        if len(content) + len(chunk) > _MAX_SOURCE_BYTES:
                            raise requests.RequestException("arXiv source exceeds 64 MiB")
                        content.extend(chunk)
                except UpstreamStreamingError as exc:
                    raise requests.RequestException("arXiv source transfer interrupted") from exc
                mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
                if not content or mime in {"text/html", "application/pdf"} or content.startswith(b"%PDF-"):
                    raise requests.RequestException("arXiv did not return a source file for this version")
                return bytes(content)
    raise requests.RequestException("too many arXiv source redirects")


def cmd_get_source(args: argparse.Namespace) -> int:
    arxiv_id = args.arxiv_id.strip().lower().removeprefix("arxiv:")
    if not _VERSIONED_ID.fullmatch(arxiv_id):
        raise ValueError("an explicit arXiv vN identifier is required")
    if not math.isfinite(args.request_timeout) or args.request_timeout <= 0:
        raise ValueError("--request-timeout must be positive and finite")
    if args.sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", args.sha256):
        raise ValueError("--sha256 must contain 64 hexadecimal digits")

    content = _fetch_source(arxiv_id, args.request_timeout)
    digest = hashlib.sha256(content).hexdigest()
    if args.sha256 is not None and digest != args.sha256.lower():
        print(f"arXiv source hash mismatch: expected {args.sha256}, got {digest}", file=sys.stderr)
        return 1
    try:
        if args.output == "-":
            sys.stdout.buffer.write(content)
        else:
            publish_atomic(content, Path(args.output))
    except OSError as exc:
        print(f"Unable to write arXiv source: {exc}", file=sys.stderr)
        return 1
    print(f"arXiv:{arxiv_id} sha256={digest} bytes={len(content)}", file=sys.stderr)
    return 0
