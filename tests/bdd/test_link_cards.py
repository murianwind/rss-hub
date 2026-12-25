"""40_link_cards.feature: 전문의 링크 카드는 제목 링크 한 줄만 남긴다."""

from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from rss_hub.domain.fulltext import extract_main_content
from tests.bdd.binding import bind
from tests.fakes.discovery_fetcher import FakeDiscoveryFetcher
from tests.fakes.viewer_world import open_world

bind(globals(), "40_link_cards.feature", [f"LCD-{n:02d}" for n in range(1, 10)])

LINK = "https://www.example.org/tool.html"
TITLE = "PDF 변환 도구 소개 페이지"
SUMMARY = "카드에 함께 실린 긴 설명 문구입니다"
HOST = "www.example.org"
THUMB = "https://thumb.example.com/card.png"
SENTENCES = "<p>" + "본문을 이루는 긴 문장입니다. " * 30 + "</p>"


def _naver_card(title: str) -> str:
    heading = f"<strong class='se-oglink-title'>{title}</strong>" if title else ""
    return (
        "<div class='se-component se-oglink'><div class='se-module se-module-oglink'>"
        f"<a href='{LINK}' class='se-oglink-thumbnail'><img src='{THUMB}'></a>"
        f"<a href='{LINK}' class='se-oglink-info'><div class='se-oglink-info-container'>{heading}"
        f"<p class='se-oglink-summary'>{SUMMARY}</p><p class='se-oglink-url'>{HOST}</p>"
        "</div></a></div></div>"
    )


def _tistory_card(title: str) -> str:
    return (
        f"<figure data-ke-type='opengraph' data-og-title='{title}' data-og-host='{HOST}'"
        f" data-og-description='{SUMMARY}' data-og-source-url='{LINK}' data-og-image='{THUMB}'>"
        f"<a href='{LINK}'><div class='og-image' style=\"background-image: url('{THUMB}');\">"
        f"<img src='{THUMB}'></div><div class='og-text'><p class='og-title'>{title}</p>"
        f"<p class='og-desc'>{SUMMARY}</p><p class='og-host'>{HOST}</p></div></a></figure>"
    )


BLOGS = {
    "네이버": (_naver_card, "https://m.blog.naver.com/PostView.naver?blogId=a&logNo=1"),
    "티스토리": (_tistory_card, "https://a.tistory.com/1"),
}


def _page(blog: str, body: str) -> str:
    if blog == "네이버":
        return f"<html><body><div class='se-main-container'>{body}</div></body></html>"
    return f"<html><body><article><div class='entry-content'>{body}</div></article></body></html>"


@pytest.fixture
def ctx():
    return SimpleNamespace(html="", url="", out="")


@pytest.fixture
def world(tmp_path):
    with open_world(tmp_path, fetcher=FakeDiscoveryFetcher()) as opened:
        yield opened


def _write(ctx, blog: str, title: str, after: str) -> None:
    card, ctx.url = BLOGS[blog]
    ctx.html = _page(blog, SENTENCES + card(title) + after)


@given(parsers.parse("{blog} 글에 링크 카드가 있다"))
def _with_card(ctx, blog):
    _write(ctx, blog, TITLE, SENTENCES)


@given(parsers.parse("{blog} 글이 링크 카드로 끝난다"))
def _ends_with_card(ctx, blog):
    _write(ctx, blog, TITLE, "")


@given(parsers.parse("{blog} 글에 제목이 없는 링크 카드가 있다"))
def _untitled_card(ctx, blog):
    _write(ctx, blog, "", SENTENCES)


@given("네이버 글에 사진과 영상 카드가 있다")
def _photo_and_video(ctx):
    body = (
        f"<div class='se-component se-image'><img src='{THUMB}'></div>"
        f"<div class='se-component se-oembed'><a href='{LINK}'>{TITLE}</a></div>"
    )
    ctx.url = BLOGS["네이버"][1]
    ctx.html = _page("네이버", SENTENCES + body)


@given("티스토리 글에 주소 줄과 마무리 문단이 있고 링크 카드로 끝난다")
def _url_line_then_tail(ctx):
    card, ctx.url = BLOGS["티스토리"]
    body = (
        "<p>"
        + "가나다라마바사아자. " * 60
        + "</p><p><a href='https://www.example.org/repo'>https://www.example.org/repo</a></p>"
    )
    body += "<p>" + "마무리 문장입니다. " * 15 + "</p>"
    long_card = card(TITLE).replace(SUMMARY, SUMMARY * 14)
    ctx.html = _page("티스토리", body + long_card)


