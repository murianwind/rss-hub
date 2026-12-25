"""원문 페이지(HTML)에서 본문만 뽑는다. 외부 라이브러리 없이 표준 라이브러리로 만든다.

방법: 페이지를 가벼운 트리로 읽고, 메뉴, 스크립트, 댓글 같은 덩어리를 빼고, 문단 글자 수는 많고
링크는 적은 덩어리를 본문으로 고른다(큰 덩어리를 골라도 그 안에 거의 같은 점수의 자식이 있으면
자식으로 내려간다). 점수는 덩어리마다 한 번만 계산한다(악의적으로 큰 페이지에서도 선형 시간).
뽑은 HTML은 반드시 sanitize_html을 거쳐 돌려준다(스크립트, 이벤트 속성,
위험한 주소는 여기서 사라진다).
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from itertools import islice
from urllib.parse import urljoin, urlsplit

from rss_hub.domain.link_cards import card_link, is_link_card
from rss_hub.domain.sanitize import (
    emoji_text,
    image_address,
    is_caption_box,
    sanitize_html,
)
from rss_hub.domain.text import unescape_entities

MIN_TEXT_LENGTH = 200  # 이보다 짧으면 본문을 찾지 못한 것으로 본다
MAX_DEPTH = 120  # 이보다 깊은 중첩은 잘라서 재귀가 넘치지 않게 한다
MAX_NODES = 60000
MAX_OUTPUT_CHARS = 400_000
MAX_CONTROL_LABEL = 30  # 단추 상자에 적힌 이름표의 최대 글자 수
MAX_DURATION_LENGTH = 8  # 재생 시간 표기(1:02:03)의 최대 글자 수
NEWS_ITEM_LENGTH = 20  # 항목 평균 글자 수가 이 이상이면 기사 제목 모음(메뉴는 더 짧다)

_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
# 본문이 아닌 것: 통째로 버린다
_DROP = frozenset(
    {
        "script", "style", "noscript", "nav", "aside", "footer", "header", "form", "iframe",
        "svg", "button", "select", "template", "object", "canvas", "dialog", "head", "title",
    }
)  # fmt: skip
# 닫는 태그를 생략할 수 있는 요소: (여는 태그가 닫는 요소들, 찾을 때 넘지 않는 바깥 틀)
# https://html.spec.whatwg.org/multipage/syntax.html#optional-tags
_IMPLIED_END = {
    "li": (frozenset({"li"}), frozenset({"ul", "ol", "menu"})),
    "dt": (frozenset({"dt", "dd"}), frozenset({"dl"})),
    "dd": (frozenset({"dt", "dd"}), frozenset({"dl"})),
    "tr": (frozenset({"tr"}), frozenset({"table"})),
    "td": (frozenset({"td", "th"}), frozenset({"tr", "table"})),
    "th": (frozenset({"td", "th"}), frozenset({"tr", "table"})),
    **{
        section: (frozenset({"thead", "tbody", "tfoot", "tr"}), frozenset({"table"}))
        for section in ("thead", "tbody", "tfoot")
    },
}
# 열려 있는 문단을 닫는 요소
_ENDS_PARAGRAPH = frozenset(
    {
        "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
        "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
        "hr", "menu", "nav", "ol", "p", "pre", "section", "table", "ul",
    }
)  # fmt: skip
# 문단을 찾아 올라갈 때 넘어갈 수 있는 글자 꾸밈 요소
_PHRASING = frozenset(
    {
        "a", "abbr", "b", "code", "em", "font", "i", "mark", "s", "small", "span", "strong",
        "sub", "sup", "u",
    }
)  # fmt: skip
_CANDIDATES = frozenset({"article", "main", "section", "div", "td", "body"})
_KEEP_ATTRS = frozenset(
    {"href", "src", "alt", "title", "colspan", "rowspan", "lang", "width", "height"}
)
# 본문이 아닌 덩어리의 클래스/아이디. 이름 전체(공백으로 나눈 토큰)가 이 낱말로 시작할 때만 본다.
# 그래서 "has-sidebar" 같은 래퍼 이름은 걸리지 않는다.
_NEGATIVE_TOKEN = re.compile(
    r"^(comments?|respond|reply|related|share|sharing|social|sidebar|widgets?|promo|banner|sponsor|"
    r"advert\w*|ads?|breadcrumbs?|pagination|recommend\w*|subscribe|newsletter|cookie\w*|"
    r"popup|modal|"
    r"menu|nav\w*|footer|crumbs|notice|dropdown|reading[-_]list|events?|recorded|aside|"
    r"excerpt|post-excerpt|post-footer)([-_].*)?$",
    re.I,
)
# 이름 안에 이 낱말이 들어 있으면 잡음으로 본다(예: typo-sofia-eyebrow-2, post-meta)
_NEGATIVE_PART = re.compile(
    r"eyebrow|kicker|byline|dateline|breadcrumb|crumbs|post-meta|entry-meta|article-meta|"
    r"reading-?time|readtime|paywall|opengraph|link-?preview|link-?card|oembed|"
    r"ai-?summary|ai-?box|audio-?player|[-_]tts\b|related-(?:content|articles?|posts?|stories|links)|"
    r"[-_]tout\b",
    re.I,
)
_BODY_LAYOUT = re.compile(  # 본문과 옆단을 함께 담는 틀(그 안의 옆단 이름은 빼고)
    r"sidebar[-_]layout(?!(?:(?!--).)*(?:sidebar|aside|widget))", re.I
)
_STRUCTURAL = frozenset({"body", "main", "article"})

# 영상은 재생하지 않고 "영상 보기" 링크로 바꾼다. 프레임은 알려진 영상 사이트의 것만 바꾼다
# (아무 프레임이나 영상으로 취급하면 광고와 지도가 "영상 보기"로 둔갑한다).
_VIDEO_HOSTS = (
    "youtube.com", "youtube-nocookie.com", "youtu.be", "vimeo.com", "dailymotion.com",
    "tv.naver.com", "nmv.naver.com", "tv.kakao.com", "twitch.tv",
)  # fmt: skip
_FRAME_TAGS = frozenset({"iframe", "embed", "object"})
_MEDIA_TAGS = _FRAME_TAGS | {"video", "audio"}  # 주소가 없거나 쓸 수 없으면 대체 문구까지 지운다
_YOUTUBE_EMBED = re.compile(r"^/(?:embed|v)/([\w-]{6,20})$")
_VIMEO_EMBED = re.compile(r"^/video/(\d{1,12})$")
MAX_MEDIA_LINKS = 20
VIDEO_LABEL = "영상 보기"
AUDIO_LABEL = "오디오 듣기"
_POSITIVE = re.compile(r"article|post|entry|content|story|text|body|main", re.I)


def _is_negative(attrs: dict[str, str]) -> bool:
    tokens = f"{attrs.get('class', '')} {attrs.get('id', '')}".split()
    if "Blog" in tokens:  # Blogger는 본문 상자 이름이 "widget Blog"다
        tokens = [token for token in tokens if token != "widget"]
    return any(
        (_NEGATIVE_TOKEN.match(token) and not _BODY_LAYOUT.match(token))
        or _NEGATIVE_PART.search(token)
        for token in tokens
    )


class _Node:
    __slots__ = ("attrs", "authored", "children", "dropped", "metrics", "parent", "tag")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_Node | None") -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_Node | str] = []
        self.metrics: tuple[int, int, int] | None = None  # (글자 수, 링크 글자 수, 문단 수)
        # 작성자의 글만 담는 영역(과 그 안)인가. 노드마다 한 번만 정한다(조상을 거듭 훑지 않는다)
        self.authored: bool = (parent is not None and parent.authored) or (
            _AUTHORED_CLASS in attrs.get("class", "").split()
        )
        named_noise = tag not in _STRUCTURAL and not self.authored and _is_negative(attrs)
        self.dropped = tag in _DROP or named_noise


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {}, None)
        self._current = self.root
        self._depth = 0
        self._count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._count += 1
        if self._count > MAX_NODES:
            return
        self._close_implied(tag)
        node = _Node(tag, {k: (v or "") for k, v in attrs}, self._current)
        self._current.children.append(node)
        if tag not in _VOID and self._depth < MAX_DEPTH:
            self._current = node
            self._depth += 1

    def handle_endtag(self, tag: str) -> None:
        walker = self._current
        while walker is not self.root:
            if walker.tag == tag:
                self._close(walker)
                return
            walker = walker.parent or self.root  # 열려 있는 것 중에 없으면(짝 없는 닫는 태그) 무시

    def _close_implied(self, tag: str) -> None:
        """이 태그가 열리면서 끝나는 문단, 목록 항목, 표의 칸을 닫는다."""
        if tag in _ENDS_PARAGRAPH:
            walker = self._current
            while walker.tag in _PHRASING:
                walker = walker.parent or self.root
            if walker.tag == "p":
                self._close(walker)
        if tag not in _IMPLIED_END:
            return
        ended, boundary = _IMPLIED_END[tag]
        outermost = None
        walker = self._current
        while walker is not self.root and walker.tag not in boundary:
            if walker.tag in ended:
                outermost = walker
            walker = walker.parent or self.root
        if outermost is not None:
            self._close(outermost)

    def _close(self, node: _Node) -> None:
        """node와 그 안에서 아직 열려 있는 요소를 모두 닫는다."""
        walker = self._current
        while walker is not self.root:
            self._depth -= 1
            parent = walker.parent or self.root
            if walker is node:
                self._current = parent
                return
            walker = parent

    def handle_data(self, data: str) -> None:
        if data.strip():
            self._current.children.append(data)


def _signature(node: _Node) -> str:
    return f"{node.attrs.get('class', '')} {node.attrs.get('id', '')}"


def _measure(node: _Node) -> tuple[int, int, int]:
    """(글자 수, 링크 안의 글자 수, 문단 수). 버리는 덩어리는 세지 않고, 결과는 노드에 저장한다."""
    if node.metrics is not None:
        return node.metrics
    if node.dropped:
        node.metrics = (0, 0, 0)
        return node.metrics
    text = links = paragraphs = 0
    for child in node.children:
        if isinstance(child, str):
            text += len(child.strip())
        else:
            t, link, p = _measure(child)
            text, links, paragraphs = text + t, links + link, paragraphs + p
    if node.tag == "a":
        links = text  # 링크 안의 글자는 모두 링크 글자다
    node.metrics = (text, links, paragraphs + (1 if node.tag == "p" else 0))
    return node.metrics


def _raw(node: _Node) -> float:
    """가산점 없는 점수: 글자 수에서 링크 글자를 크게 깎고 문단 수를 더한다."""
    text, links, paragraphs = _measure(node)
    return float(text - 2 * links + 25 * paragraphs)


def _score(node: _Node) -> float:
    """후보를 고를 때의 점수: 순수 점수에 article, main, 본문스러운 이름의 가산점을 더한다."""
    score = _raw(node)
    if node.tag in ("article", "main"):
        return score * 1.2
    if _POSITIVE.search(_signature(node)):
        return score * 1.15
    return score


def _candidates(node: _Node, found: list[_Node], depth: int = 0) -> None:
    if node.dropped or depth > MAX_DEPTH:
        return
    if node.tag in _CANDIDATES:
        found.append(node)
    for child in node.children:
        if not isinstance(child, str):
            _candidates(child, found, depth + 1)


def _nearest_candidates(node: _Node) -> list[_Node]:
    """node 바로 아래에서 처음 만나는 후보들(후보 안으로는 더 들어가지 않는다)."""
    found: list[_Node] = []
    pending = [c for c in node.children if not isinstance(c, str)]
    while pending:
        child = pending.pop()
        if child.dropped:
            continue
        if child.tag in _CANDIDATES:
            found.append(child)
        else:
            pending.extend(c for c in child.children if not isinstance(c, str))
    return found


def _is_named_body(node: _Node) -> bool:
    return node.tag in ("article", "main") or bool(_POSITIVE.search(_signature(node)))


def _link_post(found: list[_Node]) -> _Node | None:
    """글 모음처럼 링크가 대부분인 글은 점수가 음수라 고를 덩어리가 없다.

    본문이라고 이름 붙은 덩어리 가운데 글자가 거의 다 들어 있는 가장 안쪽 것을 고른다.
    """
    named = [n for n in found if _is_named_body(n)]
    most = max((_measure(n)[0] for n in named), default=0)
    if most < MIN_TEXT_LENGTH:
        return None
    # found는 바깥에서 안쪽 순서라서 마지막 것이 가장 안쪽이다
    return [n for n in named if _measure(n)[0] >= 0.85 * most][-1]


def _best(root: _Node) -> _Node | None:
    found: list[_Node] = []
    _candidates(root, found)
    if not found:
        return None
    scored = [(_score(node), index, node) for index, node in enumerate(found)]
    scored.sort(key=lambda item: (-item[0], item[1]))  # 점수 높은 순, 같으면 문서에서 먼저 나온 것
    best = scored[0][2]
    text, links, _ = _measure(best)
    if text < MIN_TEXT_LENGTH or (2 * links > text and not _is_named_body(best)):
        return _link_post(found) or best  # 링크 모음 글: 이름 붙은 본문을 고른다
    while True:  # 거의 같은 점수의 자식이 있으면 더 좁은 쪽(본문에 가까운 쪽)으로 내려간다
        # article/main 가산점이 붙은 바깥 덩어리가 본문 블록을 가리지 못하도록 순수 점수로 비교한다
        raw = _raw(best)
        deeper = [(_raw(c), c) for c in _nearest_candidates(best)]
        deeper = [item for item in deeper if item[0] >= 0.85 * raw]
        if not deeper:
            while best.parent is not None and best.parent.authored:
                best = best.parent  # 작성 영역은 일부만 고르지 않는다
            return best
        deeper.sort(key=lambda item: -item[0])
        best = deeper[0][1]


def _host_is_video_site(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == site or host.endswith("." + site) for site in _VIDEO_HOSTS)


def _watch_address(url: str) -> str:
    """재생용 임베드 주소를 사람이 보는 영상 페이지 주소로 바꾼다(모르는 모양이면 그대로)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.endswith(("youtube.com", "youtube-nocookie.com")):
        found = _YOUTUBE_EMBED.match(parts.path)
        if found:
            return f"https://www.youtube.com/watch?v={found.group(1)}"
    if host == "player.vimeo.com":
        found = _VIMEO_EMBED.match(parts.path)
        if found:
            return f"https://vimeo.com/{found.group(1)}"
    return url


