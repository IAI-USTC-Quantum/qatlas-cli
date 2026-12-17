"""Submit Lean modules to a gateway and look up a verification job."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

from qatlas.client import blockapi
from qatlas.client._common import add_common_http_args, base_url_from_args, print_json

JOBS = "/api/verifier/jobs"
MODULE = re.compile(r"(?:[A-Za-z][A-Za-z0-9_]*/)*[A-Za-z][A-Za-z0-9_]*\.lean")
MAX_BYTES = 1 << 20


def submission(revision: str, paths: list[Path]) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("expected a full Public Git revision")
    files = {}
    remaining = MAX_BYTES
    for path in paths:
        name = path.as_posix()
        if not MODULE.fullmatch(name) or not path.resolve().is_relative_to(Path.cwd()):
            raise ValueError(f"expected a relative Lean module path in the workspace: {name}")
        if name in files or not path.is_file():
            raise ValueError(f"duplicate or missing source file: {name}")
        try:
            with path.open("rb") as source:
                data = source.read(remaining + 1)
        except OSError as exc:
            raise ValueError(f"cannot read {name}: {exc.strerror}") from exc
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("source bundle exceeds the 1 MiB intake limit")
        files[name] = data.decode("utf-8")
    encoded = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if len(encoded) > MAX_BYTES:
        raise ValueError("source bundle exceeds the 1 MiB intake limit")
    key = hashlib.sha256(revision.encode() + b"\0" + encoded).hexdigest()
    return {"revision": revision, "files": dict(sorted(files.items())), "key": key}


def run(args: argparse.Namespace) -> int:
    base = base_url_from_args(args)
    if args.command == "submit":
        result = blockapi.post_json(
            args, JOBS, what="submit Lean files", base_url=base,
            json_body=submission(args.revision, args.files), expect_status=(202,),
        )
    else:
        if not re.fullmatch(r"[0-9a-f]{32}", args.job_id):
            raise ValueError("expected the job ID returned by submit")
        result = blockapi.get_json(args, f"{JOBS}/{args.job_id}", what="get verification job", base_url=base)
    if not isinstance(result, dict) or not re.fullmatch(r"[0-9a-f]{32}", str(result.get("id", ""))):
        raise blockapi.ApiError("gateway returned an invalid job ID", kind="bad_content", exit_code=1)
    if args.command == "status" and result["id"] != args.job_id:
        raise blockapi.ApiError("gateway returned a different job", kind="bad_content", exit_code=1)
    print_json(result)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qatlas verify", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit", help="submit one or more files from the current workspace")
    submit.add_argument("--revision", required=True, help="Public Git SHA installed on the verifier")
    submit.add_argument("files", type=Path, nargs="+")
    status = commands.add_parser("status", help="look up your job by ID")
    status.add_argument("job_id")
    for command in (submit, status):
        add_common_http_args(command)
    return blockapi.run_cli(run, parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