@when("전문을 가져온다")
def _extract(ctx):
    ctx.out = extract_main_content(ctx.html, ctx.url) or ""


def _linked(out: str, text: str) -> bool:
    return f'href="{LINK}"' in out and f">{text}</a>" in out


@then("카드의 제목이 카드 주소의 링크로 남는다")
def _title_link(ctx):
    assert _linked(ctx.out, TITLE), ctx.out
    assert ctx.out.count(TITLE) == 1


@then("카드의 썸네일, 설명, 사이트 주소는 남지 않는다")
def _nothing_else(ctx):
    assert "card.png" not in ctx.out
    assert SUMMARY not in ctx.out
    assert f">{HOST}<" not in ctx.out


@then("사이트 이름이 카드 주소의 링크로 남는다")
def _host_link(ctx):
    assert _linked(ctx.out, HOST), ctx.out
    assert SUMMARY not in ctx.out and "card.png" not in ctx.out


@then("사진과 영상 링크가 그대로 남는다")
def _media_kept(ctx):
    assert "card.png" in ctx.out and _linked(ctx.out, TITLE), ctx.out


@then("주소 줄 뒤의 마무리 문단이 남는다")
def _tail_kept(ctx):
    assert "마무리 문장입니다" in ctx.out, ctx.out


LONG_TEXT = "카드 설명으로 실린 문장은 이렇게 길게 이어집니다. " * 10
URL_TITLE = "https://www.example.org/very-long-address"


@given("RSS 본문에 긴 설명의 카드가 실린 티스토리 글이 있다")
def _card_in_rss(world, ctx):
    card, link = BLOGS["티스토리"]
    body = "".join(
        "<p>" + f"{n}번째 문단에만 있는 본문 문장이 여기에 있습니다. " * 8 + "</p>"
        for n in range(1, 5)
    )
    full_card = card(TITLE).replace(SUMMARY, LONG_TEXT)
    world.fetcher.page(link, _page("티스토리", body + full_card))
    reference = f"{body}<figure><a href='{LINK}'><p>{TITLE}</p><p>{LONG_TEXT}</p></a></figure>"
    ctx.article = world.article(link=link, content=reference)


@when("그 글을 연다")
def _open(world, ctx):
    ctx.out = world.get(f"/a/{ctx.article}").text


@then("원문 전문이 저장되고 카드는 제목 링크로 남는다")
def _stored(world, ctx):
    stored = world.articles.get(ctx.article)
    assert stored.full_status == "ok", stored.full_error
    assert _linked(stored.full_html, TITLE) and "카드 설명으로" not in stored.full_html


@given("티스토리 글 중간에 긴 링크 카드가 있고 끝에 홍보 문단이 있다")
def _promo_after_card(ctx):
    card, ctx.url = BLOGS["티스토리"]
    body = SENTENCES + card(TITLE).replace(SUMMARY, LONG_TEXT)
    body += "<p>" + "이어지는 문장입니다. " * 15 + "</p><p>Check out our weekly newsletter.</p>"
    ctx.html = _page("티스토리", body)


@then("홍보 문단은 남지 않는다")
def _no_promo(ctx):
    assert "Check out" not in ctx.out and "이어지는 문장" in ctx.out, ctx.out


@given("티스토리 글이 제목이 주소인 링크 카드로 끝난다")
def _url_titled(ctx):
    card, ctx.url = BLOGS["티스토리"]
    ctx.html = _page("티스토리", SENTENCES + "<p>마무리 인사</p>" + card(URL_TITLE))


@then("앞 문단과 주소 링크가 남는다")
def _url_link_kept(ctx):
    assert "마무리 인사" in ctx.out and _linked(ctx.out, URL_TITLE), ctx.out


@given("네이버 글에 제목이 없고 주소가 깨진 링크 카드가 있다")
def _broken_address(ctx):
    card, ctx.url = BLOGS["네이버"]
    ctx.html = _page("네이버", SENTENCES + card("").replace(LINK, "http://["))


@then("본문은 남는다")
def _body_kept(ctx):
    assert "본문을 이루는" in ctx.out, ctx.out