def _is_decorative_video(node: _Node) -> bool:
    """소리 조절 막대 없이 저절로 재생되거나 반복되는 영상은 움직이는 장식(GIF 대용)이다."""
    return ("autoplay" in node.attrs or "loop" in node.attrs) and "controls" not in node.attrs


def _media_link(node: _Node, base_url: str) -> tuple[str, str] | None:
    """영상, 소리, 영상 프레임이면 (글자, 주소). 쓸 수 없으면 None."""
    tag = node.tag
    if tag not in _FRAME_TAGS and tag not in ("video", "audio"):
        return None
    if tag == "video" and _is_decorative_video(node):
        return None
    raw = node.attrs.get("src") or (node.attrs.get("data") if tag == "object" else "")
    if not raw and tag in ("video", "audio"):
        for child in node.children:
            if not isinstance(child, str) and child.tag == "source" and child.attrs.get("src"):
                raw = child.attrs["src"]
                break
    if not raw:
        return None
    try:
        url = urljoin(base_url, re.sub(r"[\x00-\x20\x7f-\x9f]", "", raw))
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        return None
    if tag in _FRAME_TAGS:
        if not _host_is_video_site(host):
            return None
        return VIDEO_LABEL, _watch_address(url)
    return (AUDIO_LABEL if tag == "audio" else VIDEO_LABEL), url


