"""원문 페이지에서 본문만 뽑는 규칙(광고, 메뉴, 댓글, 스크립트는 빼고 정제한다)."""

# ruff: noqa: E501  (HTML 견본은 한 줄로 두는 편이 읽기 쉽다)

import re
import time

import pytest

from rss_hub.domain import fulltext
from rss_hub.domain.fulltext import (
    COVERAGE_MIN,
    MAX_SHELL_LENGTH,
    MIN_TEXT_LENGTH,
    Extraction,
    _reference_keys,
    extract_article,
    extract_main_content,
    find_page_redirect,
    reference_coverage,
    reference_is_complete,
)
from tests.fakes.wordpress_page import WP_BODY

LONG = "본문 문장입니다. " * 40  # 충분히 긴 본문


def page(body: str, head: str = "") -> str:
    return f"<!doctype html><html><head><title>t</title>{head}</head><body>{body}</body></html>"


def test_the_article_element_is_the_body_and_menus_footers_and_sidebars_are_dropped():
    html = page(
        f"<header><nav><a href='/'>홈</a></nav></header>"
        f"<article><p>{LONG}</p><h2>소제목</h2><p>둘째 문단</p></article>"
        f"<aside>관련 글 목록</aside><footer>저작권 안내</footer>"
    )
    text = extract_main_content(html, "https://x.example.com/post")
    assert text is not None
    assert "소제목" in text and "둘째 문단" in text and "본문 문장입니다" in text
    assert "홈" not in text and "관련 글 목록" not in text and "저작권 안내" not in text


def test_a_div_based_page_without_an_article_element_still_finds_the_content():
    menu = "<div class='menu'><a href='/a'>메뉴1</a><a href='/b'>메뉴2</a></div>"
    body = f"<div class='post-content'><p>{LONG}</p><p>끝 문단</p></div>"
    text = extract_main_content(page(f"<div id='top'>{menu}{body}</div>"), "https://x.example.com/")
    assert text and "끝 문단" in text and "메뉴1" not in text


def test_comments_and_related_blocks_are_not_chosen_over_the_article():
    comments = "".join(f"<p>댓글 {n} " + "좋아요 " * 30 + "</p>" for n in range(12))
    html = page(
        f"<main><div class='entry'><p>{LONG}</p></div></main><div id='comments'>{comments}</div>"
    )
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "본문 문장입니다" in text and "댓글 3" not in text


def test_a_block_full_of_links_is_not_the_content():
    links = "".join(
        f"<li><a href='/p{n}'>다른 글 제목 {n} " + "더보기 " * 10 + "</a></li>" for n in range(30)
    )
    html = page(f"<div class='list'><ul>{links}</ul></div><div class='story'><p>{LONG}</p></div>")
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "본문 문장입니다" in text and "다른 글 제목" not in text


def test_the_script_style_form_and_iframe_never_survive():
    junk = "<script>alert(1)</script><style>p{color:red}</style><form><input name=x></form>"
    junk += "<iframe src='https://evil.example.com'></iframe>"
    text = extract_main_content(
        page(f"<article>{junk}<p>{LONG}</p></article>"), "https://x.example.com/"
    )
    assert text and "alert" not in text and "color:red" not in text
    assert "<form" not in text and "iframe" not in text and "<input" not in text


def test_dangerous_attributes_and_links_are_removed_by_the_sanitizer():
    bad = "<a href='javascript:alert(1)'>나쁜 링크</a><img src='x' onerror='alert(1)'>"
    para = f"<p onclick='x()' style='position:fixed'>{LONG}</p>"
    text = extract_main_content(page(f"<article>{para}{bad}</article>"), "https://x.example.com/")
    assert text and "onclick" not in text and "onerror" not in text
    assert "javascript:" not in text and "style=" not in text


def test_relative_links_and_images_are_resolved_against_the_final_address():
    html = page(
        f"<article><p>{LONG}</p><a href='/more'>더 보기</a><img src='pic.png' alt='그림'></article>"
    )
    text = extract_main_content(html, "https://x.example.com/blog/post")
    assert (
        text
        and 'href="https://x.example.com/more"' in text
        and "https://x.example.com/blog/pic.png" in text
    )


def test_lazy_loaded_images_use_the_data_src_address():
    image = "<img src='data:image/gif;base64,R0lGOD' alt='지연'"
    image += " data-src='https://cdn.example.com/real.jpg'>"
    text = extract_main_content(
        page(f"<article><p>{LONG}</p>{image}</article>"), "https://x.example.com/"
    )
    assert text and "https://cdn.example.com/real.jpg" in text and "base64" not in text


@pytest.mark.parametrize(
    "body",
    [
        "",
        "<p>짧은 글</p>",
        "<article><p>너무 짧다</p></article>",
        "<nav>" + "메뉴 " * 100 + "</nav>",
    ],
)
def test_a_page_without_enough_text_gives_nothing(body):
    assert extract_main_content(page(body), "https://x.example.com/") is None


def test_the_minimum_length_is_applied_to_the_real_text():
    assert (
        extract_main_content(
            page(f"<article><p>{'가' * (MIN_TEXT_LENGTH - 1)}</p></article>"),
            "https://x.example.com/",
        )
        is None
    )
    assert extract_main_content(
        page(f"<article><p>{'가' * (MIN_TEXT_LENGTH + 5)}</p></article>"), "https://x.example.com/"
    )


@pytest.mark.parametrize(
    "html",
    [
        "",
        "<<<>>>",
        "<div><p>닫지 않음" * 50,
        "</div></p></article>" * 20,
        "\x00\x01<article>",
        "<article>" * 300 + LONG,
    ],
)
def test_broken_html_never_crashes(html):
    extract_main_content(html, "https://x.example.com/")  # 예외가 없으면 된다


def test_very_deep_nesting_is_cut_off_instead_of_blowing_the_stack():
    html = page("<div>" * 5000 + f"<p>{LONG}</p>" + "</div>" * 5000)
    started = time.monotonic()
    extract_main_content(html, "https://x.example.com/")
    assert time.monotonic() - started < 10  # 제곱 시간이면 몇십 초가 걸린다


def test_the_result_is_deterministic():
    html = page(f"<article><p>{LONG}</p></article><div class='post'><p>{LONG}</p></div>")
    assert extract_main_content(html, "https://x.example.com/") == extract_main_content(
        html, "https://x.example.com/"
    )


def test_text_with_special_characters_is_escaped_not_executed():
    html = page(
        f"<article><p>{LONG} &lt;script&gt;alert(1)&lt;/script&gt; 1 &lt; 2 &amp; 3</p></article>"
    )
    text = extract_main_content(html, "https://x.example.com/")
    assert (
        text and "<script>" not in text and "&lt;script&gt;" in text and "1 &lt; 2 &amp; 3" in text
    )


def test_a_wrapper_named_has_sidebar_is_not_thrown_away():
    html = page(
        f"<div class='site has-sidebar'><div class='content-area'><p>{LONG}</p></div></div>"
    )
    assert extract_main_content(html, "https://x.example.com/")


@pytest.mark.parametrize(
    "name",
    [
        "comments",
        "comment-list",
        "related-posts",
        "share-bar",
        "sidebar-left",
        "ad-slot",
        "newsletter",
        "cookie-banner",
    ],
)
def test_blocks_named_like_noise_are_left_out_even_inside_the_article(name):
    html = page(f"<article><p>{LONG}</p><div class='{name}'><p>잡음 블록</p></div></article>")
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "잡음 블록" not in text


def test_the_article_element_itself_is_never_dropped_by_its_class():
    html = page(f"<article class='comments-enabled sidebar'><p>{LONG}</p></article>")
    assert extract_main_content(html, "https://x.example.com/")


def test_self_closing_tags_are_handled_like_open_and_close_pairs():
    html = page(
        f"<article><p>첫 줄입니다.<br/>둘째 줄입니다.</p><div/><p>{LONG}</p><hr/></article>"
    )
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "첫 줄입니다" in text and "둘째 줄입니다" in text and "본문 문장입니다" in text


