"""본문의 빈 줄 정리: 연속된 빈 줄은 한 줄로, 글 맨 앞뒤의 빈 줄은 없앤다.

입력은 sanitize_html을 거친 HTML이다(속성 값의 꺾쇠가 이스케이프돼 있어 태그 단위로 나눌 수 있다).
"""

import re

ONE_BLANK_LINE = "<div><br></div>"

_TOKEN = re.compile(r"(<[^>]*>)")
_TAG_NAME = re.compile(r"</?([a-zA-Z0-9]+)")
_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_BLOCKS = frozenset({"p", "div"})
_INLINE = frozenset(
    {
        "a", "abbr", "b", "code", "del", "em", "font", "i", "ins", "mark", "s", "small", "span",
        "strong", "sub", "sup", "u",
    }
)  # fmt: skip
_BOUNDARIES = _BLOCKS | {
    "blockquote", "caption", "dd", "dl", "dt", "figcaption", "figure", "h1", "h2", "h3", "h4",
    "h5", "h6", "hr", "li", "ol", "pre", "table", "ul",
}  # fmt: skip
_KEPT_AS_IS = frozenset({"pre", "table"})  # 코드와 표 안의 빈 줄은 모양의 일부다


class _Block:
    def __init__(self, start: int) -> None:
        self.start = start
        self.visible = False  # 보이는 글, 그림, 표 같은 것이 있는가
        self.marker = False  # 빈 줄로 보이게 하는 것(줄바꿈, 공백 문자)이 있는가


def _tag_name(token: str) -> str:
    match = _TAG_NAME.match(token)
    return match.group(1).lower() if match else ""


def _is_text(token: str) -> bool:
    return bool(_INVISIBLE.sub("", token).strip())


def _shows(token: str) -> bool:
    """빈 줄 덩어리 밖에서 화면에 무엇인가를 보여 주는 조각인가."""
    if not token.startswith("<"):
        return _is_text(token)
    name = _tag_name(token)
    return not token.startswith("</") and name not in _BLOCKS | _INLINE | {"br"}


def _blank_blocks(tokens: list[str]) -> dict[int, int]:
    """빈 줄인 가장 바깥 p, div와, 덩어리 사이에 홀로 있는 br의 시작과 끝 위치."""
    found: dict[int, int] = {}
    stack = [_Block(-1)]
    kept = paragraphs = 0
    at_boundary = True  # 바로 앞이 글의 처음이나 덩어리의 경계인가
    for index, token in enumerate(tokens):
        current = stack[-1]
        if not token.startswith("<"):
            current.visible |= _is_text(token)
            # 태그 사이의 줄바꿈과 띄어쓰기는 화면에 줄을 만들지 않는다
            current.marker |= "\xa0" in token or bool(_INVISIBLE.search(token))
            at_boundary &= not _is_text(token)
            continue
        name, closing = _tag_name(token), token.startswith("</")
        if name in _KEPT_AS_IS:
            kept += -1 if closing else 1
        if name == "br":
            current.marker = True
            if at_boundary and not paragraphs and not kept:  # p 안에는 덩어리를 넣을 수 없다
                found[index] = index
            continue
        at_boundary = name in _BOUNDARIES
        if name == "p":
            paragraphs += -1 if closing else 1
        if name in _BLOCKS and not closing:
            stack.append(_Block(index))
        elif name in _BLOCKS and len(stack) > 1:
            block = stack.pop()
            stack[-1].visible |= block.visible
            stack[-1].marker |= block.marker
            if block.marker and not block.visible and not kept:
                found[block.start] = index
        elif name not in _INLINE | _BLOCKS:
            current.visible = True
    return found


def collapse_blank_lines(html: str) -> str:
    tokens = _TOKEN.split(html)
    blanks = _blank_blocks(tokens)
    out: list[str] = []
    seen = False  # 앞에 보이는 것이 있었는가
    pending: int | None = None  # 뒤에 보이는 것이 나오면 한 줄을 남길 자리
    index = 0
    while index < len(tokens):
        if index in blanks:
            if seen and pending is None:
                pending = len(out)
                out.append("")
            index = blanks[index] + 1
            continue
        if _shows(tokens[index]):
            if pending is not None:
                out[pending] = ONE_BLANK_LINE
                pending = None
            seen = True
        out.append(tokens[index])
        index += 1
    return "".join(out)
