from urllib.parse import urlparse

from app.core.enums import Platform


PLATFORM_HOSTS: dict[str, Platform] = {
    "youtube.com": Platform.YOUTUBE,
    "youtu.be": Platform.YOUTUBE,
    "instagram.com": Platform.INSTAGRAM,
    "tiktok.com": Platform.TIKTOK,
    "vk.com": Platform.VK,
    "ok.ru": Platform.OK,
}


def detect_platform(url: str) -> Platform | None:
    hostname = urlparse(url).hostname

    if hostname is None:
        return None

    hostname = hostname.lower()

    if hostname.startswith("www."):
        hostname = hostname[4:]

    for domain, platform in PLATFORM_HOSTS.items():
        if hostname == domain or hostname.endswith(f".{domain}"):
            return platform

    return None
