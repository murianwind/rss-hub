"""블로그의 링크 카드(네이버, 티스토리)를 제목 링크 한 줄로 바꾼다.

카드의 썸네일, 설명, 사이트 주소는 버린다. fulltext의 해석된 트리를 제자리에서 고친다.
"""

from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

_NAVER_CARD = "se-oglink"
_NAVER_TITLE = "se-oglink-title"


class TreeNode(Protocol):
    """fulltext가 해석한 트리의 요소."""

    tag: str
    attrs: dict[str, str]
    children: list[Any]
    authored: bool


def _classes(node: TreeNode) -> list[str]:
    return node.attrs.get("class", "").split()


def _is_card(node: TreeNode) -> bool:
    if node.tag == "figure":
        return node.attrs.get("data-ke-type") == "opengraph"  # 티스토리
    return _NAVER_CARD in _classes(node)


def _elements(node: TreeNode) -> list[TreeNode]:
    """node와 그 안의 요소들(문서 순서)."""
    found: list[TreeNode] = []
    pending = [node]
    while pending:
        current = pending.pop()
        found.append(current)
        pending.extend(c for c in reversed(current.children) if not isinstance(c, str))
    return found


def _text(node: TreeNode) -> str:
    parts: list[str] = []
    pending: list[Any] = [node]
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            parts.append(current)
        else:
            pending.extend(reversed(current.children))
    return " ".join("".join(parts).split())


def _title(card: TreeNode, elements: list[TreeNode]) -> str:
    named = card.attrs.get("data-og-title", "").strip()  # 티스토리는 속성에 제목을 둔다
    if named:
        return named
    return next((_text(e) for e in elements if _NAVER_TITLE in _classes(e)), "")


def _child(parent: TreeNode, tag: str, attrs: dict[str, str]) -> TreeNode:
    make: Any = type(parent)  # 부모와 같은 종류의 요소를 만든다
    node: TreeNode = make(tag, attrs, parent)
    node.authored = True  # 글쓴이가 넣은 링크라서 링크 줄 거르기에 걸리지 않게 한다
    parent.children = [node]
    return node


def _collapse(card: TreeNode) -> None:
    elements = _elements(card)
    href = next((e.attrs["href"] for e in elements if e.tag == "a" and e.attrs.get("href")), "")
    label = _title(card, elements) or urlsplit(href).hostname
    if not href or not label:
        return  # 바꿀 링크가 없으면 그대로 둔다
    card.tag, card.attrs, card.authored = "div", {}, True
    _child(_child(card, "p", {}), "a", {"href": href}).children.append(label)


def collapse_link_cards(root: TreeNode, measure: Callable[[Any], object]) -> None:
    """root 아래의 모든 링크 카드를 제목 링크 한 줄로 바꾼다.

    measure는 요소의 글자 수를 재어 요소에 저장해 두는 함수다. 바꾸기 전에 재어 두어 본문 고르기와
    글 안 위치 계산(끝부분 홍보 자르기)이 카드를 줄였다고 달라지지 않게 한다.
    """
    pending = [root]
    while pending:
        node = pending.pop()
        if _is_card(node):
            measure(node)
            _collapse(node)
        else:
            pending.extend(c for c in node.children if not isinstance(c, str))
