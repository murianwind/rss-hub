"""44_upload_guard.feature: 업로드 크기 제한."""

import asyncio
import gc
import os
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when
from starlette.requests import Request

from rss_hub.web.uploads import UploadRejected, read_upload_form
from tests.bdd.binding import bind
from tests.fakes.viewer_world import open_world
from tests.keywords.browser import BROWSER
from tests.keywords.page import text_of

bind(globals(), "44_upload_guard.feature", [f"UPL-{n:02d}" for n in range(1, 9)])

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
    monkeypatch.setattr("rss_hub.web.uploads.UPLOAD_OVERHEAD", 10)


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


def _small_upload(world, screen):
    """작은 파일을 올리는 요청(복원은 확인 표시와 함께)."""
    data = {"confirm": "yes"} if screen == "백업 복원" else None
    return world.client.build_request(
        "POST", SCREENS[screen][0], files={"file": ("a.txt", b"x")}, data=data, headers=BROWSER
    )


@given(parsers.parse('"{screen}"의 한도가 올릴 요청의 크기보다 {short:d}바이트 작다'))
def _limit_just_under(world, monkeypatch, screen, short):
    size = int(_small_upload(world, screen).headers["content-length"])
    _, module, limit = SCREENS[screen]
    monkeypatch.setattr(f"{module}.{limit}", 10)
    monkeypatch.setattr("rss_hub.web.uploads.UPLOAD_OVERHEAD", size - short - 10)


@when(parsers.parse('작은 파일을 "{screen}"에 올린다'))
def _upload_small(world, ctx, screen):
    ctx.response = world.client.send(_small_upload(world, screen))


@then("응답은 413이다")
def _is_413(ctx):
    assert ctx.response.status_code == 413


@then("응답은 크기 때문에 거부되지 않고 파일 내용 검사로 넘어간다")
def _not_refused_for_size(ctx):
    # 내용이 올바른 파일이 아니라서 400이지만, 크기 안내가 아니라 내용에 대한 안내여야 한다
    assert ctx.response.status_code == 400 and "파일이 너무 큼" not in text_of(ctx.response)


def _open_files() -> int:
    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("열린 파일 수를 세는 /proc/self/fd가 있는 환경(Linux)에서만 확인한다")
    return len(os.listdir("/proc/self/fd"))


async def _rejected_big_upload(limit: int) -> None:
    head = (
        b'--xyz\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n"
    )
    chunks = iter([head, *[b"x" * 500_000] * 6])  # 닫는 경계 없이 3MB

    async def receive():
        return {"type": "http.request", "body": next(chunks), "more_body": True}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/x",
        "query_string": b"",
        "headers": [(b"content-type", b"multipart/form-data; boundary=xyz")],
    }
    with pytest.raises(UploadRejected):
        await read_upload_form(Request(scope, receive), limit, max_files=1)


@when("파일 부분이 임시 파일로 넘어갈 만큼 큰 본문을 한도에서 여러 번 거부당한다")
def _reject_big_bodies(ctx):
    gc.collect()
    ctx.before = _open_files()
    for _ in range(10):
        asyncio.run(_rejected_big_upload(2_000_000 - 200_000))  # 한도(멀티파트 몫 포함)는 2MB


@then("열린 파일의 수는 늘지 않았다")
def _no_leftover_files(ctx):
    gc.collect()
    assert _open_files() == ctx.before


@when(parsers.parse('자릿수가 {digits:d}인 길이 머리글로 "{screen}"에 올린다'))
def _many_digits(world, ctx, digits, screen):
    ctx.response = world.client.post(
        SCREENS[screen][0], content=b"x", headers={**MULTIPART, "content-length": "9" * digits}
    )


@when(parsers.parse('올릴 요청의 크기 앞에 0을 {zeros:d}개 붙인 길이 머리글로 "{screen}"에 올린다'))
def _leading_zeros(world, ctx, zeros, screen):
    request = _small_upload(world, screen)
    request.headers["content-length"] = "0" * zeros + request.headers["content-length"]
    ctx.response = world.client.send(request)


@when(parsers.parse('0으로만 된 자릿수 {zeros:d}의 길이 머리글로 "{screen}"에 올린다'))
def _only_zeros(world, ctx, zeros, screen):
    request = _small_upload(world, screen)
    request.headers["content-length"] = "0" * zeros
    ctx.response = world.client.send(request)
