"""47_audit_fixes.feature: 점검에서 찾은 결함."""

import re
import threading
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from pytest_bdd import given, parsers, then, when

from rss_hub.domain.routing import resolve_targets
from rss_hub.domain.schedule import FeedRef, desired_checks
from rss_hub.storage.deliveries import DeliveryRepository
from tests.bdd.binding import bind
from tests.fakes.discovery_fetcher import FakeDiscoveryFetcher
from tests.fakes.page_html import dated_article_html, listing, sample_items
from tests.fakes.viewer_world import open_world
from tests.keywords.backup import download_backup, edited, restore_backup
from tests.keywords.browser import BROWSER, post
from tests.keywords.page import text_of
from tests.keywords.store import set_poll_priority, stored_stats

bind(globals(), "47_audit_fixes.feature", [f"AUD-{n:02d}" for n in range(1, 11)])

WEBHOOK = "https://discord.com/api/webhooks/{}/token{}"
PAGE_URL = "https://blog.example.com/news"
BODY_PREFIX = b"ui_theme=dark&padding="
WAIT = 3.0  # 멈춘 서버를 기다리는 최대 시간(초)


@pytest.fixture
def ctx():
    context = SimpleNamespace(release=threading.Event(), threads=[], cleanup=[])
    yield context
    context.release.set()
    for close in context.cleanup:
        close()
    for thread in context.threads:
        thread.join(10)


@pytest.fixture
def pages():
    return FakeDiscoveryFetcher()


@pytest.fixture
def world(tmp_path, pages):
    with open_world(tmp_path, page_fetcher=pages) as opened:
        yield opened


@given("서비스가 시작되어 있다")
def _started(world):
    assert world.get("/healthz").status_code == 200


def _webhook(world, number):
    return world.parts.settings.add_webhook(f"웹훅{number}", WEBHOOK.format(number, number))


def _in_thread(ctx, call):
    done = threading.Event()

    def run():
        call()
        done.set()

    thread = threading.Thread(target=run, daemon=True)
    ctx.threads.append(thread)
    thread.start()
    return done


# ---------- AUD-01 ----------


@given("웹훅이 지정된 피드가 있다")
def _feed_with_webhook(world, ctx):
    ctx.webhook = _webhook(world, 1)
    world.feeds.set_feed_webhook(world.f_free, ctx.webhook)


@when("다른 화면에서 지워진 카테고리를 고른 채 새 이름으로 저장한다")
def _save_with_deleted_category(world, ctx):
    feed = world.feeds.get(world.f_free)
    world.feeds.delete_category(world.tech)
    ctx.response = post(
        world,
        f"/feeds/{feed.id}/settings",
        name="바뀐 이름",
        emoji=feed.emoji,
        url=feed.url,
        category_id=str(world.tech),
    )


@then("응답은 400이고 카테고리를 찾을 수 없다는 안내가 있다")
def _category_missing(ctx):
    assert ctx.response.status_code == 400
    assert "카테고리를 찾을 수 없음" in text_of(ctx.response)


@then("피드의 이름과 웹훅은 그대로다")
def _unchanged(world, ctx):
    feed = world.feeds.get(world.f_free)
    assert (feed.name, feed.webhook_id) == ("자유 블로그", ctx.webhook)


# ---------- AUD-02 ----------


@given('"매 슬롯 점검" 피드가 들어 있는 예전 백업이 있다')
def _old_backup(world, ctx):
    set_poll_priority(world.feeds, world.f_free, "every_slot")
    ctx.backup = edited(download_backup(world)[1], lambda d: d.update(schema_version=10))


@when("그 백업을 복원한다")
def _restore(world, ctx):
    assert restore_backup(world, ctx.backup).status_code == 200


@then("모든 피드의 점검 우선순위는 자동 배정이다")
def _normal_priority(world):
    assert {feed.poll_priority for feed in world.feeds.list_all()} == {"normal"}


# ---------- AUD-03 ----------


@given("날짜 없는 글 목록을 가진 웹페이지 구독이 있다")
def _undated_page(world, ctx, pages):
    pages.pages[PAGE_URL] = listing(sample_items(3))
    ctx.page_feed = world.feeds.add(PAGE_URL, "날짜 없는 사이트", kind="page")