_MARKERS = frozenset({
    "related", "related articles", "related posts", "related stories", "related reading",
    "related content", "you may also like", "you might also like", "recommended",
    "recommended for you", "read more", "read next", "advertisement", "comments",
    "leave a reply", "share this story", "share this article", "share this post", "tags",
    "explore more on these topics", "follow us", "about the author", "about the authors",
    "관련 글", "관련 기사", "관련 포스트", "함께 읽으면 좋은 글", "공유하기", "댓글", "태그",
    "이전 글", "다음 글", "posted in", "filed under",
})  # fmt: skip
_MARKER_PREFIXES = (
    "sign up for", "subscribe to", "subscribe and", "join our", "follow us",
    "share this", "explore more", "more from", "see more", "recorded at",
)  # fmt: skip
CUT_AFTER_SHARE = 0.4  # 글의 이만큼 이후에 나온 끝 안내만 자른다(앞쪽의 같은 낱말은 본문일 수 있다)
_LIST_TAGS = frozenset({"ul", "ol", "p", "div", "span", "section"})
_BLOCKS = frozenset(
    {"p", "div", "span", "section", "strong", "b", "h1", "h2", "h3", "h4", "h5", "h6"}
)
_LOGO = re.compile(r"(^|[^a-z])(logo|sprite|favicon|avatar|emoji|badge|icon)s?([^a-z]|$)", re.I)
_DURATION = re.compile(r"^\s*\d{1,2}:\d{2}(?::\d{2})?\s*$")
_DATE = re.compile(
    r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.? \d{1,2},? \d{4}"
    r"|\d{4}[-./]\d{1,2}[-./]\d{1,2}\.?|\d{4}년 ?\d{1,2}월 ?\d{1,2}일)$",
    re.I,
)
MAX_DATE_ZONE = 1500  # 글 맨 앞 이만큼 안의 날짜만 한 줄 날짜로 본다
MAX_LABEL = 40  # 목록 바로 앞의 짧은 이름표(예: Cybersecurity Guides)
MAX_PROMO_LABEL = 120  # 주소 줄 바로 앞의 소개 줄(예: [2027년 사업전략을 위한 책])
MAX_PROMO_BLOCK = 200  # 글 끝의 주소 줄 앞에서 홍보로 함께 뺄 수 있는 덩어리 하나의 최대 글자 수
MAX_PROMO_LEAD = 600  # 그렇게 함께 뺄 수 있는 앞쪽 덩어리 전체의 최대 글자 수
_BARE_URL = re.compile(r"^https?://\S+$", re.I)
LEAD_ZONE = (
    300  # 글 맨 앞 이만큼의 본문이 나오기 전까지가 "앞머리"(분류, 제목, 기자 줄 같은 군더더기 자리)
)
MAX_FURNITURE = 200  # 앞머리의 군더더기는 이보다 짧은 덩어리
MIN_BODY_AFTER = 300  # 끝 안내처럼 보이는 줄 뒤에 이만큼의 본문이 더 있으면 글 중간의 상자로 본다
PROMO_ZONE = 0.75  # 글의 이만큼 이후에 나온 홍보 문단만 뺀다
_PROMO = re.compile(
    r"^(want more|check out|read more|read next|read also|sign up|subscribe|follow us|"
    r"don'?t miss|click here|also read|see also|more from|get the latest)\b",
    re.I,
)
_INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff]")
_SENTENCE_END = re.compile(r"[.!?…。」”\"')\]]\s*$")
_FURNITURE_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "ul",
        "ol",
        "li",
        "dl",
        "dd",
        "dt",
        "time",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
    }
    | {"h6", "header", "blockquote"}
)  # 앞머리 군더더기가 될 수 있는 블록 요소(인라인 요소는 제외)
_CELLS = frozenset({"td", "th"})
_AUTHORED_CLASS = "se-main-container"  # 네이버 스마트에디터의 본문
_ROW_GROUPS = frozenset({"thead", "tbody", "tfoot"})
_INLINE_FURNITURE = frozenset({"span", "a", "em", "i", "strong", "b", "small", "label"})
_MEDIA_INSIDE = frozenset({"img", "figure", "picture", "pre", "table", "video", "audio", "code"})


def _holds_media(node: _Node) -> bool:
    """안에 그림이나 영상이 있는가. 영상 틀은 버리는 요소라도 링크로 남기므로 먼저 본다."""
    stack: list[_Node | str] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            continue
        if item.tag in _MEDIA_INSIDE or item.tag in _MEDIA_TAGS:
            return True
        if not item.dropped:
            stack.extend(item.children)
    return False


def _is_blank(node: _Node) -> bool:
    """글도 그림이나 영상도 없는가(단추와 아이콘만 있던 목록과 항목)."""
    return not _INVISIBLE.sub("", _own_text(node, 100)).strip() and not _holds_media(node)


def _is_button_list(node: _Node) -> bool:
    """단추를 담던 목록인가. 목록이나 항목째 버릴 것(공유, 관련 글)은 단추로 치지 않는다."""
    if node.tag not in ("ul", "ol") or node.dropped:
        return False
    return not any(not isinstance(c, str) and c.tag == "li" and c.dropped for c in node.children)


def _is_control_box(node: _Node) -> bool:
    """짧은 이름표와 빈 목록만 있는 상자(영상 플레이어의 화면 전환, 속도, 내려받기 단추)."""
    if node.tag not in ("div", "span", "section") or node.authored:
        return False
    lists = [c for c in node.children if not isinstance(c, str) and _is_button_list(c)]
    return (
        bool(lists)
        and _measure(node)[0] <= MAX_CONTROL_LABEL
        and all(_is_blank(c) for c in lists)
        and not _holds_media(node)
    )


def _is_player_time(node: _Node, walk: "_Walk") -> bool:
    """플레이어 단추 옆에 적힌 재생 시간인가."""
    parent = node.parent
    if parent is None or _measure(node)[0] > MAX_DURATION_LENGTH:
        return False
    if not _DURATION.match(_own_text(node, 100)):
        return False
    if id(parent) not in walk.controls:  # 부모마다 한 번만 훑는다
        walk.controls[id(parent)] = any(
            not isinstance(c, str) and _is_control_box(c) for c in parent.children
        )
    return walk.controls[id(parent)]


def _is_post_title(node: _Node, walk: "_Walk") -> bool:
    """화면이 이미 보여 주는 글 제목과 같은, 처음 나오는 머리글인가."""
    if node.tag not in ("h1", "h2", "h3") or not walk.title or walk.title_done:
        return False
    return _matches_title(_own_text(node, 100), walk.title)


