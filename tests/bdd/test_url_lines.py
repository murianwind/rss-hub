"""41_url_lines.feature: 뒤에 본문이 이어지는 주소 줄은 남긴다."""

from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from rss_hub.domain.fulltext import extract_main_content
from tests.bdd.binding import bind

bind(globals(), "41_url_lines.feature", [f"URL-{n:02d}" for n in range(1, 10)])

TOOLS = ("Superpowers", "gstack", "Ouroboros", "DESIGN.md", "Planner")


def _address(name: str) -> str:
    return f"https://code.example.com/{name.lower()}"


def _line(url: str) -> str:
    return f"<p><span><a href='{url}'>{url}</a></span></p>"


def _prose(name: str) -> str:
    return (
        f"<p>{name} 도구가 하는 일을 설명하는 문장입니다. 코딩 전에 충분히 생각하게 돕습니다.</p>"
    )


@pytest.fixture
def ctx():
    return SimpleNamespace(html="", out="")


def _page(body: str) -> str:
    return f"<html><body><article><div class='entry-content'>{body}</div></article></body></html>"


INTRO = "".join(
    f"<p>{n}번째 도입 문단에서 배경을 길게 설명합니다. " * 4 + "</p>" for n in range(12)
)


@given("도구 이름과 주소 줄과 설명이 여러 번 이어지는 글이 있다")
def _tool_list(ctx):
    tools = "".join(f"<h4>{n}</h4>{_line(_address(n))}{_prose(n)}" for n in TOOLS)
    closing = "".join(
        f"<p>맺음말 {n}번째 문단에서 글을 정리합니다. " * 3 + "</p>" for n in range(4)
    )
    ctx.html = _page(INTRO + tools + closing)


@given("본문 뒤에 책 소개 줄과 상품 주소 줄로 끝나는 글이 있다")
def _book_promo(ctx):
    promo = "<p>➯ 저자의 책 소개 줄입니다</p>" + _line("https://shop.example.com/book")
    ctx.html = _page(INTRO + promo + "<p>➯ 저자의 다른 책 소개</p>")


@when("전문을 가져온다")
def _extract(ctx):
    ctx.out = extract_main_content(ctx.html, "https://a.tistory.com/1") or ""


@then("모든 도구의 이름, 주소, 설명과 맺음말이 남는다")
def _all_kept(ctx):
    for name in TOOLS:
        assert f">{name}</h" in ctx.out, name  # 제목 수준은 정제하면서 바뀐다
        assert f'href="{_address(name)}"' in ctx.out, name
        assert f"{name} 도구가 하는 일" in ctx.out, name
    assert "맺음말" in ctx.out


@then("본문은 남고 책 소개 줄과 상품 주소는 남지 않는다")
def _promo_removed(ctx):
    assert "도입 문단" in ctx.out
    assert "shop.example.com" not in ctx.out and "책 소개 줄" not in ctx.out, ctx.out


@given(parsers.parse("도구 목록 뒤의 맺음말이 {closing} 글이 있다"))
def _short_closing(ctx, closing):
    tools = "".join(f"<h4>{n}</h4>{_line(_address(n))}{_prose(n)}" for n in TOOLS)
    end = "<p>읽어 주셔서 감사합니다. 다음에 뵙겠습니다.</p>" if closing == "짧은" else ""
    ctx.html = _page(INTRO + tools + end)


@then("모든 도구의 이름, 주소, 설명이 남는다")
def _tools_kept(ctx):
    for name in TOOLS:
        assert f">{name}</h" in ctx.out, name
        assert f'href="{_address(name)}"' in ctx.out, name
        assert f"{name} 도구가 하는 일" in ctx.out, name


@given('상품 주소 줄 뒤에 "관련 글"과 짧은 요약문이 여러 개 있는 글이 있다')
def _promo_then_related(ctx):
    promo = "<p>➯ 저자의 책 소개 줄입니다</p>" + _line("https://shop.example.com/book")
    related = "<p>관련 글</p>" + "".join(
        f"<p>{n}번 다른 기사의 요약문입니다. " * 5 + "</p>" for n in range(5)
    )
    ctx.html = _page(INTRO * 2 + promo + related)