def test_a_page_with_far_more_tags_than_the_limit_still_finds_the_text_and_is_fast():
    junk = "<i>x</i>" * 62000  # 노드 수 상한(60000)을 넘긴다
    started = time.monotonic()
    text = extract_main_content(
        page(f"<article><p>{LONG}</p></article>{junk}"), "https://x.example.com/"
    )
    assert text and "본문 문장입니다" in text and time.monotonic() - started < 10


def test_a_huge_article_is_cut_at_the_output_limit():
    from rss_hub.domain.fulltext import MAX_OUTPUT_CHARS

    paragraphs = f"<p>{LONG}</p>" * 400  # 출력 상한보다 훨씬 크다
    text = extract_main_content(page(f"<article>{paragraphs}</article>"), "https://x.example.com/")
    assert text and len(text) < MAX_OUTPUT_CHARS * 1.1


def test_a_parser_failure_means_no_text_instead_of_an_error(monkeypatch):
    from rss_hub.domain import fulltext

    def explode(self, data):
        raise RuntimeError("파서 내부 오류")

    monkeypatch.setattr(fulltext._Builder, "feed", explode)
    assert (
        extract_main_content(page(f"<article><p>{LONG}</p></article>"), "https://x.example.com/")
        is None
    )


def test_a_closing_tag_without_a_matching_open_tag_is_ignored():
    html = page(f"<article><p>{LONG}</p></span></b><p>뒤 문단</p></article>")
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "뒤 문단" in text


def test_the_descent_goes_through_non_candidate_wrappers_to_the_content_block():
    html = page(
        f"<div class='wrap'><center><div class='entry-content'><p>{LONG}</p></div></center></div>"
    )
    assert extract_main_content(html, "https://x.example.com/")


def test_whitespace_between_tags_is_ignored_when_measuring_and_kept_readable():
    html = page(f"<article>\n  <p>{LONG}</p>\n  <p>둘째 문단</p>\n</article>")
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "둘째 문단" in text


def test_the_choice_descends_from_a_wrapper_with_stray_text_to_the_content_block():
    html = page(
        f"<div class='page'><p>래퍼에 섞인 잡음 한 줄</p><div class='blk'><p>{LONG}</p></div></div>"
    )
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "본문 문장입니다" in text and "래퍼에 섞인 잡음" not in text


# ---------- 영상은 재생하지 않고 "영상 보기" 링크로 바꾼다(주소는 글자로 보이지 않는다) ----------


def visible(text: str) -> str:
    """태그를 뺀 화면에 보이는 글자."""
    import re

    return re.sub(r"<[^>]*>", " ", text)


def media_page(media: str) -> str:
    return page(f"<article><p>{LONG}</p>{media}<p>뒤 문단</p></article>")