def _own_text(node: _Node, limit: int = 200) -> str:
    """노드 안의 글자(버리는 덩어리는 뺀 것)를 한 줄로 이어 limit자까지."""
    pieces: list[str] = []
    size = 0
    stack: list[_Node | str] = [node]
    while stack and size < limit:
        item = stack.pop()
        if isinstance(item, str):
            pieces.append(item.strip())
            size += len(item.strip()) + 1
        elif not item.dropped:
            stack.extend(reversed(item.children))
    return " ".join(p for p in pieces if p)[:limit]


def _normal(text: str) -> str:
    return re.sub(r"[^\w]+", "", text.lower())


def _is_marker(text: str) -> bool:
    cleaned = re.sub(r"\s*\(\d+\)\s*$", "", text.strip().strip(":：").lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned in _MARKERS or cleaned.startswith(_MARKER_PREFIXES)


def _matches_title(text: str, title: str) -> bool:
    a, b = _normal(text), _normal(title)
    if len(a) < 8 or len(b) < 8:
        return False
    return a in b or b in a


def _anchor_count(node: _Node) -> int:
    count = 0
    stack: list[_Node | str] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str) or item.dropped:
            continue
        count += 1 if item.tag == "a" else 0
        stack.extend(item.children)
    return count


def _is_noise_list(node: _Node) -> bool:
    """링크 목록이나 공유 막대: 항목 3개 이상, 대부분이 링크로만 된 항목이거나 짧은 이름표."""
    if node.tag not in ("ul", "ol") or node.dropped:
        return False
    items = [c for c in node.children if not isinstance(c, str) and c.tag == "li"]
    if len(items) < 3:
        return False
    pure = short = 0
    for item in items:
        text, links, _ = _measure(item)
        if text > 100:
            return False
        pure += 1 if text > 0 and links == text else 0
        short += 1 if text <= 12 else 0
    return pure * 10 >= len(items) * 6 and (pure + short) * 10 >= len(items) * 8


def _is_news_list(node: _Node) -> bool:
    """항목 이름이 긴 목록(기사 제목 모음). 메뉴와 태그 목록은 이름이 짧다."""
    items = [c for c in node.children if not isinstance(c, str) and c.tag == "li"]
    if node.tag not in ("ul", "ol") or not items:
        return False
    return _measure(node)[0] >= NEWS_ITEM_LENGTH * len(items)


def _is_dropped_block(node: _Node, walk: "_Walk") -> bool:
    """메뉴처럼 버리는 덩어리인가. 링크 모음 글에서는 기사 제목 목록이 곧 본문이다."""
    noise = _is_noise_list(node) or _is_link_row(node) or _is_tail_address(node, walk)
    return noise and not (walk.link_post and _is_news_list(node))


def _is_link_row(node: _Node) -> bool:
    """링크만 늘어놓은 줄(태그 목록 등): 링크 2개 이상이고 글자가 모두 링크 안에 있다."""
    if node.tag not in ("p", "div", "span", "section") or node.dropped:
        return False
    text, links, _ = _measure(node)
    return 0 < text <= 300 and links == text and _anchor_count(node) >= 2


def _is_bare_url(node: _Node) -> bool:
    """주소만 적은 줄: 글자가 모두 하나의 링크 안에 있고 그 글자가 주소다(홍보 줄)."""
    if node.tag not in ("p", "div", "span", "section") or node.dropped:
        return False
    text, links, _ = _measure(node)
    return (
        0 < text <= 300
        and links == text
        and _anchor_count(node) == 1
        and bool(_BARE_URL.match(_own_text(node, 301)))
    )


def _sentence_like(text: str) -> bool:
    """문장처럼 보이는가: 세 낱말 이상이고 문장 부호로 끝난다(분류나 날짜 줄은 아니다)."""
    text = _INVISIBLE.sub("", text)  # 네이버 블로그는 줄 끝에 폭 없는 공백을 붙인다
    return len(text) >= 12 and len(text.split()) >= 3 and bool(_SENTENCE_END.search(text))


def _has_media(node: _Node) -> bool:
    stack: list[_Node | str] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str) or item.dropped:
            continue
        if item.tag in _MEDIA_INSIDE:
            return True
        stack.extend(item.children)
    return False


def _in_paragraph(node: _Node) -> bool:
    """문단 안의 span, a 등인가. 남는 문단의 글이므로 따로 버리지 않는다."""
    outer: _Node | None = node
    while outer is not None and outer.tag in _INLINE_FURNITURE:
        outer = outer.parent
    return outer is not node and outer is not None and outer.tag == "p"


def _opening_children(parent: _Node) -> set[int]:
    """앞에 글이 없는 자식들(글이 있는 첫 자식까지). <br>, 빈 링크 같은 것은 건너뛴다."""
    found: set[int] = set()
    for child in parent.children:
        if isinstance(child, str):
            break
        found.add(id(child))
        if _measure(child)[0]:
            break
    return found


def _starts_paragraph(node: _Node, walk: "_Walk") -> bool:
    """문단 맨 앞의 이름표인가(예: <p><strong>About the author:</strong> ...)."""
    current = node
    while current.tag != "p" and current.parent is not None:
        parent = current.parent
        opening = walk.openings.get(id(parent))
        if opening is None:  # 부모마다 한 번만 본다(요소마다 형제를 훑으면 제곱 시간이 된다)
            opening = walk.openings[id(parent)] = _opening_children(parent)
        if id(current) not in opening:
            return False
        current = parent
    return True


def _may_be_furniture(node: _Node, walk: "_Walk") -> bool:
    """블록 요소는 되고, 인라인 요소(span, a, em 등)는 글 속에 섞여 있지 않을 때만 된다.

    문단 안에서 글과 섞인 기울임이나 링크("The news that <i>Daredevil</i> would...")는 글의 일부다.
    글자 없이 요소만 담은 덩어리 속의 span(예: 분류 <span><a>Television</a></span>)은 군더더기다.
    """
    if node.tag in _FURNITURE_TAGS:
        return True
    parent = node.parent
    if node.tag not in _INLINE_FURNITURE or parent is None or _in_paragraph(node):
        return False
    mixed = walk.mixed.get(id(parent))
    if mixed is None:  # 부모마다 한 번만 본다
        mixed = walk.mixed[id(parent)] = any(isinstance(c, str) for c in parent.children)
    return not mixed


def _elements(node: _Node, tags: frozenset[str]) -> list[_Node]:
    return [c for c in node.children if not isinstance(c, str) and c.tag in tags]


def _is_data_table(table: _Node) -> bool:
    """칸이 둘 이상인 행이 두 줄 이상인 표. 한 줄짜리나 한 열짜리는 배치·메뉴용으로 본다."""
    groups = [table, *_elements(table, _ROW_GROUPS)]
    rows = [row for group in groups for row in _elements(group, frozenset({"tr"}))]
    return sum(len(_elements(row, _CELLS)) > 1 for row in rows) > 1


def _in_data_table(node: _Node, walk: "_Walk") -> bool:
    """본문 덩어리 안의 데이터 표에 든 요소인가. 본문 바깥의 화면 배치용 표는 보지 않는다."""
    current = node
    while current is not walk.top and current.parent is not None:
        current = current.parent
        if current.tag == "table":
            known = walk.tables.get(id(current))
            if known is None:  # 표마다 한 번만 본다(요소마다 행을 훑으면 제곱 시간이 된다)
                known = walk.tables[id(current)] = _is_data_table(current)
            return known
    return False


def _in_list_item(node: _Node) -> bool:
    current: _Node | None = node
    while current is not None and current.tag != "li":
        current = current.parent
    return current is not None


