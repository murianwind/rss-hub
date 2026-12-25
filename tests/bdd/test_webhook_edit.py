"""45_webhook_edit.feature: 등록한 웹훅의 이름과 주소를 바꾼다."""

import html as html_module
import re
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from tests.bdd.binding import bind
from tests.keywords.browser import BROWSER, post
from tests.keywords.page import text_of

bind(globals(), "45_webhook_edit.feature", [f"WHE-{n:02d}" for n in range(1, 10)])

FIRST_URLS = {
    "dev": "https://discord.com/api/webhooks/1/DEVTOKEN",
    "OTT": "https://discord.com/api/webhooks/2/OTTTOKEN",
}
MISSING_ID = 999
SECRET_FIELD_IDS = ("webhook_url", "edit_url", "openrouter_key")


@pytest.fixture
def ctx():
    return SimpleNamespace(response=None, ids={})


def webhook_id(world, name):
    return next(w.id for w in world.parts.settings.list_webhooks() if w.name == name)


@given("서비스가 시작되어 있다")
def _started(world):
    assert world.get("/healthz").status_code == 200


@given(
    parsers.parse(
        '웹훅 "{first}"와 "{second}"가 등록되어 있고 '
        '"{system}"가 시스템 알림 웹훅으로 지정되어 있다'
    )
)
def _registered(world, ctx, first, second, system):
    settings = world.parts.settings
    for name in (first, second):
        ctx.ids[name] = settings.add_webhook(name, FIRST_URLS[name])
    settings.set_webhook_roles(default_id=None, system_id=ctx.ids[system])


@when(
    parsers.re(
        r'웹훅 "(?P<name>[^"]+)"를 이름 "(?P<new>[^"]*)", 주소 "(?P<url>[^"]*)"으로 수정한다'
    )
)
def _edit(world, ctx, name, new, url):
    ctx.response = post(
        world,
        f"/settings/webhooks/{ctx.ids[name]}/edit",
        name=new,
        url=url,
        next="/discord",
    )


@when(parsers.re(r'없는 웹훅을 이름 "(?P<new>[^"]*)", 주소 "(?P<url>[^"]*)"으로 수정한다'))
def _edit_missing(world, ctx, new, url):
    ctx.response = post(
        world, f"/settings/webhooks/{MISSING_ID}/edit", name=new, url=url, next="/discord"
    )


@when(parsers.parse('Discord 화면에서 웹훅 "{name}"의 수정을 누른다'))
def _open_edit(world, ctx, name):
    page = world.client.get("/discord", headers=BROWSER).text
    link = re.search(rf'href="(/discord\?edit={ctx.ids[name]})"', page)
    assert link is not None, "수정 링크가 없다"
    ctx.response = world.client.get(link.group(1), headers=BROWSER)
    assert ctx.response.status_code == 200


@then(parsers.parse('웹훅 목록은 "{names}"이다'))
def _names(world, ctx, names):
    if ctx.response is not None and ctx.response.status_code == 303:
        assert ctx.response.headers["location"].startswith("/discord")
    assert [w.name for w in world.parts.settings.list_webhooks()] == names.split(", ")


@then(parsers.parse('시스템 알림 웹훅은 "{name}"이다'))
def _system_role(world, name):
    assert world.parts.settings.snapshot().webhook_system_id == webhook_id(world, name)


@then(parsers.parse('웹훅 "{name}"의 주소는 "{url}"이다'))
def _url(world, name, url):
    assert world.parts.settings.get_webhook_url(webhook_id(world, name)) == url


@then(parsers.parse('웹훅 "{name}"의 주소는 처음 등록한 주소 그대로이다'))
def _url_kept(world, ctx, name):
    original = next(n for n, i in ctx.ids.items() if i == webhook_id(world, name))
    assert world.parts.settings.get_webhook_url(webhook_id(world, name)) == FIRST_URLS[original]


@then(parsers.parse('변경 이력에 "{summary}"이 남는다'))
def _audit(world, summary):
    assert summary in [entry.summary for entry in world.parts.settings.audit_log()]


@then(parsers.re(r'응답은 (?P<status>\d+)이고 "(?P<message>[^"]+)" 안내가 있다'))
def _refused(ctx, status, message):
    assert ctx.response.status_code == int(status)
    assert message in text_of(ctx.response)


@then("웹훅마다 한 줄에 이름과 시험, 수정, 삭제가 있다")
def _rows(ctx):
    rows = re.findall(r'<li class="wh-row[^"]*">(.*?)</li>', ctx.response.text, re.S)
    assert len(rows) == 2
    for row, name in zip(rows, ("dev", "OTT"), strict=True):
        assert all(word in row for word in (name, "시험", "수정", "삭제"))


@then(
    parsers.parse('웹훅 "{name}"의 수정 양식에는 이름 "{value}"가 채워져 있고 주소 칸은 비어 있다')
)
def _form(ctx, name, value):
    form = re.search(
        rf'<form method="post" action="/settings/webhooks/{ctx.ids[name]}/edit"(.*?)</form>',
        ctx.response.text,
        re.S,
    )
    assert form is not None
    assert f'name="name" value="{html_module.escape(value)}"' in form.group(1)
    url_input = re.search(r'<input[^>]*name="url"[^>]*>', form.group(1))
    assert url_input is not None
    assert "value=" not in url_input.group(0)


@then("웹훅 등록, 웹훅 수정, OpenRouter 키 칸은 비밀번호 칸이 아니고 가려진 글자 칸이다")
def _masked_not_password(world, ctx):
    models = world.client.get("/models", headers=BROWSER).text
    pages = ctx.response.text + models
    assert 'type="password"' not in pages
    for field_id in SECRET_FIELD_IDS:
        field = re.search(rf'<input[^>]*id="{field_id}"[^>]*>', pages)
        assert field is not None, field_id
        for attribute in (
            'type="text"',
            'class="masked"',
            'autocomplete="off"',
            'autocorrect="off"',
        ):
            assert attribute in field.group(0), (field_id, attribute)
    css = world.client.get("/static/app.css").text
    assert re.search(r"\.masked\s*\{[^}]*-webkit-text-security:\s*disc", css)


@then("주소 칸에는 비워 두면 지금 주소를 그대로 쓴다는 안내가 있다")
def _hint(ctx):
    assert "비워 두면 지금 주소를 그대로 씁니다" in text_of(ctx.response)


@then("저장한 웹훅 주소는 화면 어디에도 없다")
def _no_secret(ctx):
    for url in FIRST_URLS.values():
        assert url.rsplit("/", 1)[1] not in ctx.response.text


@then("변경 이력에 웹훅 수정은 남지 않는다")
def _no_audit(world):
    assert not any("수정됨" in entry.summary for entry in world.parts.settings.audit_log())