@pytest.mark.parametrize(
    ("embed", "watch"),
    [
        (
            "https://www.youtube.com/embed/dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
        (
            "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?rel=0",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
        ("//www.youtube.com/embed/dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ("https://player.vimeo.com/video/123456789", "https://vimeo.com/123456789"),
        (
            "https://www.dailymotion.com/embed/video/x8abc",
            "https://www.dailymotion.com/embed/video/x8abc",
        ),
        ("https://tv.naver.com/embed/12345", "https://tv.naver.com/embed/12345"),
        (
            "https://tv.kakao.com/embed/player/cliplink/1",
            "https://tv.kakao.com/embed/player/cliplink/1",
        ),
        ("https://player.twitch.tv/?video=1", "https://player.twitch.tv/?video=1"),
    ],
)
def test_a_known_video_embed_becomes_a_link_that_opens_in_a_new_window(embed, watch):
    text = extract_main_content(
        media_page(f"<iframe src='{embed}' width='560'></iframe>"), "https://x.example.com/"
    )
    assert text and f'href="{watch}"' in text.replace("&amp;", "&")
    assert 'target="_blank"' in text and "noopener" in text and "<iframe" not in text
    assert "영상 보기" in visible(text)


def test_the_address_is_never_shown_as_text_and_the_label_is_fixed():
    text = extract_main_content(
        media_page("<iframe src='https://www.youtube.com/embed/dQw4w9WgXcQ'></iframe>"),
        "https://x.example.com/",
    )
    shown = visible(text)
    assert "youtube" not in shown and "dQw4w9WgXcQ" not in shown and "http" not in shown
    assert shown.count("영상 보기") == 1


def test_the_link_sits_where_the_video_was():
    text = extract_main_content(
        media_page("<iframe src='https://player.vimeo.com/video/1'></iframe>"),
        "https://x.example.com/",
    )
    assert text.index("본문 문장입니다") < text.index("영상 보기") < text.index("뒤 문단")


@pytest.mark.parametrize(
    "src",
    [
        "https://ads.example.com/banner",
        "https://maps.example.org/embed",
        "https://evil.youtube.com.attacker.example/embed/x",
        "javascript:alert(1)",
        "data:text/html,<script>1</script>",
        "ftp://www.youtube.com/embed/x",
        "https://user:pw@www.youtube.com/embed/abcdefgh",
        "",
    ],
)
def test_other_frames_and_unusable_addresses_are_dropped_without_any_link(src):
    text = extract_main_content(
        media_page(f"<iframe src='{src}'></iframe>"), "https://x.example.com/"
    )
    assert (
        text
        and "영상 보기" not in text
        and "<iframe" not in text
        and "attacker" not in text
        and "banner" not in text
    )


def test_a_video_element_with_a_file_address_becomes_a_link():
    media = "<video src='https://cdn.example.com/clip.mp4' controls>"
    media += "지원하지 않는 브라우저입니다</video>"
    text = extract_main_content(media_page(media), "https://x.example.com/")
    assert 'href="https://cdn.example.com/clip.mp4"' in text and "영상 보기" in visible(text)
    assert "지원하지 않는 브라우저" not in text  # 대체 문구는 남기지 않는다


def test_a_video_with_a_source_child_uses_the_first_source():
    media = "<video controls><source src='https://cdn.example.com/a.mp4'><source src='https://cdn.example.com/b.webm'></video>"
    text = extract_main_content(media_page(media), "https://x.example.com/")
    assert 'href="https://cdn.example.com/a.mp4"' in text and "b.webm" not in text


def test_a_relative_video_address_is_resolved_against_the_final_address():
    text = extract_main_content(
        media_page("<video src='/media/clip.mp4'></video>"), "https://x.example.com/blog/post"
    )
    assert 'href="https://x.example.com/media/clip.mp4"' in text


def test_audio_gets_its_own_label():
    text = extract_main_content(
        media_page("<audio src='https://cdn.example.com/a.mp3'></audio>"), "https://x.example.com/"
    )
    assert "오디오 듣기" in visible(text) and "영상 보기" not in text


@pytest.mark.parametrize(
    "media",
    [
        "<video></video>",
        "<video controls>대체 문구</video>",
        "<audio></audio>",
        "<embed>",
        "<object></object>",
    ],
)
def test_media_without_an_address_leaves_nothing_behind(media):
    text = extract_main_content(media_page(media), "https://x.example.com/")
    assert text and "영상 보기" not in text and "오디오" not in text and "대체 문구" not in text


def test_media_inside_dropped_blocks_is_not_turned_into_links():
    top = "<nav><iframe src='https://www.youtube.com/embed/abcdefgh1'></iframe></nav>"
    bottom = "<footer><video src='https://cdn.example.com/f.mp4'></video></footer>"
    text = extract_main_content(
        page(f"{top}<article><p>{LONG}</p></article>{bottom}"), "https://x.example.com/"
    )
    assert text and "영상 보기" not in text


def test_embed_and_object_with_a_known_host_also_become_links():
    text = extract_main_content(
        media_page(
            "<embed src='https://www.youtube.com/v/abcdefgh1'><object data='https://player.vimeo.com/video/42'></object>"
        ),
        "https://x.example.com/",
    )
    assert "https://www.youtube.com/watch?v=abcdefgh1" in text and "https://vimeo.com/42" in text


def test_the_number_of_media_links_is_capped():
    media = "".join(f"<video src='https://cdn.example.com/{n}.mp4'></video>" for n in range(60))
    text = extract_main_content(media_page(media), "https://x.example.com/")
    assert text.count("영상 보기") == 20


def test_a_video_site_address_of_an_unknown_shape_is_kept_as_it_is():
    media = "<iframe src='https://www.youtube.com/playlist?list=PL123'></iframe>"
    media += "<iframe src='https://player.vimeo.com/video/not-a-number'></iframe>"
    text = extract_main_content(media_page(media), "https://x.example.com/")
    assert 'href="https://www.youtube.com/playlist?list=PL123"' in text
    assert 'href="https://player.vimeo.com/video/not-a-number"' in text


def test_a_broken_address_never_crashes_and_makes_no_link():
    text = extract_main_content(
        media_page("<video src='https://[broken/x.mp4'></video>"), "https://x.example.com/"
    )
    assert text and "영상 보기" not in text


def test_a_source_without_an_address_is_skipped_for_the_next_source():
    media = "<video controls><source type='video/mp4'><source src='https://cdn.example.com/c.mp4'></video>"
    text = extract_main_content(media_page(media), "https://x.example.com/")
    assert 'href="https://cdn.example.com/c.mp4"' in text


# ---------- 글과 상관없는 덩어리 정리: 링크 목록, 태그, 공유 막대, 로고, 제목, 하단 안내 ----------

LINK_LIST = (
    "<ul>"
    + "".join(
        f"<li><a href='/p{n}'>다른 글 제목 {n}번: 길게 이어지는 링크 글자</a></li>"
        for n in range(5)
    )
    + "</ul>"
)
SHARE_BAR = (
    "<ul><li><a href='https://twitter.com/x'>Post</a></li><li><a href='https://facebook.com/x'>Post</a></li>"
    "<li><a href='https://linkedin.com/x'>Share</a></li><li>Annotate</li><li><a href='#'>Save</a></li><li>Print</li></ul>"
)


def clean(body: str, title: str = "") -> str:
    text = extract_main_content(
        page(f"<article>{body}</article>"), "https://x.example.com/p", title
    )
    assert text is not None
    return text


def test_a_list_made_only_of_links_is_dropped_together_with_its_label():
    text = clean(f"<p>{LONG}</p><h4>Cybersecurity Guides</h4>{LINK_LIST}<p>뒤 문단</p>")
    assert "본문 문장입니다" in text and "뒤 문단" in text
    assert "Cybersecurity Guides" not in text and "다른 글 제목" not in text


def test_a_share_bar_with_mixed_links_and_labels_is_dropped():
    text = clean(f"<p>{LONG}</p>{SHARE_BAR}<p>뒤 문단</p>")
    for word in ("Post", "Share", "Annotate", "Save", "Print"):
        assert word not in text
    assert "뒤 문단" in text


def test_the_same_share_bar_twice_is_dropped_twice():
    text = clean(f"{SHARE_BAR}<p>{LONG}</p>{SHARE_BAR}")
    assert "Annotate" not in text and "본문 문장입니다" in text


def test_normal_lists_stay():
    items = "<ul><li>첫째 항목은 설명이 충분히 깁니다 그리고 계속됩니다</li><li>둘째 항목도 마찬가지로 설명이 깁니다</li><li>셋째 항목은 <a href='/x'>링크</a>가 섞여 있습니다 그래도 본문입니다</li></ul>"
    words = "<ul><li>사과</li><li>배</li><li>귤</li><li>감</li></ul>"
    text = clean(f"<p>{LONG}</p>{items}{words}")
    assert "첫째 항목" in text and "셋째 항목" in text and "사과" in text and "귤" in text


def test_two_links_in_a_list_are_not_enough_to_call_it_noise():
    text = clean(
        f"<p>{LONG}</p><ul><li><a href='/a'>참고 자료 하나</a></li><li><a href='/b'>참고 자료 둘</a></li></ul>"
    )
    assert "참고 자료 하나" in text


def test_a_row_of_tag_links_and_its_label_are_dropped():
    tags = "<p>Explore more on these topics</p><div><a href='/t/a'>Crypto</a> <a href='/t/b'>Privacy</a> <a href='/t/c'>Sam Altman</a></div>"
    text = clean(f"<p>{LONG}</p>{tags}")
    assert "Explore more" not in text and "Crypto" not in text and "Sam Altman" not in text


@pytest.mark.parametrize(
    "marker",
    [
        "Related Articles",
        "Share this story",
        "Follow Us",
        "Sign up for our newsletters",
        "You might also like",
        "Comments",
        "Read next",
        "관련 기사",
        "댓글",
        "Explore more on these topics",
    ],
)
def test_a_closing_marker_cuts_everything_after_it(marker):
    text = clean(
        f"<p>{LONG}</p><h3>{marker}</h3><p>끝에 붙은 군더더기 문단</p><div><p>더 많은 군더더기</p></div>"
    )
    assert "본문 문장입니다" in text and "군더더기" not in text and marker not in text


def test_a_marker_word_early_in_the_article_does_not_cut_the_real_text():
    text = clean(f"<h3>Related</h3><p>{LONG}</p><p>뒷부분 문단</p>")
    assert "뒷부분 문단" in text  # 글의 앞쪽(40% 이전)에 나온 낱말은 끝 안내로 보지 않는다


def test_a_heading_that_only_starts_like_a_marker_is_kept():
    text = clean(f"<p>{LONG}</p><h3>Related Work and Background</h3><p>이어지는 실제 내용</p>")
    assert "Related Work and Background" in text and "이어지는 실제 내용" in text


def test_the_heading_that_repeats_the_article_title_is_dropped_once():
    text = clean(
        f"<h1>Build a Board That Challenges Your Thinking</h1><p>{LONG}</p><h2>소제목</h2>",
        "Build a Board That Challenges Your Thinking",
    )
    assert "Build a Board" not in text and "소제목" in text


def test_a_title_that_is_contained_in_the_heading_or_the_other_way_around_also_matches():
    assert "Spec Driven" not in clean(
        f"<h2>Spec Driven Development: The Challenges</h2><p>{LONG}</p>", "Spec Driven Development"
    )
    assert "Challenges Of Boards" not in clean(
        f"<h2>Challenges Of Boards</h2><p>{LONG}</p>",
        "Challenges Of Boards | Harvard Business Review",
    )


def test_an_unrelated_heading_is_kept_even_when_a_title_is_given():
    text = clean(
        f"<p>{LONG}</p><h2>완전히 다른 소제목</h2><p>뒷 문단</p>",
        "Build a Board That Challenges Your Thinking",
    )
    assert "완전히 다른 소제목" in text


def test_without_a_title_no_heading_is_removed():
    text = clean(f"<p>{LONG}</p><h2>Build a Board That Challenges Your Thinking</h2><p>뒷 문단</p>")
    assert "Build a Board" in text  # 제목을 모르면 머리글을 빼지 않는다


@pytest.mark.parametrize(
    "image",
    [
        "<img src='https://cdn.example.com/brand.svg' alt='Harvard Business Review'>",
        "<img src='https://cdn.example.com/a.png' alt='site logo'>",
        "<img src='https://cdn.example.com/logo-dark.png'>",
        "<img class='avatar' src='https://cdn.example.com/me.jpg'>",
        "<img src='https://cdn.example.com/sprite.png'>",
    ],
)
def test_logos_and_decorative_images_are_dropped(image):
    assert "<img" not in clean(f"{image}<p>{LONG}</p>")


def test_content_images_stay():
    text = clean(
        f"<p>{LONG}</p><figure><img src='https://cdn.example.com/chart.png' alt='매출 추이'><figcaption>그림 1</figcaption></figure>"
    )
    assert "https://cdn.example.com/chart.png" in text and "그림 1" in text


def test_a_truncated_teaser_ending_with_an_ellipsis_bracket_is_dropped():
    text = clean(
        f"<p>이 글은 요약문입니다. 길게 이어지다가 잘리는 부분 […]</p><p>{LONG}</p><p>일반 문단은 말줄임표로 끝나도 남습니다…</p>"
    )
    assert "요약문입니다" not in text and "일반 문단은" in text


def test_a_standalone_date_line_near_the_top_is_dropped_but_a_date_deep_in_the_text_stays():
    top = clean(f"<p>October 20, 2026</p><p>{LONG}</p>")
    assert "October 20, 2026" not in top
    deep = clean(f"<p>{LONG * 6}</p><p>October 20, 2026</p><p>그날의 일정</p>")
    assert "October 20, 2026" in deep


@pytest.mark.parametrize("date", ["2026-10-20", "2026.10.20", "2026년 10월 20일", "Oct 20, 2026"])
def test_other_date_shapes_near_the_top_are_dropped_too(date):
    assert date not in clean(f"<p>{date}</p><p>{LONG}</p>")


def test_the_harvard_business_review_page_is_reduced_to_its_body():
    share = "<ul><li><a href='http://twitter.com/HarvardBiz'>Post</a></li><li><a href='http://www.facebook.com/HBR'>Post</a></li><li><a href='https://www.linkedin.com/company/hbr'>Share</a></li><li>Annotate</li><li><a href='#'>Save</a></li><li>Print</li></ul>"
    body = (
        "<img src='https://hbr.org/resources/images/logo.svg' alt='Harvard Business Review'>"
        "<h1>Build a Board That Challenges Your Thinking</h1>"
        "<p>An effective board should challenge the forces shaping decision-making at your company. Define what your […]</p>"
        f"<p>October 20, 2026</p>{share}{share}"
        f"<p>{LONG}</p><p>Source: <a href='https://hbr.org/2026/11/building-a-board-that-fits'>This tip is adapted from a book.</a></p>{share}"
    )
    text = clean(body, "Build a Board That Challenges Your Thinking")
    assert "본문 문장입니다" in text and "Source:" in text
    for noise in (
        "Annotate",
        "Print",
        "Save",
        "Post",
        "<img",
        "Build a Board",
        "Define what your",
        "October 20",
    ):
        assert noise not in text, noise


def test_the_gizmodo_page_loses_its_guides_tags_follow_and_newsletter_tail():
    tail = (
        "<h4>Cybersecurity Guides</h4><ul>"
        + "".join(
            f"<li><a href='/vpn/{n}'>Best VPNs for Place {n} in 2026</a></li>" for n in range(5)
        )
        + "</ul>"
        "<p>Explore more on these topics</p><div><a href='/t/crypto'>Crypto</a><a href='/t/privacy'>Privacy</a><a href='/t/zoom'>Zoom</a></div>"
        "<p>Share this story</p><ul><li></li></ul><p><a href='/follow'>Follow Us</a></p><p><a href='/google'>Add Gizmodo on Google</a></p>"
        "<h3>Sign up for our newsletters</h3><p>Subscribe and interact with our community.</p><h3>Related Articles</h3>"
    )
    text = clean(
        f"<p>{LONG}</p><p>{LONG}</p><h3>A Long List of Controversies</h3><p>마지막 본문 문단</p>{tail}"
    )
    assert "마지막 본문 문단" in text and "A Long List of Controversies" in text
    for noise in (
        "Cybersecurity",
        "VPN",
        "Explore more",
        "Crypto",
        "Share this",
        "Follow Us",
        "Gizmodo on Google",
        "newsletters",
        "Related Articles",
    ):
        assert noise not in text, noise


def test_a_sentence_or_a_line_with_a_link_before_a_noise_list_is_not_mistaken_for_its_label():
    text = clean(
        f"<p>{LONG}</p><p>이 문장은 목록 앞에 있지만 문장입니다.</p>{LINK_LIST}<p>Source: <a href='/s'>원문</a></p>{SHARE_BAR}"
    )
    assert "이 문장은 목록 앞에" in text and "Source:" in text and "다른 글 제목" not in text


def test_a_list_of_long_link_texts_is_a_reading_list_not_a_navigation_bar():
    long_item = "함께 읽으면 좋은 긴 글의 제목입니다. " * 6  # 항목 하나가 100자를 넘는다
    items = "".join(f"<li><a href='/r{n}'>{long_item}{n}</a></li>" for n in range(3))
    assert "함께 읽으면 좋은" in clean(f"<p>{LONG}</p><ul>{items}</ul>")


def test_a_label_like_line_at_the_very_end_or_followed_by_plain_text_is_kept():
    assert "마지막 줄" in clean(f"<p>{LONG}</p><h4>마지막 줄</h4>")
    text = clean(f"<p>{LONG}</p><h4>짧은 소제목</h4>바로 이어지는 글자{LINK_LIST}")
    assert "짧은 소제목" in text and "바로 이어지는 글자" in text


@pytest.mark.parametrize("ending", ["[…]", "[...]"])
def test_both_bracket_shapes_of_a_cut_off_summary_are_dropped(ending):
    text = clean(f"<p>요약이 중간에서 잘린 문단입니다 {ending}</p><p>{LONG}</p>")
    assert "잘린 문단" not in text and "본문 문장입니다" in text


def test_a_very_short_heading_is_never_taken_for_the_title():
    text = clean(
        f"<p>{LONG}</p><h2>설계</h2><p>뒷 문단</p>", "설계"
    )  # 너무 짧아서 같은 제목인지 알 수 없다
    assert "설계" in text


# ---------- 실제 페이지(Gizmodo, InfoQ, HBR) 검토에서 나온 규칙 ----------


def giz(body: str) -> str:
    """Gizmodo 모양: 머리 영역(분류, 제목, 요약, 기자 줄, 대표 이미지)은 본문 영역(entry-content) 바깥."""
    hero = (
        "<div class='giz-bg'><span class='giz-cat'><a href='/c/tv'>Television</a></span>"
        "<h1>‘Daredevil: Born Again’ Star Felt Like Season 3 Might Be the End</h1>"
        "<div class='post-excerpt'>According to Woll, who plays Karen Page, the ending felt very different.</div>"
        "<div class='meta'><span>By</span><a href='/a/jen'>Jen Lennon</a>"
        "<time>Published October 20, 2026, 8:00 am ET</time></div><p>Reading time 2 minutes</p>"
        "<figure><img src='https://cdn.example.com/hero.jpg' alt=''><figcaption>© Marvel Studios</figcaption></figure></div>"
    )
    wrap = (
        "<div class='wrap'><div class='col'><article class='post'>"
        f"<div class='entry-content'>{body}</div></article></div></div>"
    )
    return page(f"<main>{hero}{wrap}</main>")


def test_the_header_area_outside_the_article_body_is_left_out():
    body = "".join(f"<p>{LONG}{n}</p>" for n in range(6)) + "<p>둘째 문단입니다.</p>"
    title = "‘Daredevil: Born Again’ Star Felt Like Season 3 Might Be the End"
    text = extract_main_content(giz(body), "https://x.example.com/p", title)
    assert text and "본문 문장입니다" in text and "둘째 문단" in text
    noise = ("Television", "Daredevil", "According to Woll", "By", "Jen Lennon", "Published")
    for word in (*noise, "Reading time", "Marvel"):
        assert word not in text, word


def test_a_promo_paragraph_at_the_end_of_the_article_is_dropped_even_inside_a_blockquote():
    promo = "<blockquote><p>Want more io9 news? Check out <a href='/best'>the best movies and TV shows</a> and <a href='/books'>upcoming books</a> on your radar.</p></blockquote>"
    text = extract_main_content(
        giz(f"<p>{LONG}</p><p>{LONG}</p>{promo}"), "https://x.example.com/p"
    )
    assert text and "본문 문장입니다" in text and "Want more" not in text and "radar" not in text


@pytest.mark.parametrize(
    "promo",
    [
        "Read more about this topic on our site.",
        "Sign up for our newsletter to get updates.",
        "Check out our other stories today.",
        "Subscribe to our channel for more videos.",
    ],
)
def test_promo_openers_at_the_very_end_are_dropped_but_not_in_the_middle(promo):
    end = clean(f"<p>{LONG}</p><p>{promo}</p>")
    assert promo.split()[0] not in end or promo not in end
    middle = clean(f"<p>{LONG}</p><p>{promo}</p><p>{LONG}</p><p>{LONG}</p><p>{LONG}</p>")
    assert promo in middle  # 글 가운데의 같은 문장은 본문일 수 있다


def test_lead_furniture_before_the_first_real_paragraph_is_dropped():
    lead = (
        "<p>InfoQ HomepageNewsGitHub Actions Runner Controller 0.15.0 Targets Reliability at Scale</p>"
        "<div>DevOps</div><h1>GitHub Actions Runner Controller 0.15.0 Targets Reliability at Scale</h1>"
        "<div>Oct 20, 2026 3 min read</div><div>Listen to this article - 0:00</div>"
        "<div>Audio ready to play</div><div>0:00</div><div>0:00</div><div>Reading list</div>"
    )
    text = clean(
        f"{lead}<p>{LONG}</p><p>둘째 문단입니다.</p>",
        "GitHub Actions Runner Controller 0.15.0 Targets Reliability at Scale",
    )
    assert "본문 문장입니다" in text and "둘째 문단" in text
    for noise in (
        "InfoQ",
        "DevOps",
        "min read",
        "Listen to this",
        "Audio ready",
        "0:00",
        "Reading list",
        "Runner Controller",
    ):
        assert noise not in text, noise


def test_a_short_real_first_sentence_is_not_mistaken_for_furniture():
    text = clean(f"<p>이 글은 짧은 첫 문장으로 시작합니다.</p><p>{LONG}</p>")
    assert "짧은 첫 문장" in text


def test_short_labels_after_the_first_real_text_are_kept():
    text = clean(f"<p>{LONG}</p><h3>소제목</h3><p>이어지는 문단입니다.</p><div>짧은 표 제목</div>")
    assert "소제목" in text and "짧은 표 제목" in text  # 앞머리(첫 본문 이전)에서만 군더더기로 본다


def test_a_header_with_an_image_keeps_the_image():
    text = clean(
        f"<div>Reading list</div><div><img src='https://cdn.example.com/a.png' alt='그림'><span>캡션</span></div><p>{LONG}</p>"
    )
    assert "https://cdn.example.com/a.png" in text and "Reading list" not in text


def test_the_same_paragraph_twice_is_kept_once():
    teaser = "An effective board should challenge the forces shaping decision-making at your company, not reinforce them."
    text = clean(f"<div class='dek'><p>{teaser}</p></div><p>{teaser}</p><p>{LONG}</p>")
    assert text.count("An effective board") == 1


def test_short_repeated_lines_are_not_treated_as_duplicates():
    text = clean(f"<p>{LONG}</p><p>네.</p><p>네.</p>")
    assert text.count("네.") == 2


@pytest.mark.parametrize(
    "cls",
    [
        "crumbs",
        "notice",
        "dropdown",
        "reading-list",
        "event__list-box",
        "recorded",
        "typo-eyebrow-2",
        "excerpt",
        "post-excerpt",
        "post-meta",
    ],
)
def test_blocks_with_ui_class_names_from_real_sites_are_dropped(cls):
    text = clean(f"<p>{LONG}</p><div class='{cls}'><p>UI 군더더기 {cls}</p></div>")
    assert "UI 군더더기" not in text and "본문 문장입니다" in text


@pytest.mark.parametrize("marker", ["See more presentations with transcripts", "Recorded at:"])
def test_infoq_style_closing_labels_cut_the_rest(marker):
    text = clean(f"<p>{LONG}</p><p>{LONG}</p><p>{marker}</p><p>Oct 20, 2026</p><p>by</p>")
    assert "본문 문장입니다" in text and "Oct 20, 2026" not in text and marker not in text


def test_the_choice_descends_by_the_plain_score_so_a_boosted_wrapper_does_not_win():
    # article/main 가산점이 붙은 바깥 덩어리가 본문 블록(점수 0.85 이상)을 가리지 못한다
    html = page(
        f"<main><div class='head'><p>머리 영역 문장입니다. 짧은 소개글 하나.</p></div><div class='body'><p>{LONG}</p></div></main>"
    )
    text = extract_main_content(html, "https://x.example.com/")
    assert text and "머리 영역" not in text and "본문 문장입니다" in text


@pytest.mark.parametrize(
    "inline",
    [
        "<i>Daredevil: Born Again</i>",
        "<a href='/s'>Born Again</a>",
        "<strong>Season 3</strong>",
        "<em>The Cycle</em>",
        "<span>Karen Page</span>",
        "<code>ARC</code>",
    ],
)
def test_a_short_inline_element_at_the_start_of_the_first_paragraph_is_part_of_the_text(inline):
    text = clean(
        f"<p>The news that {inline} would end came as a shock to fans of the show. {LONG}</p>"
    )
    label = re.sub(r"<[^>]+>", "", inline)
    assert f"The news that {label}" in re.sub(r"<[^>]+>", "", text)


def test_inline_text_that_starts_a_paragraph_is_kept_even_before_any_other_text():
    text = clean(f"<p><em>Daredevil: Born Again</em> would end with season three. {LONG}</p>")
    assert "Daredevil: Born Again" in text


def test_a_category_span_in_the_same_block_as_the_text_is_removed_and_the_image_stays():
    block = (
        "<div><span class='cat'><a href='/c/tv'>Television</a></span>"
        f"<figure><img src='https://cdn.example.com/hero.jpg' alt=''></figure><p>{LONG}</p></div>"
    )
    html = extract_main_content(page(f"<main>{block}</main>"), "https://x.example.com/p") or ""
    assert "Television" not in re.sub(r"<[^>]+>", " ", html)
    assert "https://cdn.example.com/hero.jpg" in html


def test_a_bare_url_after_only_short_blocks_does_not_remove_the_whole_text():
    """주소 줄 앞이 처음까지 짧은 덩어리뿐이면 본문이 통째로 사라지므로 주소 줄만 뺀다."""
    paras = [("가나다 " * 30) + f"끝{n}." for n in range(3)]
    html = page(
        "<article>" + "".join(f"<p>{para}</p>" for para in paras) + ""
        "<p><a href='https://a.example.com/x'>https://a.example.com/x</a></p></article>"
    )
    text = extract_main_content(html, "https://x.example.com/post")
    assert text is not None and all(para in text for para in paras)
    assert "a.example.com" not in text


def test_the_walk_back_stops_at_a_long_paragraph_and_at_the_size_budget():
    paras = [("가나다 " * 47) + f"끝{n}." for n in range(5)]  # 약 190자: 600자 안에서 셋까지 빠진다
    shorts = "".join(f"<p>{para}</p>" for para in paras)
    html = page(
        f"<article><p>{LONG}</p>{shorts}"
        "<p><a href='https://a.example.com/x'>https://a.example.com/x</a></p></article>"
    )
    text = extract_main_content(html, "https://x.example.com/post")
    assert text is not None and "본문 문장입니다" in text and "a.example.com" not in text
    assert [para in text for para in paras] == [True, True, False, False, False]


NAVER_SHELL = (
    "<script language='JavaScript'>\n\ttop.location.replace('https:\\/\\/m.blog.naver.com"
    "\\/PostView.naver?blogId=a&logNo=1');\n</script>"
)


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        (NAVER_SHELL, "https://m.blog.naver.com/PostView.naver?blogId=a&logNo=1"),
        ("<script>window.location.href = '/next';</script>", "https://a.example.com/next"),
        ('<script>location = "https://b.example.com/x"</script>', "https://b.example.com/x"),
        ('<meta http-equiv="refresh" content="0; url=/moved">', "https://a.example.com/moved"),
        ("<p>그냥 짧은 글입니다.</p>", None),
        ("<script>location.replace('javascript:alert(1)')</script>", None),
        ("<script>location.replace('/x')</script>" + "x" * MAX_SHELL_LENGTH, None),
        ("<script>location.replace('http://[')</script>", None),  # 깨진 주소
        ('<meta http-equiv="refresh" content="0; url=//[bad">', None),
    ],
)
def test_a_short_shell_page_that_only_redirects_gives_its_target(html, expected):
    assert find_page_redirect(html, "https://a.example.com/post") == expected


def sentences(tag, count):
    return " ".join(
        f"{tag} {n}번째로 나오는 문장이고 다른 문장과 겹치지 않도록 길게 씁니다."
        for n in range(count)
    )


def test_the_coverage_is_the_share_of_rss_sentences_found_in_the_extracted_text():
    reference = f"<p>{sentences('가', 4)}</p>"
    assert reference_coverage(reference, f"<p>{sentences('가', 4)}</p>") == 1.0
    assert reference_coverage(reference, f"<p>{sentences('가', 2)}</p>") == 0.5
    assert reference_coverage(reference, "<p>전혀 다른 글</p>") == 0.0


def test_a_short_rss_body_is_not_compared():
    assert reference_coverage("<p>짧은 요약</p>", "<p>아무 글</p>") is None
    assert reference_coverage("<p>" + "가 " * 80 + "</p>", "<p>아무 글</p>") is None  # 문장이 없다


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        (sentences("전", 12), True),
        (sentences("전", 12) + " […]", False),
        (sentences("전", 12) + " Read more", False),
        (sentences("전", 12) + "...", False),
        (sentences("전", 2), False),
    ],
)
def test_the_rss_body_is_complete_only_when_long_and_not_cut_off(reference, expected):
    assert reference_is_complete(f"<p>{reference}</p>") is expected