def _heads_news_list(node: _Node) -> bool:
    """바로 뒤에 기사 제목 목록이 오는 소제목(뉴스 모음의 분류 제목)인가."""
    if node.tag not in ("h2", "h3", "h4", "h5", "h6") or node.parent is None:
        return False
    siblings = node.parent.children
    later = (c for c in siblings[siblings.index(node) + 1 :] if not isinstance(c, str))
    following = next(later, None)
    return following is not None and _is_news_list(following)


def _is_furniture(node: _Node, walk: "_Walk") -> bool:
    """앞머리의 짧은 군더더기(분류, 제목, 기자 줄, 날짜, 재생 시간, 읽기 목록 등)인가."""
    if walk.text >= LEAD_ZONE or not _may_be_furniture(node, walk) or _in_data_table(node, walk):
        return False
    if walk.link_post and (_in_list_item(node) or _heads_news_list(node)):
        return False
    length = _measure(node)[0]
    if length == 0 or length > MAX_FURNITURE:
        return False
    return not _sentence_like(_own_text(node, MAX_FURNITURE + 1)) and not _has_media(node)


def _is_decor_image(node: _Node) -> bool:
    if node.tag != "img" or node.authored:  # 작성자가 넣은 사진은 이름으로 거르지 않는다
        return False
    src = image_address(node.attrs)
    if src.split("?")[0].lower().endswith(".svg"):
        return True
    blob = " ".join(node.attrs.get(k, "") for k in ("alt", "class", "id")) + " " + src
    return bool(_LOGO.search(blob))


class _Walk:
    """직렬화 상태: 출력과 길이, 영상 링크 수, 본문 글자 수, 제목 제거 여부, 끝 안내 만남 여부."""

    def __init__(self, base_url: str, title: str, total_text: int) -> None:
        self.out: list[str] = []
        self.chars = 0
        self.media = 0
        self.text = 0
        self.total = total_text
        self.base_url = base_url
        self.title = title
        self.title_done = False
        self.cut = False
        self.openings: dict[int, set[int]] = {}  # 부모별 첫머리 자식
        self.controls: dict[int, bool] = {}  # 부모에 단추 상자가 있는가
        self.mixed: dict[int, bool] = {}  # 부모에 글이 직접 섞여 있는가
        self.tables: dict[int, bool] = {}  # 데이터 표 판정 결과
        self.seen: set[str] = set()  # 이미 낸 문단(같은 문단을 두 번 내지 않는다)
        self.skipped = 0  # 건너뛴 글자 수(글에서 지나온 위치를 셀 때 낸 글자와 함께 센다)
        self.top: _Node | None = None  # 본문으로 고른 덩어리(뒤에 본문이 더 있는지 볼 때의 한계)
        self.after: dict[int, dict[int, int]] = {}  # 부모별로 센 자식 뒤의 글자 수
        self.listed: int | None = None  # 설명이 뒤따르는 주소 줄의 수
        self.short_cards = False  # 참이면 링크 카드를 제목 링크 한 줄로 낸다(마지막 출력)
        self.cards = False  # 낸 덩어리에 링크 카드가 있었는가
        self.link_post = False  # 고른 덩어리의 글자가 대부분 링크인가(뉴스 모음 글)
        self.lenient = (
            False  # 참이면 링크 목록만 빼고 끝 안내, 앞머리, 홍보로 자르는 규칙은 쓰지 않는다
        )

    def emit(self, piece: str) -> None:
        self.out.append(piece)
        self.chars += len(piece)  # 누적 길이만 센다(매번 전체를 다시 합산하면 제곱 시간이 된다)


def _position(walk: _Walk) -> int:
    """글에서 지나온 위치(글자 수): 낸 글자와 건너뛴 글자를 함께 센다."""
    return walk.text + walk.skipped


def _following(node: _Node, walk: _Walk) -> Iterator[_Node | str]:
    """본문 덩어리 안에서 node 뒤에 오는 덩어리들(바깥 요소의 뒤쪽 형제까지)."""
    current = node
    while current is not walk.top and current.parent is not None:
        siblings = current.parent.children
        yield from islice(siblings, siblings.index(current) + 1, None)
        current = current.parent


def _body_follows(node: _Node, walk: _Walk) -> bool:
    """node 뒤에 링크가 아닌 본문이 MIN_BODY_AFTER자 이상인 덩어리가 있는가(중간의 안내인가)."""
    for later in _following(node, walk):
        if isinstance(later, str) or later.dropped:
            continue
        text, links, _ = _measure(later)
        if text - links >= MIN_BODY_AFTER and links * 5 <= text:
            return True
    return False


def _add_prose(node: _Node | str, after: int, walk: _Walk) -> int:
    """뒤쪽 글자 수(after) 앞에 node의 링크 아닌 글자 수를 더한다. 끝 안내부터 뒤는 세지 않는다."""
    if isinstance(node, str):
        return after + len(node.strip())
    if node.dropped or node.tag == "a":
        return after
    own = _own_text(node, 401)
    if _is_label_block(node, own, walk) and _is_marker(own):
        return after if _body_follows(node, walk) else 0  # 글 중간의 관련 글 상자는 건너뛴다
    if len(own) <= 400 and _PROMO.match(own):
        return after
    for child in reversed(node.children):
        after = _add_prose(child, after, walk)
    return after


def _prose_after(node: _Node, walk: _Walk) -> int:
    """본문 덩어리 안에서 node 뒤에 있는 링크가 아닌 글자 수(부모마다 한 번만 센다)."""
    parent = node.parent
    if node is walk.top or parent is None:
        return 0
    counts = walk.after.get(id(parent))
    if counts is None:
        counts = walk.after[id(parent)] = {}
        running = _prose_after(parent, walk)
        for child in reversed(parent.children):
            if not isinstance(child, str):
                counts[id(child)] = running
            running = _add_prose(child, running, walk)
    return counts[id(node)]


def _line_of(node: _Node, walk: _Walk) -> _Node:
    """주소만 감싼 요소들(<p><span>)의 가장 바깥 요소."""
    while node is not walk.top and node.parent is not None and len(node.parent.children) == 1:
        node = node.parent
    return node


def _is_described(line: _Node) -> bool:
    """바로 다음 덩어리가 설명 문장인가(링크가 절반을 넘지 않는다)."""
    if line.parent is None:
        return False
    siblings = line.parent.children
    for later in islice(siblings, siblings.index(line) + 1, None):
        if isinstance(later, str):
            return _sentence_like(later)
        text, links, _ = _measure(later)
        if text:
            own = _own_text(later, 401)
            return links * 2 < text and not _PROMO.match(own) and _sentence_like(own)
    return False


def _is_named(line: _Node) -> bool:
    """바로 앞 덩어리가 이름 줄(링크 없는 짧은 제목)인가."""
    if line.parent is None:
        return False
    siblings = line.parent.children
    for earlier in reversed(siblings[: siblings.index(line)]):
        if isinstance(earlier, str):
            text, links, own = len(earlier.strip()), 0, earlier.strip()
        else:
            text, links, _ = _measure(earlier)
            own = _own_text(earlier, 61)
        if text:
            return not links and len(own) <= 60 and not _sentence_like(own)
    return False


def _listed_addresses(walk: _Walk) -> int:
    """본문 덩어리에서 「이름 줄, 주소 줄, 설명」 모양을 갖춘 주소의 수(한 번만 센다)."""
    if walk.listed is None:
        walk.listed = 0
        pending = [walk.top] if walk.top is not None else []
        while pending:
            node = pending.pop()
            if _is_bare_url(node):
                line = _line_of(node, walk)
                walk.listed += _is_named(line) and _is_described(line)
            else:
                pending.extend(c for c in node.children if not isinstance(c, str))
    return walk.listed


