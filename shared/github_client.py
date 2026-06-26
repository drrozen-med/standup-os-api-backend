"""
GitHub GraphQL Client for Morning Meeting Dashboard
Fetches issues with real-time clustering and filtering
"""

import os
import json
import asyncio
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
import httpx
import structlog

logger = structlog.get_logger()


class GitHubGraphQLClient:
    """GitHub GraphQL API client for fetching and analyzing issues"""

    GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"

    def __init__(self, token: Optional[str] = None):
        self.token = token or os.getenv("GITHUB_TOKEN")
        if not self.token:
            raise ValueError("GITHUB_TOKEN required")

        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        self.owner = "drrozen-med"
        self.repo = "${STANDUP_OS_ROOT}"

    async def fetch_issues(
        self,
        labels: Optional[List[str]] = None,
        states: List[str] = ["OPEN"],
        first: int = 100,
        after: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch issues from GitHub with optional filtering"""

        if labels:
            label_quoted = [f'"{l}"' for l in labels]
            label_joined = ", ".join(label_quoted)
            label_filter = f", labels: [{label_joined}]"
        else:
            label_filter = ""
        state_filter = f', states: [{", ".join(states)}]'

        query = f"""
        query {{
          repository(owner: "{self.owner}", name: "{self.repo}") {{
            issues(
              first: {first}{state_filter}{label_filter}
              orderBy: {{field: UPDATED_AT, direction: DESC}}
            ) {{
              edges {{
                node {{
                  number
                  title
                  body
                  state
                  createdAt
                  updatedAt
                  closedAt
                  url
                  assignees(first: 10) {{
                    nodes {{
                      login
                      avatarUrl
                    }}
                  }}
                  labels(first: 20) {{
                    nodes {{
                      name
                      color
                      description
                    }}
                  }}
                  comments(first: 5) {{
                    nodes {{
                      body
                      createdAt
                      author {{
                        login
                      }}
                    }}
                  }}
                }}
              }}
              pageInfo {{
                hasNextPage
                endCursor
              }}
            }}
          }}
        }}
        """

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.GITHUB_GRAPHQL_URL, headers=self.headers, json={"query": query}
            )
            response.raise_for_status()
            data = response.json()

            if "errors" in data:
                logger.error("GitHub GraphQL errors", errors=data["errors"])
                raise Exception(f"GitHub GraphQL errors: {data['errors']}")

            edges = data["data"]["repository"]["issues"]["edges"]
            issues = [edge["node"] for edge in edges]

            logger.info(f"Fetched {len(issues)} issues from GitHub")
            return issues

    def cluster_issues(self, issues: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        """Cluster issues by theme using labels and content analysis"""

        clusters = {
            "analytics-instrumentation": [],
            "error-reporting": [],
            "authentication": [],
            "infrastructure-domain": [],
            "marketing-ads": [],
            "mcq-functionality": [],
            "seo-optimization": [],
            "study-guides": [],
            "ui-design": [],
            "bookmark-functionality": [],
            "other": [],
        }

        for issue in issues:
            title = issue.get("title", "").lower()
            body = issue.get("body", "").lower()
            labels = [l["name"].lower() for l in issue.get("labels", {}).get("nodes", [])]
            content = title + " " + body

            # Determine cluster by labels first, then content
            theme = self._classify_issue(issue, labels, content)
            clusters[theme].append(issue)

        return clusters

    def _classify_issue(self, issue: Dict[str, Any], labels: List[str], content: str) -> str:
        """Classify single issue into cluster"""

        # Check labels first (highest priority)
        if any("analytics" in l or "tracking" in l or "event" in l for l in labels):
            return "analytics-instrumentation"
        if any("glitchtip" in l or "sentry" in l or "error" in l for l in labels):
            return "error-reporting"
        if any("auth" in l or "rbac" in l for l in labels):
            return "authentication"
        if any("infrastructure" in l or "domain" in l or "deployment" in l for l in labels):
            return "infrastructure-domain"
        if any("marketing" in l or "ads" in l or "campaign" in l for l in labels):
            return "marketing-ads"
        if any("seo" in l or "sitemap" in l for l in labels):
            return "seo-optimization"
        if any("mcq" in l or "question" in l for l in labels):
            return "mcq-functionality"
        if any("study" in l or "content" in l for l in labels):
            return "study-guides"
        if any("ui" in l or "design" in l or "css" in l for l in labels):
            return "ui-design"
        if any("bookmark" in l or "save" in l for l in labels):
            return "bookmark-functionality"

        # Fall back to content analysis
        if any(x in content for x in ["analytics", "tracking", "event", "conversion", "funnel"]):
            return "analytics-instrumentation"
        if any(x in content for x in ["glitchtip", "error", "sentry", "reporting"]):
            return "error-reporting"
        if any(x in content for x in ["auth", "login", "signin", "signup", "rbac"]):
            return "authentication"
        if any(x in content for x in ["domain", "dns", "ssl", "infrastructure"]):
            return "infrastructure-domain"
        if any(x in content for x in ["adwords", "ads", "campaign", "marketing"]):
            return "marketing-ads"
        if any(x in content for x in ["seo", "sitemap", "meta"]):
            return "seo-optimization"
        if any(x in content for x in ["mcq", "question", "quiz"]):
            return "mcq-functionality"
        if any(x in content for x in ["study guide", "content"]):
            return "study-guides"
        if any(x in content for x in ["ui", "design", "css", "tailwind"]):
            return "ui-design"
        if any(x in content for x in ["bookmark", "save"]):
            return "bookmark-functionality"

        return "other"

    def get_priority_issues(
        self, issues: List[Dict[str, Any]], priorities: List[str] = ["priority:p0", "priority:p1"]
    ) -> List[Dict[str, Any]]:
        """Filter issues by priority labels"""
        priority_issues = []

        for issue in issues:
            labels = [l["name"].lower() for l in issue.get("labels", {}).get("nodes", [])]
            if any(p.lower() in labels for p in priorities):
                priority_issues.append(issue)

        return priority_issues

    async def update_issue_labels(self, issue_number: int, labels_to_add: List[str]) -> bool:
        """Add labels to a GitHub issue"""

        label_quoted = [f'"{l}"' for l in labels_to_add]
        label_joined = ", ".join(label_quoted)
        mutation = f"""
        mutation {{
          addLabelsToLabelable(
            input: {{
              labelableId: "{issue_number}"
              labelIds: [{label_joined}]
            }}
          ) {{
            labelable {{
              ... on Issue {{
                number
                labels(first: 20) {{
                  nodes {{
                    name
                  }}
                }}
              }}
            }}
          }}
        }}
        """

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.GITHUB_GRAPHQL_URL, headers=self.headers, json={"query": mutation}
            )

            if response.status_code == 200:
                logger.info(f"Updated labels for issue #{issue_number}", labels=labels_to_add)
                return True
            else:
                logger.error(
                    f"Failed to update labels for issue #{issue_number}",
                    status=response.status_code,
                    response=response.text,
                )
                return False

    async def create_issue(
        self,
        title: str,
        body: str,
        labels: Optional[List[str]] = None,
        assignees: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Create a GitHub issue and return it. Adds labels/assignees after creation."""
        repo_id = await self._get_repo_id()

        mutation = f"""
        mutation {{
          createIssue(input: {{
            repositoryId: "{repo_id}"
            title: "{self._escape(title)}"
            body: "{self._escape(body)}"
          }}) {{
            issue {{
              number
              title
              url
              state
              id
            }}
          }}
        }}
        """

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.GITHUB_GRAPHQL_URL, headers=self.headers, json={"query": mutation}
            )
            response.raise_for_status()
            data = response.json()

            if "errors" in data:
                logger.error("GitHub create issue errors", errors=data["errors"])
                raise Exception(f"GitHub errors: {data['errors']}")

            issue = data["data"]["createIssue"]["issue"]
            logger.info(f"Created GitHub issue #{issue['number']}: {title}")

            if labels:
                await self._add_labels(issue["id"], labels)

            if assignees:
                await self._add_assignees(issue["id"], assignees)

            return issue

    async def _add_labels(self, issue_id: str, labels: List[str]) -> None:
        """Add labels to an issue using updateIssue mutation."""
        mutation = f"""
        mutation {{
          updateIssue(input: {{
            issueId: "{issue_id}"
            labels: {json.dumps(labels)}
          }}) {{
            issue {{
              number
              labels(first: 20) {{
                nodes {{ name }}
              }}
            }}
          }}
        }}
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    self.GITHUB_GRAPHQL_URL, headers=self.headers, json={"query": mutation}
                )
                if response.status_code == 200:
                    logger.info(f"Added labels to issue {issue_id}: {labels}")
        except Exception as e:
            logger.warning(f"Failed to add labels: {e}")

    async def _add_assignees(self, issue_id: str, assignees: List[str]) -> None:
        """Add assignees to an issue using updateIssue mutation."""
        mutation = f"""
        mutation {{
          updateIssue(input: {{
            issueId: "{issue_id}"
            assignees: {json.dumps(assignees)}
          }}) {{
            issue {{
              number
              assignees(first: 10) {{
                nodes {{ login }}
              }}
            }}
          }}
        }}
        """
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    self.GITHUB_GRAPHQL_URL, headers=self.headers, json={"query": mutation}
                )
                if response.status_code == 200:
                    logger.info(f"Added assignees to issue {issue_id}: {assignees}")
        except Exception as e:
            logger.warning(f"Failed to add assignees: {e}")

    async def _get_repo_id(self) -> str:
        """Get the repository ID, fetching if needed."""
        if hasattr(self, "_repo_id") and self._repo_id:
            return self._repo_id

        query = f"""
        query {{
          repository(owner: "{self.owner}", name: "{self.repo}") {{
            id
          }}
        }}
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.GITHUB_GRAPHQL_URL, headers=self.headers, json={"query": query}
            )
            response.raise_for_status()
            data = response.json()
            self._repo_id = data["data"]["repository"]["id"]
            return self._repo_id

    @staticmethod
    def _escape(s: str) -> str:
        """Escape double quotes and backslashes for GraphQL strings."""
        return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


# Singleton instance
github_client: Optional[GitHubGraphQLClient] = None


def get_github_client() -> GitHubGraphQLClient:
    """Get or create GitHub client singleton"""
    global github_client
    if github_client is None:
        github_client = GitHubGraphQLClient()
    return github_client
