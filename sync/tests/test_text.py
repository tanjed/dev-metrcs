from app.text import html_to_text


def test_comment_html_becomes_plain_text():
    assert html_to_text('<div>Hi <a href="#" data-vss-mention="version:2.0,x">@Ann B</a>,<br>see&nbsp;this &lt;b&gt;</div><div>line 2</div>') == "Hi @Ann B,\nsee this <b>\nline 2"
    assert html_to_text("<ul><li>one</li><li>two</li></ul>") == "one\ntwo"
    assert html_to_text("a<script>alert(1)</script><style>p{}</style>b") == "ab"


def test_pictures_are_named_and_empty_is_empty():
    assert html_to_text('<img src="https://x/y.png">') == "[picture]"
    assert html_to_text(None) == "" and html_to_text("plain\n\n\n\ntext") == "plain\n\ntext"
