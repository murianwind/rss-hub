"""44_upload_guard.feature: 업로드 크기 제한."""

from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from tests.bdd.binding import bind
from tests.fakes.viewer_world import open_world
from tests.keywords.browser import BROWSER
from tests.keywords.page import text_of

bind(globals(), "44_upload_guard.feature", [f"UPL-{n:02d}" for n in range(1, 4)])

SCREENS = {
    "백업 복원": ("/backup/restore", "rss_hub.web.backup", "MAX_BACKUP_BYTES"),
    "구독 가져오기": ("/import/preview", "rss_hub.web.importer", "MAX_UPLOAD_BYTES"),
}
MULTIPART = {**BROWSER, "content-type": "multipart/form-data; boundary=x"}
CHUNK = b"x" * 1000


@pytest.fixture
def world(tmp_path):
    with open_world(tmp_path) as opened:
        yield opened


@pytest.fixture
def ctx():
    return SimpleNamespace(response=None)


@given("서비스가 시작되어 있다")
def _started(world):
    assert world.get("/healthz").status_code == 200


@given(parsers.parse('"{screen}"의 최대 크기가 아주 작게 줄어 있다'))
def _tiny_limit(monkeypatch, screen):
    _, module, limit = SCREENS[screen]
    monkeypatch.setattr(f"{module}.{limit}", 10)
    monkeypatch.setattr(f"{module}.UPLOAD_OVERHEAD", 10)


@when(parsers.parse('길이 머리글이 "{value}"인 요청으로 "{screen}"에 올린다'))
def _bad_length(world, ctx, value, screen):
    ctx.response = world.client.post(
        SCREENS[screen][0], content=b"x", headers={**MULTIPART, "content-length": value}
    )


@when(parsers.parse('길이 머리글 없이 조각으로 나눠 한도를 넘는 본문을 "{screen}"에 올린다'))
def _chunked_body(world, ctx, screen):
    def chunks():
        for _ in range(5):
            yield CHUNK

    ctx.response = world.client.post(SCREENS[screen][0], content=chunks(), headers=MULTIPART)


@when(parsers.parse('길이 머리글은 1이지만 한도를 넘는 본문을 "{screen}"에 올린다'))
def _lying_length(world, ctx, screen):
    ctx.response = world.client.post(
        SCREENS[screen][0],
        content=CHUNK * 5,
        headers={**MULTIPART, "content-length": "1"},
    )


@then("응답은 400이고 요청 길이 머리글이 올바르지 않다는 안내가 있다")
def _bad_length_refused(ctx):
    assert ctx.response.status_code == 400
    assert "요청 길이 머리글이 올바르지 않음" in text_of(ctx.response)


@then("응답은 413이고 파일이 너무 크다는 안내가 있다")
def _too_large(ctx):
    assert ctx.response.status_code == 413 and "파일이 너무 큼" in text_of(ctx.response)
