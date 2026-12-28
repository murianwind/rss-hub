"""피드 저장소: 피드, 점검 결과, 활동 통계."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from rss_hub.domain.activity import FeedMeasurement
from rss_hub.domain.feed_edit import FeedEdit
from rss_hub.domain.feed_url import feed_url_key
from rss_hub.domain.schedule import Activity
from rss_hub.services.clock import Clock
from rss_hub.storage.database import Database
from rss_hub.storage.timestamps import from_iso, to_iso

STATUS_BASELINE = "baseline_pending"
STATUS_ACTIVE = "active"
KIND_FEED = "feed"  # RSS/Atom 피드
KIND_PAGE = "page"  # RSS가 없는 사이트의 글 목록 페이지(웹페이지 구독)
DEFAULT_EMOJI = "📢"


class DuplicateFeedError(Exception):
    """같은 피드(정규화한 주소가 같은 피드)가 이미 있다."""


@dataclass(frozen=True)
class Feed:
    id: int
    url: str
    name: str
    html_url: str
    category_id: int | None
    webhook_id: int | None  # 카테고리에 속하지 않은 피드만 지정할 수 있다
    emoji: str
    poll_priority: str
    max_entries: int | None
    status: str
    fail_count: int
    last_error: str | None
    etag: str | None
    last_modified: str | None
    last_checked_at: datetime | None
    kind: str = "feed"  # feed(RSS/Atom) 또는 page(웹페이지 구독)


RULE_CATEGORY_FEED_WEBHOOK = "카테고리에 속한 피드는 웹훅을 지정할 수 없음"
RULE_FEED_WEBHOOK_BLOCKS_CATEGORY = (
    "웹훅이 지정된 피드는 카테고리에 넣을 수 없음(먼저 웹훅 지정을 해제하세요)"
)
RULE_WEBHOOK_MISSING = "웹훅을 찾을 수 없음"
RULE_CATEGORY_MISSING = "카테고리를 찾을 수 없음"


class FeedRuleError(Exception):
    """피드의 웹훅과 카테고리 규칙을 어겼다. message는 화면에 그대로 보여 줄 수 있다."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Category:
    id: int
    name: str
    webhook_id: int | None
    feed_count: int


def _feed(row: sqlite3.Row) -> Feed:
    return Feed(
        id=row["id"],
        url=row["url"],
        name=row["name"],
        html_url=row["html_url"],
        category_id=row["category_id"],
        webhook_id=row["webhook_id"],
        emoji=row["emoji"],
        poll_priority=row["poll_priority"],
        max_entries=row["max_entries"],
        status=row["status"],
        fail_count=row["fail_count"],
        last_error=row["last_error"],
        etag=row["etag"],
        last_modified=row["last_modified"],
        last_checked_at=from_iso(row["last_checked_at"]),
        kind=row["kind"],
    )