def _is_tail_address(node: _Node, walk: _Walk) -> bool:
    """글 끝의 홍보 주소 줄인가.

    뒤에 본문이 MIN_BODY_AFTER자 이상 이어지거나, 주소를 나열해 소개하는 글의 설명 붙은 주소면
    아니다.
    """
    if not _is_bare_url(node):
        return False
    line = _line_of(node, walk)
    if _prose_after(line, walk) >= MIN_BODY_AFTER:
        return False
    return not (_is_described(line) and _listed_addresses(walk) >= 2)


def _is_label_block(node: _Node, own: str, walk: _Walk) -> bool:
    """홀로 선 짧은 줄(이름표, 끝 안내)일 수 있는 덩어리인가. 문장 중간의 낱말은 아니다."""
    if node.tag not in _BLOCKS or not 0 < len(own) <= 60:
        return False
    return not _in_paragraph(node) or _starts_paragraph(node, walk)


def _skip_block(node: _Node, walk: _Walk) -> bool:
    """글에 속하지 않는 한 덩어리인가(끝 안내는 walk.cut을 켠다)."""
    if node.authored:  # 짧은 줄, 출처가 달린 사진, 링크 미리보기도 모두 글의 일부다
        return False
    if walk.lenient:
        if _is_post_title(node, walk):
            walk.title_done = True
            return True
        return node.tag in _LIST_TAGS and _is_dropped_block(node, walk)
    if node.tag in ("ul", "ol", "p", "div", "span", "section") and _is_dropped_block(node, walk):
        if _is_bare_url(node) and _position(walk) >= PROMO_ZONE * walk.total:
            walk.cut = True  # 글 끝의 상품 주소 뒤는 홍보(책 소개, 미리보기 카드)가 이어진다
        return True
    own = _own_text(node, 100)
    if _is_label_block(node, own, walk):
        if _is_marker(own) and _position(walk) >= CUT_AFTER_SHARE * walk.total:
            walk.cut = not _body_follows(node, walk)  # 글 중간의 관련 글 상자면 그 덩어리만 뺀다
            return True
        if _is_post_title(node, walk):
            walk.title_done = True
            return True
        in_date_zone = node.tag in ("p", "div", "span", "time") and walk.text < MAX_DATE_ZONE
        in_date_zone = in_date_zone and not _in_paragraph(node)
        if in_date_zone and _DATE.match(own):
            return True
    if _is_furniture(node, walk) or _is_promo(node, walk):
        return True
    # 요약문 끝의 "[…]"는 길이와 상관없이 문단의 끝에서 본다(RSS 요약이 잘린 흔적)
    if node.tag == "p" and _own_text(node, 3000).endswith(("[…]", "[...]")):
        return True
    return _is_repeat(node, walk)


def _is_promo(node: _Node, walk: _Walk) -> bool:
    """글 끝의 홍보 문단("Want more ...? Check out ...")."""
    if (
        node.tag not in ("p", "div", "blockquote", "section")
        or _position(walk) < PROMO_ZONE * walk.total
    ):
        return False
    text = _own_text(node, 401)
    return len(text) <= 400 and bool(_PROMO.match(text))


def _is_repeat(node: _Node, walk: _Walk) -> bool:
    """앞에서 낸 문단과 같은 문단(40자 이상)이면 건너뛴다. 처음 보는 문단은 기억해 둔다."""
    if node.tag != "p":
        return False
    key = _normal(_own_text(node, 400))
    if len(key) < 40:
        return False
    if key in walk.seen:
        return True
    walk.seen.add(key)
    return False


def _past_description(children: list[_Node | str], url_index: int) -> int:
    """주소 줄(url_index)과 그 설명 덩어리를 지난 자리."""
    for index in range(url_index + 1, len(children)):
        child = children[index]
        if child.strip() if isinstance(child, str) else _measure(child)[0]:
            return index + 1
    return url_index + 1


def _promo_lead_start(children: list[_Node | str], url_index: int, walk: _Walk) -> int | None:
    """글 끝의 주소 줄(url_index) 바로 앞에서 홍보로 함께 뺄 덩어리들이 시작하는 자리.

    주소 줄 앞에는 이미지, 책 소개 줄 같은 짧은 덩어리가 이어지는 일이 많다. 긴 본문 문단을
    만날 때까지(덩어리마다 MAX_PROMO_BLOCK자, 전체 MAX_PROMO_LEAD자 안에서) 거슬러 올라간다.
    남기기로 한 주소 줄을 만나면 거기서 멈춘다.
    처음부터 끝까지 짧은 덩어리뿐이면 본문이 통째로 사라지므로 아무것도 빼지 않는다."""
    budget, start = MAX_PROMO_LEAD, url_index
    for index in range(url_index - 1, -1, -1):
        child = children[index]
        if not isinstance(child, str) and _is_bare_url(child) and not _is_tail_address(child, walk):
            start = min(_past_description(children, index), url_index)  # 남기는 주소까지는 본문
            break
        length = len(child.strip()) if isinstance(child, str) else _measure(child)[0]
        if length > MAX_PROMO_BLOCK or length > budget:
            break
        budget -= length
        start = index
    return start if start > 0 else None


def _promo_tail_start(node: _Node, walk: _Walk) -> int | None:
    """node의 자식 중 글 끝의 홍보(주소 줄과 그 앞의 짧은 덩어리)가 시작하는 자리. 없으면 None."""
    passed = _position(walk)
    for index, child in enumerate(node.children):
        if isinstance(child, str):
            passed += len(child.strip())
        elif passed >= PROMO_ZONE * walk.total and _is_tail_address(child, walk):
            return _promo_lead_start(node.children, index, walk)
        else:
            passed += _measure(child)[0]
    return None


def _emit_card(node: _Node, walk: _Walk) -> bool:
    """마지막 출력에서 카드를 제목 링크 한 줄로 낸다. 냈으면 참."""
    walk.cards = True
    if not walk.short_cards or (link := card_link(node)) is None:
        return False
    href, label = link
    walk.emit(f'<div><p><a href="{escape(href, quote=True)}">{escape(label)}</a></p></div>')
    walk.text += _measure(node)[0]  # 위치는 카드 전체를 지난 것으로 센다
    return True


