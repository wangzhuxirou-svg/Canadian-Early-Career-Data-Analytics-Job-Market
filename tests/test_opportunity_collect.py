import pytest

from src.opportunities.collect import parse_post_url

@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://www.instagram.com/p/De2UJ_XD2Zj/?utm_source=ig_web_copy_link",
            ("De2UJ_XD2Zj", "https://www.instagram.com/p/De2UJ_XD2Zj/"),
        ),
        (
            "https://instagram.com/reel/Abc_123/",
            ("Abc_123", "https://www.instagram.com/reel/Abc_123/"),
        ),
        (
            "https://www.instagram.com/amacss_utsc/p/DezKA-mRV-M/?utm_source=profile",
            ("DezKA-mRV-M", "https://www.instagram.com/p/DezKA-mRV-M/"),
        ),
    ],
)
def test_parse_supported_post_urls(url, expected):
    assert parse_post_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://www.instagram.com/p/De2UJ_XD2Zj/",
        "https://example.com/p/De2UJ_XD2Zj/",
        "https://www.instagram.com/accounts/login/",
        "https://www.instagram.com/p/",
    ],
)
def test_rejects_non_post_urls(url):
    with pytest.raises(ValueError):
        parse_post_url(url)