def test_a_page_whose_text_never_reaches_the_rss_is_returned_with_the_best_coverage():
    reference = f"<p>{sentences('RSS', 8)}</p>"
    html = page(f"<article><p>{sentences('딴', 8)}</p></article>")
    result = extract_article(html, "https://x.example.com/post", "", reference)
    assert result is not None and result.coverage == 0.0
    assert extract_article(html, "https://x.example.com/post").coverage is None
    assert extract_article("", "https://x.example.com/post", "", reference) is None


def test_reference_lines_split_at_blocks_and_skip_urls_and_feed_footers():
    lines = [
        "첫 줄에는 충분히 긴 문장이 한 줄 들어 있습니다 그래서 열쇠가 됩니다",
        "둘째 줄도 충분히 긴 문장입니다 그래서 열쇠가 됩니다 여기에도",
        "제목 없는 목록의 항목도 문장 부호 없이 길게 적습니다 그래서 열쇠가 됩니다",
    ]
    reference = (
        f"<p>{lines[0]}<br>{lines[1]}</p><ul><li>{lines[2]}</li></ul>"
        '<p><a href="https://a.example.com/x">https://a.example.com/x</a></p>'
        '<p>The post <a href="x">제목</a> appeared first on <a href="y">사이트</a>.</p>'
    )
    assert len(_reference_keys(reference)) == 3  # 주소 줄과 자동 문구는 뺀다
    assert reference_coverage(reference, f"<p>{' '.join(lines)}</p>") == 1.0


