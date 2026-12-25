"""블로그의 링크 카드(네이버, 티스토리)를 알아보고 제목 링크에 필요한 주소와 이름을 읽는다.

본문 고르기, 자르기, RSS와의 비교는 카드가 있는 그대로 하고, 마지막 출력에서만 fulltext가 카드를
제목 링크 한 줄로 낸다. 그래서 여기서는 트리를 고치지 않는다.
"""

from typing import Any, Protocol
from urllib.parse import urlsplit

_NAVER_CARD = "se-oglink"
_NAVER_TITLE = "se-oglink-title"


class TreeNode(Protocol):
    """fulltext가 해석한 트리의 요소."""

    tag: str
    attrs: dict[str, str]
    children: list[Any]


def _classes(node: TreeNode) -> list[str]:
    return node.attrs.get("class", "").split()


def is_link_card(node: TreeNode) -> bool:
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


def _host(href: str) -> str:
    """주소의 사이트 이름. 해석할 수 없는 주소면 빈 글자."""
    try:
        return urlsplit(href).hostname or ""
    except ValueError:  # 예: "http://["
        return ""


def card_link(card: TreeNode) -> tuple[str, str] | None:
    """(주소, 이름). 제목이 없으면 사이트 이름을 쓴다. 쓸 링크가 없으면 None(카드를 그대로 낸다)."""
    elements = _elements(card)
    href = next((e.attrs["href"] for e in elements if e.tag == "a" and e.attrs.get("href")), "")
    label = _title(card, elements) or _host(href)
    return (href, label) if href and label else None
