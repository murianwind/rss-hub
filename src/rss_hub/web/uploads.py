"""파일 올리기 요청의 크기 제한.

길이 머리글(Content-Length)은 클라이언트가 말하는 값이다. 머리글만 보고 한도를 정하면 머리글이 없는
조각 전송(chunked)이나 거짓 머리글로 한도를 넘는 본문이 임시 파일로 쌓인다. 그래서 머리글은 빨리
거르는 데만 쓰고, 실제로 받는 본문의 누적 크기를 세어 한도를 넘으면 읽기를 멈춘다.
"""

from typing import Any

from starlette.datastructures import FormData
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rss_hub.web.security import SAFE_METHODS

UPLOAD_OVERHEAD = 200_000  # 멀티파트 머리말과 경계 문자열 몫
MAX_LENGTH_DIGITS = 18  # 10**18바이트는 어떤 한도보다 크다
BAD_LENGTH = "요청 길이 머리글이 올바르지 않음"
MAX_BODY_BYTES = 1024 * 1024  # 파일 올리기가 아닌 요청(양식, JSON)의 본문 한도
BODY_TOO_LARGE = "요청 본문이 너무 큼(최대 1MiB)"
# 파일을 받는 경로는 read_upload_form이 자기 한도를 지킨다
UPLOAD_PATHS = frozenset({"/backup/restore", "/import/preview"})


class UploadRejected(Exception):
    """올린 요청을 받지 않기로 했다. too_large가 아니면 요청 머리글이 잘못된 것이다."""

    def __init__(self, *, too_large: bool) -> None:
        super().__init__("too_large" if too_large else "bad_length")
        self.too_large = too_large


def _declared_length(request: Request) -> int:
    raw = request.headers.get("content-length")
    if raw is None:
        return 0
    if not (raw.isascii() and raw.isdigit()):
        raise UploadRejected(too_large=False)
    digits = raw.lstrip("0")  # 앞의 0은 값이 아니다("0001"은 1)
    if (
        len(digits) > MAX_LENGTH_DIGITS
    ):  # 어떤 한도보다 크다(아주 긴 숫자는 int() 변환 한도에도 걸린다)
        raise UploadRejected(too_large=True)
    return int(digits or "0")


async def read_upload_form(request: Request, max_file_bytes: int, **options: Any) -> FormData:
    """본문이 파일 한도(와 멀티파트 몫)를 넘지 않을 때만 양식으로 읽는다. 넘으면 UploadRejected."""
    limit = max_file_bytes + UPLOAD_OVERHEAD
    if _declared_length(request) > limit:
        raise UploadRejected(too_large=True)

    received = 0
    receive: Receive = request.receive

    async def counting() -> Message:
        nonlocal received
        message = await receive()
        received += len(message.get("body", b""))
        if received > limit:
            raise UploadRejected(too_large=True)  # 더 읽지 않는다
        return message

    return await Request(request.scope, counting).form(**options)


class LimitBody:
    """파일 올리기가 아닌 상태 변경 요청의 본문이 한도를 넘으면 처리기에 넘기지 않는다.

    한도가 작아서 본문을 먼저 다 받은 뒤 처리기에 그대로 다시 건넨다.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in SAFE_METHODS
            or scope["path"] in UPLOAD_PATHS
        ):
            await self._app(scope, receive, send)
            return
        try:
            if _declared_length(Request(scope)) > MAX_BODY_BYTES:
                raise UploadRejected(too_large=True)
            body = await _read_within(receive, MAX_BODY_BYTES)
        except UploadRejected as rejected:
            response = (
                PlainTextResponse(BODY_TOO_LARGE, status_code=413)
                if rejected.too_large
                else PlainTextResponse(BAD_LENGTH, status_code=400)
            )
            await response(scope, receive, send)
            return
        if body is None:  # 다 보내기 전에 연결이 끊겼다
            return
        pending: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay() -> Message:
            return pending.pop() if pending else await receive()

        await self._app(scope, replay, send)


async def _read_within(receive: Receive, limit: int) -> bytes | None:
    """본문 전체. 한도를 넘으면 더 읽지 않고 UploadRejected, 중간에 끊기면 None."""
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body += message.get("body", b"")
        if len(body) > limit:
            raise UploadRejected(too_large=True)
        if not message.get("more_body", False):
            return bytes(body)