@pytest.mark.parametrize("between", ["", "<script>var a = 1;</script>", "중간에 낀 글자"])
def test_a_related_posts_title_in_the_middle_keeps_the_body_that_follows_it(between):
    before, after = sentences("앞쪽", 30), sentences("뒤쪽", 9)
    html = page(
        f"<article><p>{before}</p><h3>Related Articles</h3>{between}<p>{after}</p></article>"
    )
    text = extract_main_content(html, "https://x.example.com/post")
    assert text is not None and "뒤쪽 8번째" in text


def test_a_frame_without_an_address_is_skipped_when_looking_for_the_main_frame():
    shell = '<iframe name="ad"></iframe><iframe id="mainFrame" src="/real"></iframe>'
    assert find_page_redirect(shell, "https://a.example.com/post") == "https://a.example.com/real"


def test_the_best_attempt_is_kept_even_when_no_attempt_reaches_the_minimum_coverage():
    page_html = (
        '<html><body><div id="content"><article class="post"><div class="entry-content">'
        f"{WP_BODY}</div></article></div></body></html>"
    )
    reference = WP_BODY + f"<p>{sentences('RSS에만', 3)}</p>"  # RSS에는 있고 페이지에는 없는 내용
    result = extract_article(page_html, "https://x.example.com/post", "", reference)
    assert result is not None and 0 < result.coverage < COVERAGE_MIN
    assert "AWS에 배포하고 URL 알려줘" in result.html  # 제목과 목록을 되살린 쪽이 남는다


