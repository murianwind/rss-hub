"""상태를 바꾸는 요청의 처리 방식: 이벤트 루프를 막지 않고, 동시에 와도 안전하다."""

import asyncio
import inspect
import threading
from contextlib import contextmanager, suppress
from types import SimpleNamespace

from rss_hub.domain.models import FreeModel
from rss_hub.services.importer import ImportService, PreviewExpired
from rss_hub.services.model_benchmark import BenchmarkRunner
from rss_hub.storage.import_staging import ImportStagingRepository
from rss_hub.storage.models import ModelRepository
from rss_hub.web.app import create_app
from rss_hub.web.uploads import BAD_LENGTH, LimitBody
from tests.keywords.browser import BROWSER

# 본문을 흘려 받아야 해서 async인 처리기. DB 일은 스레드 풀에서 한다
UPLOADS = {"/backup/restore", "/import/preview"}


def _routes(routes):
    for route in routes:
        router = getattr(route, "original_router", None)  # include_router로 붙인 묶음
        yield from _routes(router.routes) if router else (route,)


def test_only_upload_handlers_run_on_the_event_loop(tmp_path):
    on_loop = {
        route.path
        for route in _routes(create_app(data_dir=tmp_path).routes)
        if "POST" in (getattr(route, "methods", None) or ())
        and inspect.iscoroutinefunction(route.endpoint)
    }
    assert on_loop == UPLOADS


def test_a_bad_length_header_on_an_ordinary_form_is_refused(world):
    response = world.client.post(
        "/settings",
        content=b"x",
        headers={**BROWSER, "content-length": "abc"},
    )
    assert response.status_code == 400 and response.text == BAD_LENGTH


def test_a_request_cut_off_before_its_body_ends_never_reaches_the_handler():
    reached, sent = [], []
    messages = iter(
        [{"type": "http.request", "body": b"a", "more_body": True}, {"type": "http.disconnect"}]
    )

    async def app(scope, receive, send):
        reached.append(scope)

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/settings", "headers": []}
    asyncio.run(LimitBody(app)(scope, receive, send))

    assert reached == [] and sent == []


def _race(call):
    """두 스레드가 같은 일을 동시에 하게 해서 (결과 목록, 예외 목록)을 돌려준다."""
    results, errors = [], []

    def run():
        try:
            results.append(call())
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    return results, errors


def _meet_after(monkeypatch, owner, name):
    """owner.name이 값을 읽은 직후에 두 호출이 만나게 한다(확인 뒤 쓰기의 틈을 벌린다)."""
    barrier = threading.Barrier(2)
    original = getattr(owner, name)

    def slow(*args, **kwargs):
        found = original(*args, **kwargs)
        with suppress(threading.BrokenBarrierError):
            barrier.wait(0.5)  # 한 번에 하나만 들어오게 막혀 있으면 만나지 못하고 지나간다
        return found

    monkeypatch.setattr(owner, name, slow)


def test_two_benchmark_starts_at_once_run_only_one(world, monkeypatch):
    models = ModelRepository(world.parts.db, world.parts.clock)
    models.save_scan([FreeModel("a/b:free", "b", 1000, True)])
    spawned = []
    runner = BenchmarkRunner(service=None, models=models, spawn=spawned.append)
    _meet_after(monkeypatch, models, "running_run")

    results, errors = _race(lambda: runner.start(["a/b:free"]))

    assert errors == []
    assert sorted(r.status for r in results) == ["busy", "started"] and len(spawned) == 1


def test_two_confirms_of_one_import_preview_apply_it_once(world, monkeypatch):
    staging = ImportStagingRepository(world.parts.db, world.parts.clock)
    service = ImportService(feeds=world.feeds, staging=staging, clock=world.parts.clock)
    opml = (
        b'<opml><body><outline type="rss" text="A" xmlUrl="https://a.example/rss"/></body></opml>'
    )
    token = service.preview("subs.opml", opml).token
    _meet_after(monkeypatch, staging, "load")

    results, errors = _race(lambda: service.confirm(token))

    assert [type(e) for e in errors] == [PreviewExpired]
    assert [r.created for r in results] == [1]


def test_two_category_adds_at_once_create_one_without_error(world, monkeypatch):
    barrier = threading.Barrier(2)
    real = world.parts.db.connect

    @contextmanager
    def connect(**kwargs):
        with real(**kwargs) as conn:
            yield _Meeting(conn, barrier)

    monkeypatch.setattr(world.parts.db, "connect", connect)

    results, errors = _race(lambda: world.feeds.get_or_create_category("새 분류"))

    assert errors == []
    assert sorted(created for _, created in results) == [False, True]


class _Meeting:
    """이름 조회 직후에 만나게 하는 연결."""

    def __init__(self, conn, barrier):
        self._conn, self._barrier = conn, barrier

    def execute(self, sql, *args):
        cursor = self._conn.execute(sql, *args)
        if sql.startswith("SELECT id FROM categories"):
            row = cursor.fetchone()
            with suppress(threading.BrokenBarrierError):
                self._barrier.wait(0.5)
            return SimpleNamespace(fetchone=lambda: row)
        return cursor