@given(parsers.parse("마지막 도구의 설명이 {kind} 도구 목록 글이 있다"))
def _odd_last_description(ctx, kind):
    tools = "".join(f"<h4>{n}</h4>{_line(_address(n))}{_prose(n)}" for n in TOOLS[:-1])
    last = f"<h4>{TOOLS[-1]}</h4>{_line(_address(TOOLS[-1]))}"
    if kind == "링크를 담은":
        last += "<p>자세한 내용은 <a href='https://docs.example.com/'>문서</a>를 참고하세요.</p>"
    else:
        last += "<p>계획 도구</p>"
    ctx.html = _page(INTRO + tools + last)


@then("마지막을 뺀 도구의 이름, 주소, 설명이 남는다")
def _earlier_tools_kept(ctx):
    for name in TOOLS[:-1]:
        assert f">{name}</h" in ctx.out, name
        assert f'href="{_address(name)}"' in ctx.out, name
        assert f"{name} 도구가 하는 일" in ctx.out, name


@given("중간에 설명 붙은 참고 주소가 있고 상품 주소와 홍보 문장으로 끝나는 글이 있다")
def _reference_then_promo(ctx):
    reference = _line("https://ref.example.com/a") + "<p>이 주소는 참고한 자료입니다.</p>"
    promo = _line("https://shop.example.com/book") + "<p>이 책은 서점에서 살 수 있습니다.</p>"
    ctx.html = _page(INTRO + reference + INTRO.replace("도입", "본론") + promo)


@then("상품 주소는 남지 않는다")
def _shop_removed(ctx):
    assert "본론 문단" in ctx.out
    assert "shop.example.com" not in ctx.out, ctx.out[-600:]


@given('상품 주소 줄 뒤에 상자에 담긴 "관련 글"과 요약문이 있는 글이 있다')
def _promo_then_boxed_related(ctx):
    promo = "<p>➯ 저자의 책 소개 줄입니다</p>" + _line("https://shop.example.com/book")
    related = "".join(f"<p>{n}번 다른 기사의 요약문입니다. " * 5 + "</p>" for n in range(5))
    ctx.html = _page(INTRO * 2 + promo + f"<div><p>관련 글</p>{related}</div>")


@given("주소 줄 뒤에 짧은 설명과 관련 글 상자와 긴 본문이 있는 글이 있다")
def _mid_related_box(ctx):
    intro = "".join(
        f"<p>{n}번째 도입 문단에서 배경을 길게 설명합니다. " * 4 + "</p>" for n in range(36)
    )
    middle = _line(_address("gstack")) + "<p>이 도구의 저장소 주소입니다.</p>"
    middle += "<div><p>관련 글</p></div>"
    ctx.html = _page(intro + middle + "<p>" + "이어지는 긴 본문 문장입니다. " * 25 + "</p>")


@then("긴 본문이 남는다")
def _long_body_kept(ctx):
    assert "이어지는 긴 본문" in ctx.out, ctx.out[-600:]


@given(parsers.parse('주소 줄 뒤의 짧은 문단들 가운데 {place}에 "댓글"이 있는 글이 있다'))
def _word_after_address(ctx, place):
    intro = "".join(
        f"<p>{n}번째 도입 문단에서 배경을 길게 설명합니다. " * 4 + "</p>" for n in range(36)
    )
    word = {
        "문장 속": "<p>알림은 <strong>댓글</strong> 메뉴에서 켭니다.</p>",
        "표 칸": "<table><tr><td>댓글</td><td>알림</td></tr></table>",
    }[place]
    after = "".join(f"<p>{n}번째 이어지는 짧은 본문 문장입니다.</p>" for n in range(20))
    ctx.html = _page(intro + _line(_address("gstack")) + word + after)


@then("주소와 뒤의 본문이 남는다")
def _address_and_rest_kept(ctx):
    assert f'href="{_address("gstack")}"' in ctx.out, ctx.out[-600:]
    assert "19번째 이어지는" in ctx.out, ctx.out[-600:]
