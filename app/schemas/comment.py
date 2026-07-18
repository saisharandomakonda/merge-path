"""Comment list schemas (read-only view of issue_comments)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class CommentRow(BaseModel):
    id: int
    issue_id: int
    issue_number: int | None = None
    issue_title: str | None = None
    repo_id: int | None = None
    repo_full_name: str | None = None
    kind: str
    status: str | None = None
    drafted_text: str | None = None
    posted_text: str | None = None
    posted_url: str | None = None
    github_comment_id: int | None = None
    posted_at: datetime | None = None
    created_at: datetime
    external_replies: int = 0
    human_replies: int = 0
    maintainer_replies: int = 0
    contributor_replies: int = 0
    mentions: int = 0
    good_signals: int = 0
    negative_signals: int = 0
    latest_signal: str | None = None
    latest_action_required: str | None = None
    latest_reply_at: datetime | None = None
    latest_reply_author: str | None = None
    latest_reply_excerpt: str | None = None
    first_human_reply_at: datetime | None = None