@when("그 구독을 수집한다")
def _collect(world, ctx):
    assert world.client.post(f"/feeds/{ctx.page_feed}/refresh", headers=BROWSER).json()["ok"]


@then("그 구독의 최근 7일 글 수와 오늘 글 수는 0이고 마지막 게시 시각은 없다")
def _no_activity(world, ctx):
    assert stored_stats(world.parts.db, ctx.page_feed) == (0, 0, None)


# ---------- AUD-09 ----------


@given("목록에는 날짜가 없고 글 페이지에는 오늘 날짜가 있는 웹페이지 구독이 있다")
def _undated_list_dated_articles(world, ctx, pages):
    pages.pages[PAGE_URL] = listing(sample_items(3))
    for n in range(1, 4):
        meta = '<meta property="article:published_time" content="2026-10-16T09:00:00+09:00">'
        pages.pages[f"{PAGE_URL}/post-{n}"] = dated_article_html(n, head=meta)
    ctx.page_feed = world.feeds.add(PAGE_URL, "날짜는 글에 있는 사이트", kind="page")


@when("그 구독을 두 번 수집한다")
def _collect_twice(world, ctx):
    _collect(world, ctx)
    _collect(world, ctx)


@then("그 구독의 최근 7일 글 수와 오늘 글 수는 3이고 마지막 게시 시각은 오늘이다")
def _confirmed_activity(world, ctx):
    stats = stored_stats(world.parts.db, ctx.page_feed)
    assert (stats.recent_count_7d, stats.target_date_count) == (3, 3)
    assert stats.last_published.astimezone(ZoneInfo("Asia/Seoul")).date() == date(2026, 10, 16)
    activity = world.feeds.activity_by_key()[str(ctx.page_feed)]
    assert desired_checks(FeedRef(str(ctx.page_feed), "normal"), activity, slots=12) == 3


# ---------- AUD-10 ----------


@given(parsers.parse('서비스 시간대가 "{zone}"이다'))
def _timezone(world, zone):
    assert not world.parts.settings.update({"service_timezone": zone}).errors


@then(parsers.parse("그 구독의 오늘 글 수는 {count:d}이다"))
def _today_count(world, ctx, count):
    assert stored_stats(world.parts.db, ctx.page_feed).target_date_count == count


# ---------- AUD-04, AUD-05 ----------


def _refused(world, ctx, count):
    ctx.webhook = _webhook(world, 1)
    world.parts.settings.set_webhook_roles(default_id=ctx.webhook, system_id=None)
    deliveries = DeliveryRepository(world.parts.db, world.parts.clock)
    targets = resolve_targets(
        feed_webhook_id=None,
        category_webhook_id=None,
        default_webhook_id=ctx.webhook,
        topic_webhooks=[],
    )
    for n in range(count):
        article = world.article(world.f_free, minutes=n, title=f"Refused {n}", ko=f"거부 글 {n}")
        (delivery,) = deliveries.ensure(article, targets)
        deliveries.mark_permanent(delivery.id, "HTTP 404")


@given(parsers.parse("웹훅이 거부한 글 {count:d}개와 발송을 기다리는 글 1개가 있다"))
def _refused_and_waiting(world, ctx, count):
    _refused(world, ctx, count)
    world.article(world.f_free, minutes=100, title="Waiting", ko="기다리는 글")


@given(parsers.parse("웹훅이 거부한 글 {count:d}개가 있다"))
def _only_refused(world, ctx, count):
    _refused(world, ctx, count)


@when("상태 화면을 연다")
def _status(world, ctx):
    world.parts.settings.update({"service_base_url": "https://rss.example.com"})
    ctx.html = world.get("/status").text


@when("기본 웹훅을 다른 웹훅으로 바꾸고 상태 화면을 연다")
def _new_default(world, ctx):
    world.parts.settings.set_webhook_roles(default_id=_webhook(world, 2), system_id=None)
    _status(world, ctx)


def _list(html, kind):
    marker = f'data-pending="{kind}"'
    return html.split(marker)[1].split("</ul>")[0] if marker in html else ""


@then('발송 대기 목록에는 기다리는 글만 "발송 차례를 기다립니다"로 있다')
def _waiting_only(ctx):
    block = _list(ctx.html, "ready")
    assert "기다리는 글" in block and "발송 차례를 기다립니다" in block
    assert "거부 글" not in block


