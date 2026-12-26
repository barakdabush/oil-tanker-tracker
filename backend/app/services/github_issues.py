"""Minimal GitHub Issues REST client used by the incident detector.

Uses a fine-grained PAT that should be scoped to this repository with
``Issues: read & write`` only, so the server can never push code.
"""

from datetime import datetime
import logging
from typing import Optional

import httpx

from app.services.db_log_handler import redact_secrets

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


class GitHubIssuesClient:
    def __init__(self, token: str, repo: str, timeout: float = 20.0):
        self.repo = repo
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "oil-tanker-tracker-incident-bot",
        }
        self._timeout = timeout

    async def create_issue(self, title: str, body: str, labels: list[str]) -> Optional[int]:
        safe_title = redact_secrets(title)[:250]
        safe_body = redact_secrets(body)
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            resp = await client.post(
                f"{GITHUB_API}/repos/{self.repo}/issues",
                json={"title": safe_title, "body": safe_body, "labels": labels},
            )
            if resp.status_code >= 300:
                logger.warning(f"GitHub create_issue failed: HTTP {resp.status_code}")
                return None
            return int(resp.json()["number"])

    async def get_issue_state(self, number: int) -> Optional[str]:
        status = await self.get_issue_status(number)
        return status[0] if status else None

    async def get_issue_status(self, number: int) -> Optional[tuple[str, Optional[datetime]]]:
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            resp = await client.get(f"{GITHUB_API}/repos/{self.repo}/issues/{number}")
            if resp.status_code >= 300:
                return None
            data = resp.json()
            closed_at_raw = data.get("closed_at")
            closed_at = (
                datetime.fromisoformat(closed_at_raw.replace("Z", "+00:00"))
                if closed_at_raw else None
            )
            return data.get("state"), closed_at

    async def add_comment(self, number: int, body: str) -> bool:
        safe_body = redact_secrets(body)
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            resp = await client.post(
                f"{GITHUB_API}/repos/{self.repo}/issues/{number}/comments",
                json={"body": safe_body},
            )
            if resp.status_code >= 300:
                logger.warning(f"GitHub add_comment failed: HTTP {resp.status_code}")
                return False
            return True

    async def close_issue(self, number: int, comment: Optional[str] = None) -> bool:
        if comment:
            await self.add_comment(number, comment)
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            resp = await client.patch(
                f"{GITHUB_API}/repos/{self.repo}/issues/{number}",
                json={"state": "closed"},
            )
            if resp.status_code >= 300:
                logger.warning(f"GitHub close_issue failed: HTTP {resp.status_code}")
                return False
            return True

    async def find_open_issue_by_fingerprint(
        self, fingerprint: str, label: str = "auto-incident"
    ) -> Optional[int]:
        """Return an open issue number with this label matching fingerprint, if any."""
        if not fingerprint:
            return None
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            resp = await client.get(
                f"{GITHUB_API}/repos/{self.repo}/issues",
                params={"state": "open", "labels": label, "per_page": 100},
            )
            if resp.status_code >= 300:
                logger.warning(f"GitHub list_issues failed: HTTP {resp.status_code}")
                return None
            for issue in resp.json():
                if issue.get("pull_request"):
                    continue
                if fingerprint in (issue.get("body") or ""):
                    return int(issue["number"])
            return None

    async def find_open_issue_for_logger(self, service: str, logger_name: str) -> Optional[int]:
        """Return an open auto-incident issue number for the same (service, logger_name), if any."""
        if not service or not logger_name:
            return None
        svc_marker = f"| **Service** | `{service}` |"
        log_marker = f"| **Logger** | `{logger_name}` |"
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            resp = await client.get(
                f"{GITHUB_API}/repos/{self.repo}/issues",
                params={"state": "open", "labels": "auto-incident", "per_page": 100},
            )
            if resp.status_code >= 300:
                logger.warning(f"GitHub list_issues failed: HTTP {resp.status_code}")
                return None
            for issue in resp.json():
                if issue.get("pull_request"):
                    continue
                body = issue.get("body") or ""
                if svc_marker in body and log_marker in body:
                    return int(issue["number"])
            return None