def _serialize(node: _Node, walk: _Walk, depth: int = 0) -> None:
    if depth > MAX_DEPTH or walk.chars > MAX_OUTPUT_CHARS or walk.cut:
        return
    media = _media_link(node, walk.base_url)
    if media is not None:  # 버리는 덩어리 안이 아니면, 영상 자리에 링크를 둔다
        if walk.media < MAX_MEDIA_LINKS:
            walk.media += 1
            label, url = media
            walk.emit(f'<div><a href="{escape(url, quote=True)}">{label}</a></div>')
        return
    if node.tag == "img" and not node.dropped and (text := emoji_text(node.attrs)):
        walk.emit(escape(text))  # 장식 그림으로 보고 버리면 글의 기호가 사라진다
        return
    if node.dropped or node.tag in _MEDIA_TAGS or _is_decor_image(node):
        return
    if node.tag in ("ul", "ol", "li") and _is_blank(node):
        return
    if _is_control_box(node) or _is_player_time(node, walk):
        return
    if _skip_block(node, walk):
        walk.skipped += _measure(node)[0]  # 버린 글자도 지나온 위치로 센다
        return
    if is_link_card(node) and _emit_card(node, walk):
        return
    attrs = {k: v for k, v in node.attrs.items() if k in _KEEP_ATTRS}
    if node.tag == "img" and (src := image_address(node.attrs, walk.base_url)):
        attrs["src"] = src
    aligned = node.tag in ("img", "figure") or (node.tag == "div" and is_caption_box(node.attrs))
    if aligned and "class" in node.attrs:
        attrs["class"] = node.attrs["class"]  # 배치 클래스만 sanitize_html이 남긴다
    rendered = "".join(f' {k}="{escape(v, quote=True)}"' for k, v in attrs.items())
    walk.emit(f"<{node.tag}{rendered}>")
    if node.tag in _VOID:
        return
    tail = None if walk.lenient or node.authored else _promo_tail_start(node, walk)
    for index, child in enumerate(node.children):
        if tail is not None and index >= tail:
            walk.cut = True  # 글 끝의 홍보(주소 줄과 그 앞의 소개)는 여기서부터 뺀다
            break
        if isinstance(child, str):
            walk.text += len(child.strip())
            walk.emit(escape(child, quote=False))
            continue
        if not (walk.lenient or node.authored) and _is_label_of_noise(node, index, walk):
            continue  # 링크 목록 바로 앞의 이름표(예: Cybersecurity Guides)는 목록과 함께 뺀다
        _serialize(child, walk, depth + 1)
    walk.emit(f"</{node.tag}>")


def _is_label_of_noise(parent: _Node, index: int, walk: "_Walk") -> bool:
    child = parent.children[index]
    if isinstance(child, str) or child.tag not in _BLOCKS:
        return False
    following = parent.children[index + 1] if index + 1 < len(parent.children) else None
    limit = (
        MAX_PROMO_LABEL if isinstance(following, _Node) and _is_bare_url(following) else MAX_LABEL
    )
    label = _own_text(child, limit + 1)
    if not 0 < len(label) <= limit or _anchor_count(child) or label.endswith((".", "。", "!", "?")):
        return False  # 링크가 있거나 문장으로 끝나면 본문이다(예: "Source: ...")
    if following is None or isinstance(following, str):
        return False  # 바로 뒤가 글자거나 없으면 이름표가 아니다
    return _is_dropped_block(following, walk)


# 자바스크립트나 메타 태그로만 다른 주소로 보내는 껍데기 페이지(예: 네이버 블로그의 글 주소)
MAX_INPUT_SCAN = 200_000  # 제목을 찾으려고 앞에서 이만큼만 본다
MAX_SHELL_LENGTH = 3000  # 이보다 길면 본문이 있는 진짜 페이지로 보고 따라가지 않는다
_JS_REDIRECT = re.compile(
    r"""(?:top|window|self|parent|document)?\.?location(?:\.href)?\s*(?:=|\.replace\(|\.assign\()\s*"""
    r"""(['"])(?P<url>.+?)\1""",
    re.I,
)
_META_REFRESH = re.compile(
    r"""<meta[^>]+http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["']?\s*\d+\s*;\s*url\s*=\s*"""
    r"""['"]?(?P<url>[^"'>\s]+)""",
    re.I,
)