@then(parsers.parse('발송 거부 목록에는 "{why}"과 "{error}"가 있다'))
def _refused_list(ctx, why, error):
    block = _list(ctx.html, "refused")
    assert "거부 글 0" in block and why in block and error in block


@then(parsers.parse("발송 대기 글 수는 {ready:d}이고 거부된 글 수는 {refused:d}이다"))
def _counts(ctx, ready, refused):
    text = re.sub(r"<[^>]+>|\s+", " ", ctx.html)
    assert re.search(rf"발송 {ready} · 발송 거부 {refused} · 요약", re.sub(r" +", " ", text))


@then("발송 대기 목록에 그 글이 있고 발송 거부 목록은 없다")
def _back_to_waiting(ctx):
    assert "거부 글 0" in _list(ctx.html, "ready") and _list(ctx.html, "refused") == ""


# ---------- AUD-06, AUD-07 ----------


@given("시스템 알림 전송이 끝나지 않는다")
def _stuck_alert(world, ctx):
    system = _webhook(world, 9)
    world.parts.settings.set_webhook_roles(default_id=None, system_id=system)
    ctx.entered = threading.Event()
    send = world.parts.sender.send

    def stuck(url, message):
        ctx.entered.set()
        ctx.release.wait(WAIT * 2)
        return send(url, message)

    world.parts.sender.send = stuck


@when("모델 체인 적용을 보낸다")
def _apply_chain(world, ctx):
    with world.parts.db.connect() as conn:
        conn.execute(
            "INSERT INTO model_catalog(id, name, context_length, supports_json, first_seen_at, "
            "last_seen_at) VALUES('a/b:free', 'b', 1000, 1, '2026-10-16', '2026-10-16')"
        )
    ctx.done = _in_thread(
        ctx, lambda: post(world, "/models/apply", confirm="yes", chain="a/b:free")
    )
    assert ctx.entered.wait(WAIT)


@given("다른 작업이 데이터베이스 쓰기 잠금을 잡고 있다")
def _write_lock(world, ctx):
    ctx.article = world.article()
    holder = world.parts.db.connect(any_thread=True)
    holder.__enter__().execute("BEGIN IMMEDIATE")
    ctx.cleanup.append(lambda: holder.__exit__(None, None, None))


@when("자동 읽음 처리를 보낸다")
def _auto_read(world, ctx):
    ctx.done = _in_thread(ctx, lambda: post(world, "/ui/auto-read", ids=str(ctx.article)))
    assert not ctx.done.wait(0.5)  # 잠금을 기다리는 중


def _health_answers(world, ctx):
    health = _in_thread(ctx, lambda: world.get("/healthz"))
    assert health.wait(WAIT / 2), "상태 확인이 응답하지 않는다"
    assert not ctx.done.is_set(), "앞 요청이 먼저 끝나 버려서 확인할 수 없다"


@then("적용이 끝나기 전에도 상태 확인에 응답한다")
def _health_during_apply(world, ctx):
    _health_answers(world, ctx)


@then("자동 읽음 처리가 끝나기 전에도 상태 확인에 응답한다")
def _health_during_lock(world, ctx):
    _health_answers(world, ctx)


# ---------- AUD-08 ----------


@when(parsers.parse('"{way}"으로 {size:d} 바이트 본문을 설정 저장에 보낸다'))
def _send_body(world, ctx, way, size):
    body = BODY_PREFIX + b"x" * (size - len(BODY_PREFIX))
    headers = {**BROWSER, "content-type": "application/x-www-form-urlencoded"}
    content = body
    if way == "조각 전송":
        content = iter([body[:1000], body[1000:]])
    elif way == "거짓 머리글":
        headers["content-length"] = "1"
    if way == "멀티파트":  # 파일 올리기가 아닌 경로에 파일을 실어 보낸다
        ctx.response = world.client.post("/settings", files={"f": ("a", body)}, headers=BROWSER)
        return
    ctx.response = world.client.post("/settings", content=content, headers=headers)


@then(parsers.parse("응답 코드는 {code:d}이다"))
def _status_code(ctx, code):
    assert ctx.response.status_code == code
