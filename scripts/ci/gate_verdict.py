#!/usr/bin/env python3
"""Gate Verdict: record the coordinator's gate verdict on the exact commit it gated (#175).

Run by ``.github/workflows/gate-verdict.yml`` (``workflow_dispatch``), fired by the operator
after reading the coordinator's verdict (operator ruling 2026-11-05, brief §9 Q1 (a) and
Q2 (a)). It reads the PR through the API and refuses unless the PR is open against
``main`` and its current head equals the given 40-character SHA. Only then does it post
one commit status, context ``Gate Verdict``, state ``success``, on that SHA, with the
verdict reference as the description and the workflow run as the link.

The record binds to the SHA: a later push or a merge of ``main`` makes a new head with no
record, so a required ``Gate Verdict`` context blocks the merge again until the gate is
re-read and the dispatch fired on the new head.

Environment: ``GITHUB_TOKEN`` (``statuses: write``, ``pull-requests: read``),
``GITHUB_REPOSITORY``; optional ``GITHUB_API_URL``, ``GITHUB_SERVER_URL``,
``GITHUB_RUN_ID``, ``GITHUB_REF`` (refused unless ``refs/heads/main`` when set).
Exit 0: recorded. Exit 1: refused, nothing posted. Exit 2: an API call failed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from collections.abc import Mapping
from typing import Any, Protocol

CONTEXT = "Gate Verdict"
MAX_REFERENCE = 140
_SHA = re.compile(r"^[0-9a-f]{40}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class Refused(Exception):
    """A precondition failed; nothing was posted."""


class ApiError(Exception):
    """An API call failed."""


class Api(Protocol):
    def get(self, path: str) -> dict[str, Any]: ...

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]: ...


class GitHubApi:
    def __init__(self, token: str, base_url: str) -> None:
        self._token = token
        self._base = base_url.rstrip("/")

    def _call(
        self, method: str, path: str, body: dict[str, Any] | None
    ) -> dict[str, Any]:
        req = urllib.request.Request(
            self._base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001
            raise ApiError(f"{method} {path}: {type(exc).__name__}: {exc}") from exc

    def get(self, path: str) -> dict[str, Any]:
        return self._call("GET", path, None)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", path, body)


def check_inputs(pr: int, sha: str, reference: str, env: Mapping[str, str]) -> str:
    if pr <= 0:
        raise Refused(f"PR number {pr} is not positive")
    if not _SHA.match(sha):
        raise Refused(f"SHA {sha!r} is not 40 lowercase hex characters")
    ref = reference.strip()
    if not ref:
        raise Refused("the verdict reference is empty")
    if _CONTROL.search(ref):
        raise Refused("the verdict reference holds a control character")
    if len(ref) > MAX_REFERENCE:
        raise Refused(
            f"the verdict reference is {len(ref)} characters, over {MAX_REFERENCE}"
        )
    git_ref = env.get("GITHUB_REF")
    if git_ref and git_ref != "refs/heads/main":
        raise Refused(
            f"dispatched from {git_ref}; only the workflow on main may record"
        )
    return ref


def record(
    api: Api, repo: str, pr: int, sha: str, reference: str, env: Mapping[str, str]
) -> dict[str, Any]:
    ref = check_inputs(pr, sha, reference, env)
    pull = api.get(f"/repos/{repo}/pulls/{pr}")
    state = pull.get("state")
    base = (pull.get("base") or {}).get("ref")
    head = (pull.get("head") or {}).get("sha")
    if state != "open":
        raise Refused(f"PR #{pr} is {state!r}, not open")
    if base != "main":
        raise Refused(f"PR #{pr} targets {base!r}, not main")
    if head != sha:
        raise Refused(f"PR #{pr} head is {head}, not the gated {sha}")
    body: dict[str, Any] = {"state": "success", "context": CONTEXT, "description": ref}
    run_id = env.get("GITHUB_RUN_ID")
    if run_id:
        server = env.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
        body["target_url"] = f"{server}/{repo}/actions/runs/{run_id}"
    posted = api.post(f"/repos/{repo}/statuses/{sha}", body)
    if posted.get("state") != "success" or posted.get("context") != CONTEXT:
        raise ApiError(
            f"the API answered {posted.get('state')!r} / {posted.get('context')!r}"
        )
    return posted


def main(argv: list[str] | None = None, api: Api | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--reference", required=True)
    args = ap.parse_args(argv)
    env = os.environ
    repo = env.get("GITHUB_REPOSITORY", "")
    try:
        if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
            raise Refused(f"GITHUB_REPOSITORY {repo!r} is not owner/name")
        if api is None:
            token = env.get("GITHUB_TOKEN", "")
            if not token:
                raise Refused("GITHUB_TOKEN is not set")
            api = GitHubApi(token, env.get("GITHUB_API_URL", "https://api.github.com"))
        record(api, repo, args.pr, args.sha, args.reference, env)
    except Refused as exc:
        print(f"GATE VERDICT: REFUSED {exc}")
        return 1
    except ApiError as exc:
        print(f"GATE VERDICT: API ERROR {exc}")
        return 2
    print(f"GATE VERDICT: RECORDED '{CONTEXT}' = success on {args.sha} (PR #{args.pr})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