@pytest.mark.parametrize("name", ["data-breeze", "data-lazy-src", "data-original", "data-hi-res"])
def test_lazy_loaded_images_of_other_plugins_keep_their_address(name):
    image = (
        f"<img src='data:image/svg+xml;base64,PHN2Zz4=' {name}='https://cdn.example.com/real.jpg'>"
    )
    text = extract_main_content(
        page(f"<article><p>{LONG}</p>{image}</article>"), "https://x.example.com/"
    )
    assert text and 'src="https://cdn.example.com/real.jpg"' in text


def test_full_text_keeps_emoji_as_characters_and_image_alignment():
    emoji = "<img src='https://s.w.org/images/core/emoji/17.0.2/72x72/2611.png' class='wp-smiley' alt='☑'>"
    picture = "<img src='https://cdn.example.com/a.jpg' class='alignleft size-medium' alt='도표'>"
    text = extract_main_content(
        page(
            f"<article><p>{LONG}{emoji}</p><p>{picture}그림 옆으로 흐르는 다른 문단입니다.</p></article>"
        ),
        "https://x.example.com/",
    )
    assert text and "☑" in text and "s.w.org" not in text and 'class="alignleft"' in text


def test_only_caption_boxes_pass_their_class_on_from_the_full_text():
    box = "<div class='wp-caption alignright'><img src='https://cdn.example.com/a.jpg'>설명</div>"
    other = "<div class='utility alignleft'>다른 상자의 문장입니다.</div>"
    text = extract_main_content(
        page(f"<article><p>{LONG}</p>{box}{other}</article>"), "https://x.example.com/"
    )
    assert text and 'class="wp-caption alignright"' in text
    assert "<div>다른 상자의 문장입니다.</div>" in text


def test_a_short_lead_block_ending_in_an_invisible_character_is_still_text():
    lead = "<div><p>3. 아버지가 돌아가셔서 조문을 온 아들이었음.\u200b</p><p>\u200b</p></div>"
    html = page(f"<article>{lead}<p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></article>")
    assert "아버지가 돌아가셔서" in extract_main_content(html, "https://blog.example.com/a")


def test_link_cells_of_a_table_at_the_top_of_the_article_are_kept():
    table = (
        "<table><tr><td>목록</td><td>구간</td></tr>"
        '<tr><td><a href="/1">1편</a></td><td>복개 시점부터 합류점까지</td></tr>'
        '<tr><td><p><a href="/2">2편</a></p></td><td>동부시장 입구까지</td></tr></table>'
    )
    html = page(f"<article>{table}<p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></article>")
    out = extract_main_content(html, "https://blog.example.com/a")
    assert "1편</a>" in out and "2편</a>" in out


def test_a_byline_in_a_one_cell_layout_table_is_still_left_out():
    head = '<table><tr><td><span><a href="/c">Television</a></span></td></tr></table>'
    html = page(
        f"<article>{head}<p>{'This is the long body sentence of the post. ' * 20}</p></article>"
    )
    assert "Television" not in extract_main_content(html, "https://blog.example.com/a")


def test_a_menu_in_a_one_row_layout_table_is_still_left_out():
    menu = '<table><tr><td><a href="/g">안부</a></td><td><a href="/n">공지글</a></td></tr></table>'
    html = page(f"<article>{menu}<p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></article>")
    out = extract_main_content(html, "https://blog.example.com/a")
    assert "안부" not in out and "공지글" not in out


def test_a_byline_is_left_out_when_the_whole_page_is_laid_out_as_a_table():
    body_text = "This is the long body sentence of the post. " * 20
    cell = f'<span><a href="/c">Television</a></span><p>{body_text}</p>'
    rows = f"<tr><td>menu</td><td>{cell}</td></tr><tr><td>foot</td><td>note</td></tr>"
    assert "Television" not in extract_main_content(
        page(f"<table>{rows}</table>"), "https://a.com/x"
    )


def test_each_table_is_judged_only_once(monkeypatch):
    judged: list[object] = []
    original = fulltext._is_data_table
    monkeypatch.setattr(fulltext, "_is_data_table", lambda t: judged.append(t) or original(t))
    table = f"<table>{'<tr><td><p></p></td><td><p></p></td></tr>' * 50}</table>"
    html = page(f"<article>{table}<p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></article>")
    extract_main_content(html, "https://blog.example.com/a")
    assert len(judged) == 1