_FRAME_TAG = re.compile(r"<(?:iframe|frame)\b[^>]*>", re.I)
_ATTR = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_MAIN_FRAME = re.compile(r"main[-_]?frame|post[-_]?view", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
MAX_TITLE_SHOWN = 60


def _main_frame_source(html: str) -> str | None:
    """프레임으로 글을 담은 껍데기(예: 네이버 블로그의 mainFrame)의 본문 프레임 주소.

    페이지에 보이는 글자가 거의 없을 때만 껍데기로 본다.

    이름이 mainFrame처럼 본문을 가리키는 프레임이 있으면 그것을,
    없으면 프레임이 하나뿐일 때 그것을 쓴다."""
    visible = re.sub(r"<(script|style)\b.*?</\1>|<[^>]*>", "", html, flags=re.S | re.I)
    if len(visible.strip()) >= MIN_TEXT_LENGTH:
        return (
            None  # 글자가 있는 페이지에 영상이나 광고 프레임이 하나 끼어 있는 것은 껍데기가 아니다
        )
    frames = []
    for tag in _FRAME_TAG.findall(html):
        attrs = {m.group(1).lower(): m.group(2) or m.group(3) or "" for m in _ATTR.finditer(tag)}
        if attrs.get("src"):
            frames.append(attrs)
    named = [f for f in frames if _MAIN_FRAME.search(f.get("id", "") + " " + f.get("name", ""))]
    chosen = named[0] if named else (frames[0] if len(frames) == 1 else None)
    return None if chosen is None else chosen["src"]


def find_page_redirect(html: str, base_url: str) -> str | None:
    """짧은 껍데기 페이지가 스크립트, meta refresh, 본문 프레임으로 보내는 주소.

    브라우저는 따라가지만 이 서비스는 스크립트를 실행하지 않아 본문을 찾지 못한다. 없으면 None."""
    if len(html) > MAX_SHELL_LENGTH:
        return None
    found = _JS_REDIRECT.search(html) or _META_REFRESH.search(html)
    raw = found.group("url") if found else _main_frame_source(html)
    if raw is None:
        return None
    try:
        target = urljoin(base_url, raw.replace("\\/", "/").strip())
        scheme = urlsplit(target).scheme
    except ValueError:  # "http://["처럼 깨진 주소
        return None
    return target if scheme in ("http", "https") else None


def page_title(html: str) -> str:
    """페이지의 <title>(한 줄로, MAX_TITLE_SHOWN자까지). 없으면 빈 글자."""
    found = _TITLE.search(html[:MAX_INPUT_SCAN])
    if found is None:
        return ""
    return " ".join(unescape_entities(found.group(1)).split())[:MAX_TITLE_SHOWN]


def _plain_length(clean_html: str) -> int:
    return len(re.sub(r"\s+", "", re.sub(r"<[^>]*>", "", clean_html)))


COVERAGE_COMPLETE = 0.9  # 이 이상이면 RSS 내용이 페이지에 거의 다 있다(잘린 글이 아니다)
COVERAGE_MIN = 0.6  # RSS 내용 가운데 이 비율 이상이 추출 결과에 있어야 제대로 뽑은 것으로 본다
MIN_REFERENCE = 100  # RSS 본문이 이만큼(공백과 부호를 뺀 글자 수)은 되어야 비교한다
SEGMENT_KEY = 24  # RSS 문장을 추출 결과에서 찾을 때 문장 앞에서 이만큼(정규화 글자)만 본다
MAX_EXPAND_LEVELS = 3  # 못 찾으면 본문 덩어리의 바깥 덩어리로 이만큼까지 넓혀 본다
MIN_COMPLETE_REFERENCE = 300  # 이만큼 길고 잘린 흔적이 없어야 RSS가 전문이라고 본다
_SENTENCES = re.compile(r"(?<=[.!?。…])")
_TRUNCATED_END = re.compile(
    r"(\[(?:…|\.\.\.)\]|…|\.\.\.|read more|continue reading|더 보기|계속 읽기)\W*$", re.I
)


def _visible_text(html: str) -> str:
    """HTML의 글자(태그는 공백으로 바꿔 문단이 붙지 않게 한다)."""
    return unescape_entities(re.sub(r"<[^>]*>", " ", html))


_BLOCK_TAG = re.compile(
    r"</?(?:p|div|li|ul|ol|h[1-6]|br|hr|tr|blockquote|figure|figcaption|section|article|pre)\b[^>]*>",
    re.I,
)
_URL_ONLY = re.compile(r"^(?:https?://|www\.)\S+$", re.I)
_FEED_FOOTER = re.compile(
    r"^the post .+ appeared first on ", re.I
)  # 워드프레스 피드 끝의 자동 문구


def _reference_keys(reference_html: str) -> list[str]:
    """RSS 본문을 줄과 문장으로 나눠 추출 결과에서 찾을 열쇠(문장 앞부분)로 만든다.

    블록 태그(문단, 목록, 제목, 줄바꿈)에서도 나눠서, 문장 부호 없는 제목과 목록 항목이 앞뒤 글과
    한 덩어리로 붙지 않게 한다. 주소만 있는 줄과 피드가 끝에 붙이는 자동 문구는 추출기가 일부러
    빼는 것이라 찾지 않는다."""
    text = unescape_entities(re.sub(r"<[^>]*>", " ", _BLOCK_TAG.sub("\n", reference_html)))
    keys = []
    for line in text.split("\n"):
        for part in _SENTENCES.split(line):
            part = " ".join(part.split())
            if not part or _URL_ONLY.match(part) or _FEED_FOOTER.match(part):
                continue
            if len(key := _normal(part)[:SEGMENT_KEY]) >= SEGMENT_KEY:
                keys.append(key)
    return keys


def reference_coverage(reference_html: str, extracted_html: str) -> float | None:
    """RSS 본문의 문장 가운데 추출 결과에 들어 있는 비율. 비교할 만큼 RSS가 길지 않으면 None.

    문장 앞부분(SEGMENT_KEY자)이 추출 결과에 있으면 들어 있는 것으로 센다. RSS가 앞부분만 담은
    요약이어도 그 앞부분이 글에 있으면 되므로 일부만 발행하는 피드도 같은 기준으로 본다."""
    if len(_normal(_visible_text(reference_html))) < MIN_REFERENCE:
        return None
    keys = _reference_keys(reference_html)
    if not keys:
        return None
    haystack = _normal(_visible_text(extracted_html))
    return sum(key in haystack for key in keys) / len(keys)


def reference_is_complete(reference_html: str) -> bool:
    """RSS 본문이 글 전체로 보이는가(충분히 길고 "[…]", "더 보기" 같은 잘린 흔적이 없다)."""
    reference = _visible_text(reference_html).strip()
    return len(_normal(reference)) >= MIN_COMPLETE_REFERENCE and not _TRUNCATED_END.search(
        reference
    )


@dataclass(frozen=True)
class Extraction:
    html: str  # 정제된 본문
    coverage: float | None  # RSS 내용이 들어 있는 비율(비교할 RSS가 없으면 None)
    full_html: str  # 링크 카드를 줄이기 전의 본문(RSS와 길이를 견줄 때 쓴다)


def _is_link_post(node: _Node) -> bool:
    """글자가 대부분 링크인 본문(뉴스 모음 글)인가."""
    text, links, _ = _measure(node)
    return 2 * links > text and _is_named_body(node)


def _render(
    node: _Node, base_url: str, title: str, *, lenient: bool, short_cards: bool = False
) -> tuple[str, bool]:
    """(정제한 본문, 링크 카드가 있었는가)."""
    walk = _Walk(base_url, title, _measure(node)[0])
    walk.top, walk.lenient, walk.short_cards = node, lenient, short_cards
    walk.link_post = _is_link_post(node)
    _serialize(node, walk)
    return sanitize_html("".join(walk.out), base_url), walk.cards


def _full_render(
    node: _Node, base_url: str, title: str, *, lenient: bool, carded: set[int]
) -> str | None:
    """카드를 그대로 둔 본문. 고르고 비교하는 데 쓴다. 너무 짧으면 None.

    낸 덩어리에 링크 카드가 있으면 carded에 (덩어리, 자르는 방식)을 적는다.
    """
    clean, has_cards = _render(node, base_url, title, lenient=lenient)
    if has_cards:
        carded.add(_render_key(node, lenient))
    return clean if _plain_length(clean) >= MIN_TEXT_LENGTH else None


def _render_key(node: _Node, lenient: bool) -> int:
    return id(node) * 2 + lenient


def _attempts(best: _Node) -> list[tuple[_Node, bool]]:
    """처음 고른 방식 다음에 시도할 것: 같은 덩어리를 덜 자르고, 그래도 안 되면 바깥 덩어리로."""
    attempts = [(best, True)]
    outer = best.parent
    while (
        outer is not None
        and outer.tag not in ("root", "html")
        and len(attempts) <= MAX_EXPAND_LEVELS
    ):
        attempts.append((outer, True))
        outer = outer.parent
    return attempts


@dataclass(frozen=True)
class _Choice:
    node: _Node  # 고른 덩어리
    lenient: bool
    full: str  # 카드를 그대로 둔 본문
    coverage: float | None


def extract_article(
    html: str, base_url: str, title: str = "", reference: str = ""
) -> Extraction | None:
    """원문 페이지에서 본문을 뽑는다. 본문을 찾지 못하면 None.

    reference(RSS 본문 HTML)를 주면 추출 결과에 RSS 내용이 들어 있는지 보고, 모자라면 덜 자르거나
    더 넓은 덩어리로 다시 뽑아서 RSS 내용이 가장 많이 들어 있는 결과를 고른다."""
    builder = _Builder()
    try:
        builder.feed(html)
        builder.close()
    except Exception:  # 해석할 수 없는 HTML도 있다: 본문 없음으로 처리한다
        return None
    best = _best(builder.root)
    if best is None:
        return None
    carded: set[int] = set()
    choice = _choose(best, base_url, title, reference, carded)
    if choice is None:
        return None
    shown = choice.full
    if _render_key(choice.node, choice.lenient) in carded:  # 카드가 있을 때만 한 번 더 낸다
        shown, _ = _render(choice.node, base_url, title, lenient=choice.lenient, short_cards=True)
    return Extraction(shown, choice.coverage, choice.full)


def _choose(
    best: _Node, base_url: str, title: str, reference: str, carded: set[int]
) -> _Choice | None:
    """어느 덩어리를 얼마나 자를지 정한다."""
    first = _full_render(best, base_url, title, lenient=False, carded=carded)
    if not reference or reference_coverage(reference, "") is None:  # 비교할 RSS가 없다
        return None if first is None else _Choice(best, False, first, None)
    chosen, chosen_node, chosen_lenient = first, best, False
    chosen_coverage = 0.0 if first is None else reference_coverage(reference, first) or 0.0
    if chosen_coverage >= COVERAGE_MIN:
        return _Choice(best, False, first or "", chosen_coverage)
    for node, lenient in _attempts(best):
        retry = _full_render(node, base_url, title, lenient=lenient, carded=carded)
        found = 0.0 if retry is None else reference_coverage(reference, retry) or 0.0
        if retry is not None and found > chosen_coverage:
            chosen, chosen_node, chosen_lenient = retry, node, lenient
            chosen_coverage = found
            if found >= COVERAGE_MIN:
                break
    if chosen is None or (chosen_coverage == 0 and _is_link_post(best)):
        return None  # RSS와 겹치는 것이 없는 링크 목록은 다른 기사 모음일 수 있다
    return _Choice(chosen_node, chosen_lenient, chosen, chosen_coverage)


def extract_main_content(html: str, base_url: str, title: str = "") -> str | None:
    """원문 페이지에서 본문 HTML(정제됨)을 뽑는다. 본문을 찾지 못하면 None.

    title(글 제목)을 주면 본문 맨 앞의 같은 제목 머리글은 뺀다(화면이 이미 제목을 보여 주므로).
    """
    extraction = extract_article(html, base_url, title)
    return None if extraction is None else extraction.html
