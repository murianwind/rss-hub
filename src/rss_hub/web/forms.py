"""양식 값을 읽는 공통 규칙.

본문을 읽으려면 await가 필요하지만 처리기는 DB를 쓰므로 일반 함수(def)여야 한다. async 처리기가
DB 잠금이나 웹훅 응답을 기다리면 이벤트 루프가 멈춰 모든 요청이 기다린다. 그래서 양식은 아래
의존성이 읽어서 처리기에 넘기고, 처리기는 스레드 풀에서 돈다.
"""

from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import FormData

MAX_LARGE_FORM_FIELDS = 5000  # 가져오기 확정: 피드마다 확인란이 하나씩 있다


async def _form(request: Request) -> FormData:
    return await request.form()


async def _large_form(request: Request) -> FormData:
    return await request.form(max_fields=MAX_LARGE_FORM_FIELDS)


Form = Annotated[FormData, Depends(_form)]
LargeForm = Annotated[FormData, Depends(_large_form)]


def id_or_none(value: object) -> int | None:
    """양식의 번호 칸. 비었거나 숫자가 아니면 None(지정 안 함)으로 본다."""
    text = str(value or "").strip()
    # isdigit()은 "²" 같은 위첨자도 참이라 int()가 예외를 내므로 isdecimal()로 가른다
    return int(text) if text.isdecimal() else None