def test_a_one_column_link_table_at_the_top_is_treated_as_a_menu():
    table = '<table><tr><td><a href="/1">1편</a></td></tr><tr><td><a href="/2">2편</a></td></tr></table>'
    html = page(f"<article>{table}<p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></article>")
    assert "1편" not in extract_main_content(html, "https://blog.example.com/a")


def naver(inner):
    tail = f"<div class='se-component se-text'><p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></div>"
    html = page(f"<div class='se-main-container'>{inner}{tail}</div>")
    return extract_main_content(html, "https://m.blog.naver.com/PostView.naver?blogId=a&logNo=1")


def test_short_lines_at_the_top_of_a_naver_post_are_all_kept():
    lines = "".join(
        f"<p><span>{t}</span></p>" for t in ("제목: 지푸라기 왕관", "저자: 박상영", "그런데 웬걸.")
    )
    out = naver(f"<div class='se-component se-text'>{lines}</div>")
    assert all(t in out for t in ("지푸라기 왕관", "저자: 박상영", "그런데 웬걸."))


def test_a_naver_photo_with_a_linked_source_caption_is_kept():
    photo = (
        "<div class='se-component se-image'><a href='/v'><img src='https://img.example.com/p.jpg'></a>"
        "<p><a href='/a'>© 감서,</a> <a href='/o'>출처 OGQ</a></p></div>"
    )
    out = naver(photo)
    assert "p.jpg" in out and "출처 OGQ" in out


def test_a_naver_link_preview_card_leaves_its_title_link():
    card = (
        "<div class='se-component se-oglink'><a href='/x'><img src='https://img.example.com/t.jpg'></a>"
        "<a href='/x'><strong class='se-oglink-title'>조석래 회장 건강악화로 재입원</strong></a></div>"
    )
    out = naver(card)
    assert "t.jpg" not in out and "재입원</a>" in out


def test_words_wrapped_in_spans_inside_a_lead_paragraph_are_kept():
    lead = "<p><span>정보 취약계층의 디지털 격차 해소는 </span><span>필수 과제</span><span>가 되었습니다.</span></p>"
    html = page(f"<article>{lead}<p>{'본문을 이루는 긴 문장입니다. ' * 30}</p></article>")
    assert "필수 과제" in extract_main_content(html, "https://blog.example.com/a")


def test_authored_images_and_cards_are_not_dropped_because_of_their_names():
    inner = (
        "<div class='se-component se-image'><img src='https://img.example.com/logo.jpg'></div>"
        "<div class='se-component se-oembed'><a href='/v'>함께 보면 좋은 영상 소개</a></div>"
    )
    out = naver(inner)
    assert "logo.jpg" in out and "함께 보면 좋은 영상" in out


def test_noise_outside_the_authored_area_is_still_left_out():
    inside = "영역 안의 본문 문장입니다. " * 10
    outside = "영역 밖의 본문 문장입니다. " * 30
    html = page(
        f"<article><div class='se-main-container'><p>{inside}</p></div><p>{outside}</p>"
        "<div class='related-posts'><p>다른 글 추천 목록입니다.</p></div></article>"
    )
    out = extract_main_content(html, "https://blog.example.com/a")
    assert "영역 안의 본문" in out and "영역 밖의 본문" in out and "다른 글 추천" not in out


def _sentence_page(paragraph):
    lead = "본문을 이루는 긴 문장입니다. " * 30
    html = page(f"<article><p>{lead}</p>{paragraph}<p>마지막 문단입니다.</p></article>")
    return extract_main_content(html, "https://blog.example.com/a")


def test_a_date_span_inside_a_sentence_is_kept():
    out = _sentence_page("<p><span>2026년 1월 2일</span><span>에 행사가 열렸습니다.</span></p>")
    assert "2026년 1월 2일" in out


def test_an_end_marker_word_in_the_middle_of_a_sentence_does_not_cut_the_article():
    out = _sentence_page("<p>글에 다는 <span>태그</span><span>는 분류에 씁니다.</span></p>")
    assert "태그" in out and "마지막 문단" in out


def test_a_bold_label_opening_a_paragraph_still_ends_the_article():
    out = _sentence_page("<p><strong>About the author:</strong> A guest writer.</p>")
    assert "About the author" not in out and "마지막 문단" not in out


@pytest.mark.parametrize("empty", ["<br>", '<a name="more"></a>'])
def test_an_empty_element_before_the_label_does_not_hide_the_end_marker(empty):
    out = _sentence_page(f"<p>{empty}<strong>About the author:</strong> A guest writer.</p>")
    assert "About the author" not in out and "마지막 문단" not in out


@pytest.mark.parametrize("tag", ["p", "div"])
def test_a_block_full_of_empty_elements_is_handled_quickly(tag):
    block = f"<{tag}>{'<br>' * 30_000}{'<span>글</span>' * 20_000}</{tag}>"
    started = time.perf_counter()
    extract_main_content(page(f"<article>{block}</article>"), "https://a.com/x")
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize("wrapper", ["widget Blog", "sidebar_layout", "sidebar-layout-inner"])
def test_a_body_wrapper_with_a_noise_like_name_is_read(wrapper):
    body_text = "This is the long body sentence of the post. " * 20
    html = page(f'<div class="{wrapper}"><div class="post-body"><p>{body_text}</p></div></div>')
    assert "long body sentence" in (extract_main_content(html, "https://a.com/x") or "")


@pytest.mark.parametrize("wrapper", ["widget PopularPosts", "sidebar", "sidebar_right", "widget"])
def test_real_side_blocks_are_still_left_out(wrapper):
    body_text = "This is the long body sentence of the post. " * 20
    side = f'<div class="{wrapper}"><p>Unrelated side block words are here.</p></div>'
    html = page(f"<article><p>{body_text}</p>{side}</article>")
    assert "Unrelated side block" not in extract_main_content(html, "https://a.com/x")


def test_the_share_and_label_footer_of_a_blogger_post_is_left_out():
    body_text = "This is the long body sentence of the post. " * 20
    footer = "<div class='post-footer'><span>Email This BlogThis! Share to X</span></div>"
    html = page(f"<div class='widget Blog'><p>{body_text}</p>{footer}</div>")
    out = extract_main_content(html, "https://a.com/x")
    assert "long body sentence" in out and "BlogThis" not in out


@pytest.mark.parametrize("side", ["sidebar-layout__sidebar", "sidebar_layout_aside"])
def test_a_side_column_inside_a_sidebar_layout_is_left_out(side):
    body_text = "This is the long body sentence of the post. " * 20
    column = f'<div class="{side}"><p>Unrelated side column words are here.</p></div>'
    html = page(f"<article><p>{body_text}</p>{column}</article>")
    assert "Unrelated side column" not in extract_main_content(html, "https://a.com/x")


@pytest.mark.parametrize("name", ["comments", "blog-pager", "widget BlogArchive"])
def test_extra_boxes_inside_a_blogger_wrapper_are_still_left_out(name):
    body_text = "This is the long body sentence of the post. " * 20
    box = f'<div class="{name}"><p><a href="/1">Older extra box words</a></p><p><a href="/2">Newer one</a></p></div>'
    html = page(f"<div class='widget Blog'><p>{body_text}</p>{box}</div>")
    assert "extra box words" not in extract_main_content(html, "https://a.com/x")


def test_a_layout_modifier_that_mentions_a_sidebar_does_not_drop_the_body():
    body_text = "This is the long body sentence of the post. " * 20
    wrapper = "sidebar-layout sidebar-layout--with-sidebar"
    html = page(f'<div class="{wrapper}"><div class="post-body"><p>{body_text}</p></div></div>')
    assert "long body sentence" in (extract_main_content(html, "https://a.com/x") or "")


