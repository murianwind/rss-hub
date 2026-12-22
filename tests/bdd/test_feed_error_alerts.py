"""46_feed_error_alerts.feature: 피드 점검이 계속 실패하면 시스템 알림으로 알린다."""

from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from rss_hub.services.backup import BackupService
from rss_hub.storage.backup import BackupRepository
from rss_hub.storage.feeds import FeedRepository
from tests.bdd.binding import bind
from tests.fakes.collect_env import CollectEnv
from tests.fakes.entries import today
from tests.fakes.feed_fetcher import FakeFeedFetcher
from tests.fakes.web_parts import start_app
from tests.keywords.browser import post

bind(globals(), "46_feed_error_alerts.feature", [f"FEA-{n:02d}" for n in range(1, 14)])

SYSTEM_WEBHOOK = "https://discord.com/api/webhooks/111/SYSTEMTOKEN"


@pytest.fixture
def env(tmp_path):
    return CollectEnv(tmp_path)


@pytest.fixture
def ctx():
    return SimpleNamespace(feeds={})


@given("시스템 알림 웹훅이 지정되어 있다")
def _system_webhook(env):
    webhooks = env.settings.list_webhooks()
    webhook_id = webhooks[0].id if webhooks else env.settings.add_webhook("시스템", SYSTEM_WEBHOOK)
    env.settings.set_webhook_roles(default_id=None, system_id=webhook_id)


@given("시스템 알림 웹훅이 지정되어 있지 않다")
def _no_system_webhook(env):
    env.settings.set_webhook_roles(default_id=None, system_id=None)


@given(parsers.parse('피드 "{first}"와 "{second}"가 있다'))
def _feeds(env, ctx, first, second):
    for n, name in enumerate((first, second), start=1):
        url = f"https://feed{n}.example.com/rss"
        ctx.feeds[name] = (env.feeds.add(url, name), url)


@given(parsers.parse('같은 알림 반복 보내기는 "{repeat}", 반복 간격은 {hours:d}시간이다'))
def _repeat(env, repeat, hours):
    result = env.settings.update({"alert_repeat": repeat, "alert_cooldown_hours": str(hours)})
    assert not result.errors


@given("시스템 알림 전송이 실패한다")
def _notifier_down(env):
    env.notifier.fail = True


@given("시스템 알림 전송이 다시 된다")
def _notifier_up(env):
    env.notifier.fail = False


def fail_times(env, ctx, name, reason, times):
    feed_id, url = ctx.feeds[name]
    env.fetcher.fail(url, reason)
    for _ in range(times):
        env.collect(feed_id)


@given(
    parsers.re(
        r'피드 "(?P<name>[^"]+)"의 점검이 "(?P<reason>[^"]+)"[으]?로 (?P<times>\d+)번 실패했다'
    )
)
@when(
    parsers.re(
        r'피드 "(?P<name>[^"]+)"의 점검이 "(?P<reason>[^"]+)"[으]?로 (?P<times>\d+)번 실패한다'
    )
)
def _fail(env, ctx, name, reason, times):
    fail_times(env, ctx, name, reason, int(times))


@when(
    parsers.re(
        r'(?P<hours>\d+)시간 뒤 피드 "(?P<name>[^"]+)"의 점검이 "(?P<reason>[^"]+)"[으]?로 '
        r"(?P<times>\d+)번 실패한다"
    )
)
def _fail_later(env, ctx, hours, name, reason, times):
    env.clock.advance(hours=int(hours))
    fail_times(env, ctx, name, reason, int(times))


@given(parsers.parse('피드 "{name}"의 점검이 성공했다'))
@when(parsers.parse('피드 "{name}"의 점검이 성공한다'))
def _succeed(env, ctx, name):
    feed_id, url = ctx.feeds[name]
    env.fetcher.serve(url, today(1))
    env.collect(feed_id)


@given(parsers.parse('{hours:d}시간 뒤 피드 "{name}"의 점검이 성공했다'))
@when(parsers.parse('{hours:d}시간 뒤 피드 "{name}"의 점검이 성공한다'))
def _succeed_later(env, ctx, hours, name):
    env.clock.advance(hours=hours)
    _succeed(env, ctx, name)


@given(parsers.parse('피드 "{name}"의 주소를 바꿨다'))
def _change_url(env, ctx, name):
    feed_id, old = ctx.feeds[name]
    new = old.replace("/rss", "/feed.xml")
    assert env.feeds.change_feed_url(feed_id, new)
    ctx.feeds[name] = (feed_id, new)


@when("백업을 내려받아 그대로 복원한다")
def _restore(env):
    backup = BackupService(BackupRepository(env.db, env.clock), env.clock, "test")
    _, chunks = backup.export()
    backup.restore("".join(chunks).encode())


@pytest.fixture
def web(tmp_path):
    fetcher = FakeFeedFetcher()
    (tmp_path / "web").mkdir()
    parts, client = start_app(tmp_path / "web", feed_fetcher=fetcher)
    with client:
        yield SimpleNamespace(parts=parts, client=client, fetcher=fetcher, feed=None, url=None)


@given("화면에서 연속 2회 실패한 피드가 있고 시스템 알림 웹훅이 지정되어 있다")
def _web_feed(web):
    settings = web.parts.settings
    settings.set_webhook_roles(
        default_id=None, system_id=settings.add_webhook("시스템", SYSTEM_WEBHOOK)
    )
    web.url = "https://w.example.com/rss"
    web.feed = FeedRepository(web.parts.db, web.parts.clock).add(web.url, "화면 피드")
    feeds = FeedRepository(web.parts.db, web.parts.clock)
    for _ in range(2):
        feeds.record_failure(web.feed, "HTTP 500")


@when('그 피드를 "지금 다시 읽기"로 읽었는데 실패한다')
def _web_refresh(web):
    web.fetcher.fail(web.url, "HTTP 500")
    response = post(SimpleNamespace(client=web.client), f"/feeds/{web.feed}/refresh")
    assert response.json()["ok"] is False


@then('시스템 알림 웹훅으로 그 피드의 "연속 3회" 오류 알림 1건이 간다')
def _web_alert(web):
    sent = [c for c in web.parts.sender.calls if c.url == SYSTEM_WEBHOOK]
    assert len(sent) == 1
    assert "화면 피드" in sent[0].content and "연속 3회" in sent[0].content


@then(parsers.parse("시스템 알림은 {count:d}건이다"))
def _count(env, count):
    assert len(env.notifier.sent) == count
    assert all(url == SYSTEM_WEBHOOK for url, _ in env.notifier.sent)


@then(parsers.re(r"마지막 시스템 알림에 (?P<words>.+)(?:가|이) 있다$"))
def _last_contains(env, words):
    text = env.notifier.texts()[-1]
    for word in words.split(", "):
        assert word.strip('"') in text, (word, text)


@then("시스템 알림에 피드 주소는 없다")
def _no_url(env, ctx):
    for _, url in ctx.feeds.values():
        assert all("example.com" not in text and url not in text for text in env.notifier.texts())


@then(parsers.parse('피드 "{name}"의 연속 실패 횟수는 {count:d}이다'))
def _fail_count(env, ctx, name, count):
    feed = env.feeds.get(ctx.feeds[name][0])
    assert feed is not None and feed.fail_count == count
