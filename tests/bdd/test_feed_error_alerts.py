"""46_feed_error_alerts.feature: 피드 점검이 계속 실패하면 시스템 알림으로 알린다."""

from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from tests.bdd.binding import bind
from tests.fakes.collect_env import CollectEnv
from tests.fakes.entries import today

bind(globals(), "46_feed_error_alerts.feature", [f"FEA-{n:02d}" for n in range(1, 9)])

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
