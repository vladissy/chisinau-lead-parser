from __future__ import annotations

import re
from urllib.parse import urlparse

# Domains that are social profiles, messengers, directories, or classifieds — NOT a standalone client website.
NON_WEBSITE_DOMAINS = {
    "facebook.com",
    "fb.com",
    "m.facebook.com",
    "instagram.com",
    "instagr.am",
    "t.me",
    "telegram.me",
    "telegram.org",
    "tiktok.com",
    "vm.tiktok.com",
    "youtube.com",
    "youtu.be",
    "vk.com",
    "ok.ru",
    "odnoklassniki.ru",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "wa.me",
    "api.whatsapp.com",
    "whatsapp.com",
    "viber.com",
    "invite.viber.com",
    "999.md",
    "point.md",
    "yellowpages.md",
    "data2b.md",
    "idno.md",
    "kompass.com",
    "md.kompass.com",
    "google.com",
    "maps.google.com",
    "goo.gl",
    "maps.app.goo.gl",
    "2gis.md",
    "2gis.com",
    "booking.com",
    "tripadvisor.com",
    "linktr.ee",
    "taplink.cc",
    "mssg.me",
    "hipolink.me",
    "beacons.ai",
    "biolink.website",
}

SOCIAL_DOMAINS = {
    "facebook.com",
    "fb.com",
    "m.facebook.com",
    "instagram.com",
    "instagr.am",
    "t.me",
    "telegram.me",
    "tiktok.com",
    "youtube.com",
    "vk.com",
    "ok.ru",
    "linkedin.com",
    "wa.me",
    "viber.com",
    "linktr.ee",
    "taplink.cc",
}

URL_REGEX = re.compile(
    r"(?:https?://)?(?:www\.)?[a-zA-Z0-9][a-zA-Z0-9\-]{1,61}\.[a-zA-Z]{2,12}(?:/[^\s,;)<>\"']*)?"
)

COMPANY_MARKERS = re.compile(
    r"\b(s\.?r\.?l\.?|s\.?a\.?|î\.?i\.?|i\.?i\.?|î\.?m\.?|f\.?p\.?c\.?|o\.?o\.?o\.?|ооо|срл|ип|компания|companie|firm[aă]|grup|group|centru|clinic[aă]|salon|studio|service|auto)\b",
    re.IGNORECASE,
)

CHISINAU_MARKERS = re.compile(
    r"(chi[șs]in[ăa]u|кишин[её]в|buiucani|буюкан|botanica|ботаник|centru|центр|r[îi][șs]cani|рышкан|ciocana|чокан|telecentru|телецентр|sculeni|скулян|po[șs]ta veche|старая почта|durle[șs]ti|дурлешт|codru|кодру|st[ăa]uceni|стэучен|s[îi]ngera|сынджер|cricova|криков|md-20\d{2})",
    re.IGNORECASE,
)


def normalize_url(raw: str) -> str:
    url = (raw or "").strip().strip(".,;()[]<>\"'")
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def extract_domain(url: str) -> str:
    norm = normalize_url(url)
    if not norm:
        return ""
    try:
        host = (urlparse(norm).hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def _domain_matches(host: str, domain_set: set[str]) -> bool:
    if not host:
        return False
    if host in domain_set:
        return True
    parts = host.split(".")
    if len(parts) >= 2 and ".".join(parts[-2:]) in domain_set:
        return True
    return False


def classify_urls(
    urls: list[str], ignore_social_as_website: bool = True
) -> tuple[str, list[str]]:
    """Return (primary_website, social_links) from a list of raw URLs."""
    primary_website = ""
    socials: list[str] = []
    seen_socials: set[str] = set()

    for raw in urls:
        norm = normalize_url(raw)
        host = extract_domain(norm)
        if not host or "." not in host:
            continue
        # Ignore email domains accidentally caught
        if "@" in raw:
            continue

        if _domain_matches(host, SOCIAL_DOMAINS):
            if norm not in seen_socials:
                seen_socials.add(norm)
                socials.append(norm)
            if not ignore_social_as_website and not primary_website:
                primary_website = norm
            continue

        if _domain_matches(host, NON_WEBSITE_DOMAINS):
            continue

        if not primary_website:
            primary_website = norm

    return primary_website, socials


def extract_urls_from_text(text: str) -> list[str]:
    if not text:
        return []
    found = URL_REGEX.findall(text)
    cleaned: list[str] = []
    for item in found:
        low = item.lower()
        # Skip common false positives like 10.00 or file extensions
        if re.match(r"^\d+\.\d+", low):
            continue
        if low.endswith((".jpg", ".jpeg", ".png", ".webp", ".pdf", ".mp4")):
            continue
        cleaned.append(item)
    return cleaned


def looks_like_company(name: str, legal_name: str = "", idno: str = "") -> bool:
    if idno or legal_name:
        return True
    return bool(COMPANY_MARKERS.search(name or ""))


def is_in_chisinau(address: str, text_fallback: str = "") -> bool:
    combined = f"{address} {text_fallback}".strip()
    if not combined:
        return True  # Assume Chisinau when source query was explicitly scoped to Chisinau
    return bool(CHISINAU_MARKERS.search(combined))


def normalize_phone(phone: str) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D+", "", phone)
    if len(digits) == 9 and digits.startswith("0"):
        return "+373" + digits[1:]
    if len(digits) == 8:
        return "+373" + digits
    if len(digits) == 11 and digits.startswith("373"):
        return "+" + digits
    return phone.strip()
