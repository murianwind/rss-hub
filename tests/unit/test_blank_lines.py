import pytest

from rss_hub.domain.blank_lines import collapse_blank_lines

ONE = "<div><br></div>"
BLANKS = [
    "<p><span>\u200b</span></p>",
    "<p>\xa0</p>",
    "<div><br></div>",
    "<p><b><br></b></p>",
    "<div><div><br></div></div>",
]


@pytest.mark.parametrize("blank", BLANKS)
def test_a_run_of_blank_lines_becomes_one(blank):
    assert collapse_blank_lines(f"<p>a</p>{blank * 7}<p>b</p>") == f"<p>a</p>{ONE}<p>b</p>"


def test_blank_lines_at_the_start_and_end_are_removed():
    blank = "<p><span>\u200b</span></p>"
    assert collapse_blank_lines(f"{blank * 3}<p>a</p>{blank * 4}") == "<p>a</p>"


def test_a_run_that_crosses_wrapper_boundaries_becomes_one():
    html = "<div><p>a</p><p><br></p></div><div><p><br></p><p>b</p></div>"
    assert collapse_blank_lines(html) == f"<div><p>a</p>{ONE}</div><div><p>b</p></div>"


@pytest.mark.parametrize(
    "html",
    [
        "<p>a</p><p>b</p>",
        "<p>a<br><br>b</p>",
        '<p>a</p><div><img src="x.jpg"></div><p>b</p>',
        "<p>a</p><hr><p>b</p>",
        "<pre>a\n<div><br></div><div><br></div>b</pre>",
        "<table><tbody><tr><td><p><br></p><p><br></p></td></tr></tbody></table>",
        "<p>a</p><div></div><p>b</p>",
        "",
    ],
)
def test_text_pictures_tables_and_code_are_left_as_they_are(html):
    assert collapse_blank_lines(html) == html


def test_a_picture_between_blank_lines_keeps_one_on_each_side():
    blank = "<p><br></p>"
    html = f'<p>a</p>{blank * 2}<img src="x.jpg">{blank * 2}<p>b</p>'
    assert collapse_blank_lines(html) == f'<p>a</p>{ONE}<img src="x.jpg">{ONE}<p>b</p>'


def test_a_long_body_of_blank_lines_is_handled_quickly():
    html = "<p>a</p>" + "<div>" * 2000 + "<p><br></p>" * 20000 + "</div>" * 2000 + "<p>b</p>"
    assert collapse_blank_lines(html).count("<br>") == 1


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("<p>a</p><br><br><br><p>b</p>", f"<p>a</p>{ONE}<p>b</p>"),
        ("<br><br><p>a</p><br><br>", "<p>a</p>"),
        ("<p>a</p><p><br></p><br><br><p><br></p><p>b</p>", f"<p>a</p>{ONE}<p>b</p>"),
        ("<p>a</p><br><br>b", f"<p>a</p>{ONE}b"),
        ("a<br><br>b", "a<br><br>b"),
        ('<img src="x.jpg"><br><br>b', '<img src="x.jpg"><br><br>b'),
        ("<p><br>a</p>", "<p><br>a</p>"),
    ],
)
def test_line_breaks_between_blocks_count_as_blank_lines(html, expected):
    assert collapse_blank_lines(html) == expected


@pytest.mark.parametrize(
    "block",
    [
        "<dl><dt>a</dt></dl>",
        "<dl><dd>a</dd></dl>",
        "<figure><figcaption>a</figcaption></figure>",
        "<table><caption>a</caption></table>",
    ],
)
def test_line_breaks_after_other_blocks_count_as_blank_lines(block):
    assert collapse_blank_lines(f"{block}<br><br><br><p>b</p>") == f"{block}{ONE}<p>b</p>"


@pytest.mark.parametrize("blank", ["<ins></ins>", "<del></del>", "<p><ins><br></ins></p>"])
def test_empty_edit_marks_do_not_split_a_run_of_blank_lines(blank):
    html = f"<p>a</p><p><br></p>{blank}<p><br></p><p>b</p>"
    assert collapse_blank_lines(html).count("<br>") == 1