def _extracted(markup: str) -> str:
    html = page(f"<article><p>{LONG}</p>{markup}</article>")
    return extract_main_content(html, "https://a.com/x") or ""


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ("<ul><li>first item<li>second item</ul>", "<li>first item</li><li>second item</li>"),
        (
            "<ul><li><span>first item<li>second item</ul>",
            "<li><span>first item</span></li><li>second item</li>",
        ),
        (
            "<dl><dt>term one<dd>meaning one<dt>term two</dl>",
            "<dt>term one</dt><dd>meaning one</dd><dt>term two</dt>",
        ),
        (
            "<table><tr><td>cell one<td>cell two<tr><td>cell three</table>",
            "<tr><td>cell one</td><td>cell two</td></tr><tr><td>cell three</td></tr>",
        ),
        (
            "<p>paragraph one<p>paragraph two<ul><li>item</ul>",
            "<p>paragraph one</p><p>paragraph two</p><ul>",
        ),
    ],
)
def test_omitted_end_tags_are_implied(markup, expected):
    assert expected in _extracted(markup)


def test_a_nested_list_stays_inside_its_parent_item():
    markup = "<ul><li>outer item<ul><li>inner one<li>inner two</ul><li>next outer</ul>"
    expected = "<li>outer item<ul><li>inner one</li><li>inner two</li></ul></li><li>next outer</li>"
    assert expected in _extracted(markup)


def test_skipped_closing_tags_do_not_use_up_the_depth_limit():
    block = "<div><span><b><i>word</div>" * 100
    assert "<li>last item</li>" in _extracted(block + "<ul><li>last item</li></ul>")


def _link_items(count: int) -> str:
    return "".join(
        f'<li><a href="/n/{n}">오늘 나온 개발 도구 소식 {n}번, 무엇이 달라졌는지 정리한 글 (example.com)</a>\n'
        for n in range(count)
    )


def test_a_post_that_is_mostly_a_list_of_news_links_is_still_extracted():
    html = page(
        f'<div class="main"><div class="post-body"><ul>{_link_items(200)}</ul></div></div><div class="cap"></div>'
    )
    result = extract_main_content(html, "https://a.com/x") or ""
    assert result.count("<li>") == 200 and "소식 199번" in result


def test_a_page_with_only_an_unnamed_link_menu_has_no_body():
    html = page(f'<div class="box"><ul>{_link_items(20)}</ul></div>')
    assert extract_main_content(html, "https://a.com/x") is None


def test_category_headings_in_a_news_post_are_kept():
    groups = "".join(
        f"<h3>분야 {name}</h3><ul>{_link_items(10)}</ul>" for name in ("하나", "둘", "셋")
    )
    result = extract_main_content(page(f'<div class="post-body">{groups}</div>'), "https://a.com/x")
    assert all(f"분야 {name}" in (result or "") for name in ("하나", "둘", "셋"))


def test_a_list_of_other_articles_is_not_taken_when_it_shares_nothing_with_the_feed():
    html = page(f'<div id="content"><ul>{_link_items(20)}</ul></div>')
    reference = (
        "<p>"
        + "이 기사는 유료 구독자에게만 공개되는 것으로, 올해 반도체 시장의 흐름과 전망을 자세히 다루고 있습니다. "
        * 10
        + "</p>"
    )
    assert extract_article(html, "https://a.com/x", reference=reference) is None


def test_a_main_element_counts_as_a_named_body():
    result = extract_main_content(
        page(f"<main><ul>{_link_items(20)}</ul></main>"), "https://a.com/x"
    )
    assert (result or "").count("<li>") == 20


@pytest.mark.parametrize(
    ("markup", "expected"),
    [
        ("<ul><li>outer<menu><li>inner</li></menu></li></ul>", "<li>outer<li>inner</li></li>"),
        (
            "<table><thead><tr><th>a<tbody><tr><td>b</table>",
            "<thead><tr><th>a</th></tr></thead><tbody><tr><td>b</td></tr></tbody>",
        ),
        (
            "<table><tbody><tr><td>a<tfoot><tr><td>b</table>",
            "<tbody><tr><td>a</td></tr></tbody><tfoot><tr><td>b</td></tr></tfoot>",
        ),
    ],
)
def test_menus_and_table_sections_keep_their_shape(markup, expected):
    assert expected in _extracted(markup)


_TALK = "모든 기술 부채가 같지는 않다"
_SUMMARY = (
    "이 발표는 기술 부채의 우선순위를 정하는 방법과 경영진을 설득하는 방법을 설명합니다. " * 3
)
_PLAYER = (
    '<div class="box"><div class="switch"><label>View Presentation</label>'
    "<ul><li><button>Slides</button></li><li><button>Video</button></li></ul></div>"
    "<div><div>Speed:<ul><li></li><li></li></ul></div><div><span>37:27</span></div></div></div>"
)


def _talk_page(controls: str = "") -> Extraction | None:
    """요약이 대본 바깥에 있어서 범위를 넓혀 다시 뽑는 발표 영상 페이지."""
    transcript = f"<p>{LONG}</p>" * 20
    html = page(
        f"<article><h1>{_TALK}</h1>{controls}<div><p>{_SUMMARY}</p></div>"
        f'<div id="presentationNotes">{transcript}</div></article>'
    )
    return extract_article(html, "https://a.com/x", _TALK, f"<p>{_SUMMARY}</p>")


def test_player_controls_are_not_part_of_the_body():
    result = _talk_page(_PLAYER)
    assert result is not None and _SUMMARY.strip() in result.html
    assert not re.search("View Presentation|Speed:|37:27|<li>", result.html)


def test_the_title_is_not_repeated_when_a_wider_block_is_taken():
    result = _talk_page()
    assert result is not None and _SUMMARY.strip() in result.html
    assert _TALK not in result.html


def test_empty_list_items_are_left_out():
    markup = "<ul><li>first item</li><li><button>x</button></li><li></li></ul>"
    assert "<ul><li>first item</li></ul>" in _extracted(markup)


@pytest.mark.parametrize(
    "markup",
    [
        '<ul><li><img src="/a.jpg" alt="a"></li></ul>',
        "<div><p>37:27</p></div>",
    ],
)
def test_picture_items_and_lone_times_are_kept(markup):
    result = _extracted(markup)
    assert "<img" in result or "37:27" in result


_EMPTY_DOTS = "<ul><li></li><li></li></ul>"


@pytest.mark.parametrize(
    ("markup", "kept"),
    [
        (f'<div><img src="/a.jpg" alt="a"><img src="/b.jpg" alt="b">{_EMPTY_DOTS}</div>', "b.jpg"),
        (
            f'<div><iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>{_EMPTY_DOTS}</div>',
            "dQw4w9WgXcQ",
        ),
        (
            f"<div><div>Speed:{_EMPTY_DOTS}</div><p>12:30\n          점심 뒤에 시작하는 순서를 설명하는 문단입니다.</p></div>",
            "점심 뒤에 시작하는",
        ),
    ],
)
def test_content_next_to_empty_controls_is_kept(markup, kept):
    assert kept in _extracted(markup)


def test_many_times_next_to_each_other_are_checked_quickly():
    started = time.monotonic()
    extract_main_content(
        page(f"<article><p>{LONG}</p>{'<p>1:00</p>' * 20000}</article>"), "https://a.com/x"
    )
    assert time.monotonic() - started < 5


def test_a_short_paragraph_beside_a_dropped_list_is_kept():
    share = '<ul class="share"><li><a href="/x">공유</a></li></ul>'
    assert "읽어 주셔서 감사합니다." in _extracted(
        f"<div><p>읽어 주셔서 감사합니다.</p>{share}</div>"
    )


@pytest.mark.parametrize("space", ["&#8203;", "&#65279;"])
def test_items_with_only_invisible_characters_are_left_out(space):
    assert "<ul><li>first item</li></ul>" in _extracted(
        f"<ul><li>first item</li><li>{space}</li></ul>"
    )


def test_a_short_paragraph_beside_a_list_of_dropped_items_is_kept():
    share = '<ul><li class="share"><a href="/x">공유</a></li></ul>'
    assert "읽어 주셔서 감사합니다." in _extracted(
        f"<div><p>읽어 주셔서 감사합니다.</p>{share}</div>"
    )


def test_a_button_list_with_a_form_inside_is_still_a_control():
    controls = (
        "<div><label>Download</label><ul><li><button>Slides</button></li>"
        '<form action="/pdf"><input type="hidden"></form></ul></div>'
        "<div><span>37:27</span></div>"
    )
    result = _extracted(f"<div>{controls}</div>")
    assert "Download" not in result and "37:27" not in result