class FeedRepository:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def add(
        self,
        url: str,
        name: str,
        *,
        html_url: str = "",
        emoji: str = DEFAULT_EMOJI,
        max_entries: int | None = None,
        category_id: int | None = None,
        webhook_id: int | None = None,
        status: str = STATUS_BASELINE,
        kind: str = KIND_FEED,
    ) -> int:
        if webhook_id is not None and category_id is not None:
            raise FeedRuleError(RULE_CATEGORY_FEED_WEBHOOK)
        if webhook_id is not None:
            with self._db.connect() as conn:
                if (
                    conn.execute("SELECT 1 FROM webhooks WHERE id = ?", (webhook_id,)).fetchone()
                    is None
                ):
                    raise FeedRuleError(RULE_WEBHOOK_MISSING)
        try:
            with self._db.connect() as conn:
                cursor = conn.execute(
                    "INSERT INTO feeds(url, url_key, name, html_url, category_id, webhook_id, "
                    "emoji, max_entries, status, created_at, kind) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        url,
                        feed_url_key(url),
                        name,
                        html_url,
                        category_id,
                        webhook_id,
                        emoji,
                        max_entries,
                        status,
                        to_iso(self._clock.now()),
                        kind,
                    ),
                )
                return int(cursor.lastrowid or 0)
        except sqlite3.IntegrityError as error:
            raise DuplicateFeedError(url) from error

    @contextmanager
    def _joined(self, conn: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
        """받은 연결이 있으면 그 트랜잭션에 참여하고, 없으면 새로 연다."""
        if conn is not None:
            yield conn
            return
        with self._db.connect() as opened:
            yield opened

    def set_feed_webhook(
        self, feed_id: int, webhook_id: int | None, *, conn: sqlite3.Connection | None = None
    ) -> bool:
        """피드의 웹훅을 지정하거나(None이면 해제) 한다. 그런 피드가 없으면 False.

        카테고리에 속한 피드는 지정할 수 없다. 카테고리에서 빠지면 다시 지정할 수 있다.
        """
        with self._joined(conn) as conn:
            row = conn.execute("SELECT category_id FROM feeds WHERE id = ?", (feed_id,)).fetchone()
            if row is None:
                return False
            if webhook_id is not None:
                if row["category_id"] is not None:
                    raise FeedRuleError(RULE_CATEGORY_FEED_WEBHOOK)
                if (
                    conn.execute("SELECT 1 FROM webhooks WHERE id = ?", (webhook_id,)).fetchone()
                    is None
                ):
                    raise FeedRuleError(RULE_WEBHOOK_MISSING)
            conn.execute("UPDATE feeds SET webhook_id = ? WHERE id = ?", (webhook_id, feed_id))
            return True

    def set_feed_category(
        self, feed_id: int, category_id: int | None, *, conn: sqlite3.Connection | None = None
    ) -> bool:
        """피드를 카테고리에 넣거나(None이면 뺀다) 한다. 그런 피드가 없으면 False.

        웹훅이 지정된 피드는 카테고리에 넣을 수 없다(먼저 웹훅 지정을 해제해야 한다).
        """
        with self._joined(conn) as conn:
            row = conn.execute("SELECT webhook_id FROM feeds WHERE id = ?", (feed_id,)).fetchone()
            if row is None:
                return False
            if category_id is not None:
                if row["webhook_id"] is not None:
                    raise FeedRuleError(RULE_FEED_WEBHOOK_BLOCKS_CATEGORY)
                if (
                    conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone()
                    is None
                ):
                    raise FeedRuleError(RULE_CATEGORY_MISSING)
            conn.execute("UPDATE feeds SET category_id = ? WHERE id = ?", (category_id, feed_id))
            return True

    def list_categories(self) -> list["Category"]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT c.id, c.name, c.webhook_id, COUNT(f.id) AS feed_count "
                "FROM categories c LEFT JOIN feeds f ON f.category_id = c.id "
                "GROUP BY c.id ORDER BY c.name"
            ).fetchall()
        return [Category(r["id"], r["name"], r["webhook_id"], r["feed_count"]) for r in rows]

    def rename_category(self, category_id: int, name: str) -> bool:
        """카테고리 이름을 바꾼다. 같은 이름이 이미 있으면 FeedRuleError, 없는 카테고리면 False."""
        with self._db.connect() as conn:
            try:
                cursor = conn.execute(
                    "UPDATE categories SET name = ? WHERE id = ?", (name, category_id)
                )
            except sqlite3.IntegrityError as error:
                raise FeedRuleError("같은 이름의 카테고리가 이미 있음") from error
            return cursor.rowcount > 0

    def delete_category(self, category_id: int) -> bool:
        """카테고리를 지운다. 안에 있던 피드는 카테고리 없이 남는다(피드와 글은 지우지 않는다)."""
        with self._db.connect() as conn:
            return conn.execute("DELETE FROM categories WHERE id = ?", (category_id,)).rowcount > 0

    def set_category_webhook(self, category_id: int, webhook_id: int | None) -> bool:
        """카테고리의 웹훅을 지정하거나(None이면 해제) 한다. 그런 카테고리가 없으면 False."""
        with self._db.connect() as conn:
            cursor = conn.execute(
                "UPDATE categories SET webhook_id = ? WHERE id = ?", (webhook_id, category_id)
            )
            return cursor.rowcount > 0

    def get_or_create_category(self, name: str) -> tuple[int, bool]:
        """이름이 같은 카테고리가 있으면 그것을, 없으면 만든다. (id, 새로 만들었는지)"""
        with self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")  # 같은 이름을 동시에 만들지 않게 확인부터 잠근다
            row = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
            if row is not None:
                return int(row["id"]), False
            cursor = conn.execute("INSERT INTO categories(name) VALUES(?)", (name,))
            return int(cursor.lastrowid or 0), True

    def category_names(self) -> set[str]:
        with self._db.connect() as conn:
            return {row["name"] for row in conn.execute("SELECT name FROM categories")}

    def existing_url_keys(self) -> set[str]:
        """이미 구독 중인 피드의 정규화한 주소(중복 판단에 쓴다)."""
        with self._db.connect() as conn:
            return {row["url_key"] for row in conn.execute("SELECT url_key FROM feeds")}

    def page_url_keys(self) -> set[str]:
        """웹페이지 구독 중인 피드의 정규화한 주소(같은 주소에서 RSS를 찾아 줄 수 있다)."""
        with self._db.connect() as conn:
            rows = conn.execute("SELECT url_key FROM feeds WHERE kind = ?", (KIND_PAGE,))
            return {row["url_key"] for row in rows}

    def category_webhook_id(self, category_id: int | None) -> int | None:
        """카테고리에 지정된 웹훅. 카테고리가 없거나 지정이 없으면 None."""
        if category_id is None:
            return None
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT webhook_id FROM categories WHERE id = ?", (category_id,)
            ).fetchone()
        return None if row is None else row["webhook_id"]

    def get(self, feed_id: int) -> Feed | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM feeds WHERE id = ?", (feed_id,)).fetchone()
        return None if row is None else _feed(row)

    def list_all(self) -> list[Feed]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM feeds ORDER BY id").fetchall()
        return [_feed(row) for row in rows]

    def delete(self, feed_id: int) -> bool:
        """피드와 그 통계, 글을 지운다. 본 글 기록(seen_guids)은 남겨서 되살아나지 않게 한다.

        지울 피드가 없으면 False.
        """
        with self._db.connect() as conn:
            return conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,)).rowcount > 0

    def change_feed_url(
        self,
        feed_id: int,
        url: str,
        site_url: str | None = None,
        kind: str | None = None,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> bool:
        """피드 주소를 바꾼다(주소는 이미 검증된 것). 다른 피드와 겹치면 DuplicateFeedError.

        다른 피드를 가리킬 수 있어서 검증값(etag)과 오류 기록을 지우고 첫 점검 전 상태로 돌린다.
        첫 점검은 기준선만 기록하므로 예전 글이 알림으로 쏟아지지 않는다.
        """
        with self._joined(conn) as conn:
            try:
                cursor = conn.execute(
                    "UPDATE feeds SET url = ?, url_key = ?, etag = NULL, last_modified = NULL, "
                    "fail_count = 0, last_error = NULL, last_checked_at = NULL, status = ?, "
                    "html_url = COALESCE(?, html_url), kind = COALESCE(?, kind) WHERE id = ?",
                    (url, feed_url_key(url), STATUS_BASELINE, site_url, kind, feed_id),
                )
            except sqlite3.IntegrityError as error:
                raise DuplicateFeedError(url) from error
            return cursor.rowcount > 0

    def update_feed(
        self, feed_id: int, edit: FeedEdit, *, conn: sqlite3.Connection | None = None
    ) -> bool:
        """이름, 머리말 이모지, 최대 검사 항목 수를 고친다. 피드가 없으면 False."""
        with self._joined(conn) as conn:
            cursor = conn.execute(
                "UPDATE feeds SET name = ?, emoji = ?, max_entries = ? WHERE id = ?",
                (edit.name, edit.emoji, edit.max_entries, feed_id),
            )
            return cursor.rowcount > 0

    def save_edit(
        self,
        feed_id: int,
        edit: FeedEdit,
        *,
        category_id: int | None,
        webhook_id: int | None,
        url: str | None = None,
        site_url: str | None = None,
        kind: str | None = None,
    ) -> None:
        """피드 설정(이름, 이모지, 최대 항목 수, 카테고리, 웹훅, 주소)을 한 트랜잭션으로 저장한다.

        url이 None이면 주소는 그대로 둔다. 하나라도 규칙에 어긋나면 예외를 내고 아무것도 바꾸지
        않는다(FeedRuleError, DuplicateFeedError).
        """
        with self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")  # 확인한 뒤 저장하기 전에 다른 쓰기가 끼지 않게 한다
            self.update_feed(feed_id, edit, conn=conn)
            # 규칙에 걸리지 않도록 비우는 쪽을 먼저 처리한다
            if category_id is None:
                self.set_feed_category(feed_id, None, conn=conn)
                self.set_feed_webhook(feed_id, webhook_id, conn=conn)
            else:
                self.set_feed_webhook(feed_id, None, conn=conn)
                self.set_feed_category(feed_id, category_id, conn=conn)
            if url is not None:
                self.change_feed_url(feed_id, url, site_url, kind, conn=conn)

    def record_success(
        self, feed_id: int, *, etag: str | None, last_modified: str | None, activate: bool
    ) -> None:
        """점검 성공: 연속 실패를 지우고 검증값(ETag 등)과 점검 시각을 기록한다."""
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE feeds SET fail_count = 0, last_error = NULL, etag = ?, last_modified = ?, "
                "last_checked_at = ?, status = CASE WHEN ? THEN ? ELSE status END WHERE id = ?",
                (
                    etag,
                    last_modified,
                    to_iso(self._clock.now()),
                    int(activate),
                    STATUS_ACTIVE,
                    feed_id,
                ),
            )

    def record_failure(self, feed_id: int, reason: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE feeds SET fail_count = fail_count + 1, last_error = ?, last_checked_at = ? "
                "WHERE id = ?",
                (reason, to_iso(self._clock.now()), feed_id),
            )

    def save_stats(self, feed_id: int, measurement: FeedMeasurement) -> None:
        published = measurement.last_published
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO feed_stats(feed_id, recent_count_7d, target_date_count, "
                "last_published_dt, updated_at) VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(feed_id) DO UPDATE SET recent_count_7d = excluded.recent_count_7d, "
                "target_date_count = excluded.target_date_count, "
                "last_published_dt = excluded.last_published_dt, updated_at = excluded.updated_at",
                (
                    feed_id,
                    measurement.activity.recent_count_7d,
                    measurement.activity.target_date_count,
                    None if published is None else to_iso(published),
                    to_iso(self._clock.now()),
                ),
            )

    def activity_by_key(self) -> dict[str, Activity]:
        """스케줄 계산에 쓰는 활동량(키는 피드 id 문자열)."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT feed_id, recent_count_7d, target_date_count FROM feed_stats"
            ).fetchall()
        return {
            str(r["feed_id"]): Activity(r["recent_count_7d"], r["target_date_count"]) for r in rows
        }
