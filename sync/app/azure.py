"""The Azure DevOps REST calls we need. Only create_thread writes.

Called directly because the official Python SDK cannot filter pull requests by date and drops the file paths of a change.
"""
import time
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

from .mapping import COMMON, DUE_DATE_FIELD, POINT_FIELDS

WORK_ITEM_FIELDS = ["System.Id", "System.TeamProject", "System.WorkItemType", "System.Title", "System.State", "System.AssignedTo", "System.CreatedDate", "System.ChangedDate",
                    "System.IterationPath", "System.Tags", *(COMMON + f for f in ("ActivatedDate", "ClosedDate", "ResolvedDate", "StateChangeDate")), *POINT_FIELDS]
TRANSIENT = {429, 500, 502, 503, 504}
TRIES = 4
PAGE = 100


class AzureError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def existing_fields(wanted: list[str], available: list[str]) -> list[str]:
    """Asking for a field the organization does not have fails the whole request."""
    have = {f.lower() for f in available}
    return [f for f in wanted if f.lower() in have]


def _quoted(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


class Azure:
    def __init__(self, org: str, pat: str, due_date_field: str = DUE_DATE_FIELD, *, token_name: str = "AZURE_DEVOPS_PAT", transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = print):
        self._org, self._due_date_field, self._token_name, self._sleep, self._log = org, due_date_field, token_name, sleep, log
        self._http = httpx.Client(base_url=f"https://dev.azure.com/{quote(org, safe='')}/", auth=("", pat), timeout=60, transport=transport)
        self._fields: list[str] | None = None

    def close(self) -> None:
        self._http.close()

    def _call(self, path: str, params: dict | None = None, body: dict | None = None, tries: int = TRIES) -> dict:
        problem = ""
        for attempt in range(1, tries + 1):
            try:
                r = self._http.request("POST" if body else "GET", path, params={"api-version": "7.1", **(params or {})}, json=body)
            except httpx.TransportError as e:
                problem = f"network error {type(e).__name__}"
            else:
                if r.status_code == 200:
                    return r.json()
                if r.status_code in (203, 302, 401):  # a bad PAT gets a 401 or a sign-in page
                    raise AzureError(f'Azure DevOps organization "{self._org}" refused the token (HTTP {r.status_code}): check AZURE_DEVOPS_ORG and {self._token_name} '
                                     "(scopes: see .env.example)", r.status_code)
                problem = f"HTTP {r.status_code}"
                if r.status_code not in TRANSIENT:
                    raise AzureError(f"{problem} for {path}: {r.text[:200]}", r.status_code)
            if attempt < tries:
                self._sleep(0.5 * 2**attempt)
        raise AzureError(f"{problem} for {path} after {tries} tries")

    def _list(self, path: str, params: dict | None = None) -> list:
        return self._call(path, params).get("value") or []

    @staticmethod
    def _repo(project: str, repo_id: str) -> str:
        return f"{quote(project, safe='')}/_apis/git/repositories/{repo_id}"

    def list_repos(self, project: str) -> list[dict]:
        return [{"id": r["id"], "name": r["name"]} for r in self._list(f"{quote(project, safe='')}/_apis/git/repositories") if not r.get("isDisabled")]

    def list_pull_requests(self, project: str, repo: dict, since: datetime) -> list[dict]:
        """Open PRs of any age, plus PRs created or closed since `since`."""
        start = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        found = {}
        for criteria in ({"status": "active"}, *({"status": "all", "minTime": start, "queryTimeRangeType": t} for t in ("created", "closed"))):
            skip = 0
            while True:
                page = self._list(self._repo(project, repo["id"]) + "/pullrequests", {**{f"searchCriteria.{k}": v for k, v in criteria.items()}, "$skip": skip, "$top": PAGE})
                found.update((p["pullRequestId"], p) for p in page)
                skip += PAGE
                if len(page) < PAGE:
                    break
        return list(found.values())

    def get_pull_request(self, pr_id: int) -> dict:
        return self._call(f"_apis/git/pullrequests/{pr_id}")

    def get_ticket_comments(self, project: str, ticket_id: int) -> list[dict]:
        """The latest 200, newest first."""
        r = self._call(f"{quote(project, safe='')}/_apis/wit/workItems/{ticket_id}/comments", {"api-version": "7.1-preview.4", "$top": 200, "order": "desc"})
        return [c for c in r.get("comments") or [] if not c.get("isDeleted")]

    def get_threads(self, project: str, repo_id: str, pr_id: int) -> list[dict]:
        return self._list(f"{self._repo(project, repo_id)}/pullRequests/{pr_id}/threads")

    def create_thread(self, project: str, repo_id: str, pr_id: int, content: str, path: str | None = None, line: int | None = None, closed: bool = False) -> int:
        """Comment on a line, on a file, or on the whole PR. Not repeated on an error: the comment may have arrived."""
        body = {"comments": [{"parentCommentId": 0, "content": content, "commentType": 1}], "status": 4 if closed else 1}
        if path:
            at = {"line": line, "offset": 1}
            body["threadContext"] = {"filePath": "/" + path.lstrip("/"), **({"rightFileStart": at, "rightFileEnd": at} if line else {})}
        return self._call(f"{self._repo(project, repo_id)}/pullRequests/{pr_id}/threads", body=body, tries=1)["id"]

    def count_changed_files(self, project: str, repo_id: str, pr_id: int) -> int:
        """PR size: distinct files in the latest iteration (Azure DevOps exposes no line counts)."""
        base = f"{self._repo(project, repo_id)}/pullRequests/{pr_id}/iterations"
        iterations = self._list(base)
        if not iterations:
            return 0
        last, paths, skip = max(i["id"] for i in iterations), set(), 0
        while True:
            r = self._call(f"{base}/{last}/changes", {"$top": 2000, "$skip": skip})
            paths.update((c.get("item") or {}).get("path") or str(c.get("changeTrackingId")) for c in r.get("changeEntries") or [])
            skip = r.get("nextSkip")
            if not skip:
                return len(paths)

    def get_pr_work_item_ids(self, project: str, repo_id: str, pr_id: int) -> list[int]:
        return [int(r["id"]) for r in self._list(f"{self._repo(project, repo_id)}/pullRequests/{pr_id}/workitems")]

    def get_state_categories(self, project: str) -> dict[str, str]:
        """'type|state' (lower case) -> Proposed, InProgress, Resolved, Completed or Removed."""
        return {f"{t['name']}|{s['name']}".lower(): s["category"] for t in self._list(f"{quote(project, safe='')}/_apis/wit/workitemtypes") for s in t.get("states") or []}

    def query_work_item_ids(self, project: str, since: datetime, types: list[str]) -> list[int]:
        return self._query_ids(project, types, f"[System.ChangedDate] >= '{since:%Y-%m-%d}'")

    def query_old_doing_ids(self, project: str, since: datetime, types: list[str], doing_states: list[str]) -> list[int]:
        """In-progress tickets nobody has changed since `since`."""
        return self._query_ids(project, types, f"[System.ChangedDate] < '{since:%Y-%m-%d}' AND [System.State] IN ({', '.join(map(_quoted, doing_states))})")

    def _query_ids(self, project: str, types: list[str], condition: str) -> list[int]:
        query = (f"SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = {_quoted(project)}"
                 f" AND [System.WorkItemType] IN ({', '.join(map(_quoted, types))}) AND {condition}")
        return [w["id"] for w in self._call(f"{quote(project, safe='')}/_apis/wit/wiql", body={"query": query}).get("workItems") or []]

    def _work_item_fields(self) -> list[str]:
        if self._fields is None:
            wanted = list(dict.fromkeys([*WORK_ITEM_FIELDS, self._due_date_field]))
            self._fields = existing_fields(wanted, [f["referenceName"] for f in self._list("_apis/wit/fields")])
            if self._due_date_field not in self._fields:
                self._log(f'WARNING: this organization has no field "{self._due_date_field}" (DUE_DATE_FIELD), so every ticket will look like it has no due date')
        return self._fields

    def get_work_items(self, ids: list[int]) -> list[dict]:
        """Ids that are deleted or not visible to the PAT are left out of the result."""
        out = []
        for i in range(0, len(ids), 200):
            params = {"ids": ",".join(map(str, ids[i:i + 200])), "fields": ",".join(self._work_item_fields()), "errorPolicy": "omit"}
            out += [w for w in self._list("_apis/wit/workitems", params) if w]
        return out
