from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

Y = "https://www.youtube.com/watch?v=ps000000001"
T = "https://www.tiktok.com/@fixture/video/1001"
G = "https://www.instagram.com/reel/ps0001/"
X = "https://example.org/video/1001"
M = "https://www.youtube.com/watch?v=ps000000002"
E = "https://www.tiktok.com/@fixture/video/1002"
J1, J2 = (UUID(f"10000000-0000-4000-8000-{n:012d}") for n in (1, 2))
U1, U2, U3 = (UUID(f"20000000-0000-4000-8000-{n:012d}") for n in (1, 2, 3))
OBSERVED = datetime(2026, 11, 7, 10, tzinfo=timezone.utc)
PUBLISHED = datetime(2025, 11, 5, 12, tzinfo=timezone.utc)
Y_INFO = dict(id="ps000000001", title="Учебное видео", uploader="fixture-y",
              timestamp=1762344000, webpage_url=Y, view_count=1200,
              like_count=0, comment_count=7)
T_INFO = dict(id="1001", title="Учебный TikTok", uploader="fixture-t",
              webpage_url=T, view_count=0, repost_count=4)
ERRORS = {
    M: ("MetricUnavailableError", "YouTube view count is unavailable"),
    E: ("ParsingError", f"Failed to parse TikTok video: {E}"),
}


def media(**overrides):
    return SimpleNamespace(**(dict(pk=3001, code="ps0001", caption_text="", user=None,
                                  taken_at=PUBLISHED, play_count=32, like_count=0,
                                  comment_count=2) | overrides))


def platform(url):
    if url in (T, E):
        return "tiktok"
    if url == G:
        return "instagram"
    return "youtube"


def request(url):
    return {"url": url, "platform": platform(url)}


def batch(*urls):
    return {"items": [request(url) for url in urls]}


def numbered(size):
    return batch(*(f"https://www.youtube.com/watch?v={n:011d}" for n in range(1, size + 1)))


def invalid_batches():
    return [
        (numbered(0), ("items",), "empty"),
        (numbered(501), ("items",), "oversize"),
        ({"items": [{"platform": "youtube"}]}, ("items", 0, "url"), "missing-url"),
        ({"items": [request(Y) | {"url": 42}]}, ("items", 0, "url"), "numeric-url"),
        ({"items": [{"url": Y}]}, ("items", 0, "platform"), "missing-platform"),
        ({"items": [request(Y) | {"platform": None}]}, ("items", 0, "platform"), "null"),
        ({"items": [request(Y) | {"platform": "vimeo"}]}, ("items", 0, "platform"), "enum"),
    ]


def expected(url, observed_at=OBSERVED, **overrides):
    # Explicit normalized values make this an oracle independent of the library stubs.
    variants = {
        "youtube": (url.split("=")[-1], "Учебное видео", "fixture-y", PUBLISHED,
                    (1200, 0, 7, None)),
        "tiktok": ("1001", "Учебный TikTok", "fixture-t", None, (0, None, None, 4)),
        "instagram": ("3001", None, None, PUBLISHED, (32, 0, 2, None)),
    }
    post_id, title, author, published, metrics = variants[platform(url)]
    return dict(platform=platform(url), input_url=url, canonical_url=url,
                platform_post_id=post_id, title=title, author=author,
                published_at=published, observed_at=observed_at,
                metrics=dict(zip(("views", "likes", "comments", "reposts"), metrics))) | overrides
