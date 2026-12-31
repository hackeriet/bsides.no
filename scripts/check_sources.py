#!/usr/bin/env python3
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parent.parent
NO_INDEX = ROOT / "index.html"
EN_INDEX = ROOT / "en" / "index.html"
TIMEOUT_SECONDS = 10
USER_AGENT = "bsides.no freshness checker (+https://bsides.no/)"
TODAY = date.today()
NEAR_FUTURE_DAYS = 183
FETCH_EXCEPTIONS = (subprocess.TimeoutExpired, RuntimeError)


@dataclass(frozen=True)
class ChapterCheck:
    slug: str
    title: str
    city_search: str
    local_url: str
    venue_url: str | None
    no_text: str
    en_text: str
    event_date_iso: str | None
    location_display: str | None
    local_clue_groups: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class FetchResponse:
    text: str
    status: str
    content_type: str
    size: str
    final_url: str


@dataclass(frozen=True)
class Finding:
    category: str
    source: str
    detail: str


CHAPTERS: tuple[ChapterCheck, ...] = (
    ChapterCheck(
        slug="oslo",
        title="BSides Oslo",
        city_search="Oslo",
        local_url="https://bsidesoslo.no/",
        venue_url=None,
        no_text="Neste arrangement ikke annonsert",
        en_text="Next event not announced",
        event_date_iso="2026-10-29",
        location_display="Vulkan Arena",
        local_clue_groups=(
            ("vulkan arena",),
            ("october 29th 2026", "october 29, 2026", "29. oktober 2026"),
        ),
    ),
    ChapterCheck(
        slug="kristiansand",
        title="BSides Kristiansand",
        city_search="Kristiansand",
        local_url="https://bsideskrs.no/",
        venue_url=None,
        no_text="Neste arrangement ikke annonsert",
        en_text="Next event not announced",
        event_date_iso="2026-06-05",
        location_display="Noroff",
        local_clue_groups=(
            ("05 june 2026", "5 june 2026", "2026-06-05", "05 juni 2026"),
            ("noroff university college kristiansand campus", "noroff", "location noroff"),
        ),
    ),
    ChapterCheck(
        slug="bergen",
        title="BSides Bergen",
        city_search="Bergen",
        local_url="https://bsidesbergen.no/",
        venue_url=None,
        no_text="Neste arrangement ikke annonsert",
        en_text="Next event not announced",
        event_date_iso="2026-05-12",
        location_display="Vestlandshuset",
        local_clue_groups=(
            ("vestlandshuset",),
            ("may 12, 2026", "12 may 2026", "12. mai 2026"),
        ),
    ),
    ChapterCheck(
        slug="stavanger",
        title="BSides Stavanger",
        city_search="Stavanger",
        local_url="https://bsides.org/contact/bsides-stavanger/",
        venue_url=None,
        no_text="Oppføring hos BSides Global",
        en_text="Listed by BSides Global",
        event_date_iso=None,
        location_display=None,
        local_clue_groups=(),
    ),
)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).casefold()


def squeeze_spaces(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def fetch_response(url: str) -> FetchResponse:
    marker = "\n__BSIDES_CURL_METADATA__"
    result = subprocess.run(
        [
            "curl",
            "--compressed",
            "--fail",
            "--location",
            "--max-time",
            str(TIMEOUT_SECONDS),
            "--silent",
            "--show-error",
            "--user-agent",
            USER_AGENT,
            "--write-out",
            marker + "%{json}",
            url,
        ],
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        timeout=TIMEOUT_SECONDS + 2,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or f"curl exited with status {result.returncode}"
        raise RuntimeError(detail)
    body, separator, raw_metadata = result.stdout.rpartition(marker)
    if not separator:
        raise RuntimeError("curl did not return response metadata")
    try:
        metadata = json.loads(raw_metadata)
        final_url = urlsplit(metadata.get("url_effective") or url)
        # Do not publish redirect query strings or credentials in issue reports.
        safe_url = urlunsplit((final_url.scheme, final_url.hostname or "", final_url.path, "", ""))
        return FetchResponse(
            text=body,
            status=str(metadata.get("http_code", "unknown")),
            content_type=str(metadata.get("content_type") or "unknown"),
            size=str(metadata.get("size_download", "unknown")),
            final_url=safe_url,
        )
    except (ValueError, TypeError, AttributeError) as exc:
        raise RuntimeError("curl returned invalid response metadata") from exc


def fetch_text(url: str) -> str:
    return fetch_response(url).text


def response_diagnostics(response: FetchResponse) -> str:
    title_match = re.search(r"<title\b[^>]*>(.*?)</title\s*>", response.text, re.IGNORECASE | re.DOTALL)
    title = normalize(html.unescape(re.sub(r"<[^>]*>", "", title_match.group(1)))) if title_match else "not found"
    # Bound and escape server-controlled text before including it in a GitHub issue.
    def safe(value: str, limit: int = 200) -> str:
        return re.sub(r"[\x00-\x1f\x7f`]", " ", value)[:limit]

    return (f"HTTP {safe(response.status)}, content type `{safe(response.content_type)}`, "
            f"downloaded bytes `{safe(response.size)}`, final URL `{safe(response.final_url)}`, "
            f"HTML title `{safe(title)}`")


def load_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def add_finding(findings: list[Finding], category: str, source: str, detail: str) -> None:
    findings.append(Finding(category=category, source=source, detail=detail))


def assert_contains(
    haystack: str,
    needle: str,
    findings: list[Finding],
    category: str,
    source: str,
) -> None:
    if needle not in haystack:
        add_finding(findings, category, source, f"Missing `{needle}`")


def assert_any_contains(
    haystack: str,
    needles: Iterable[str],
    findings: list[Finding],
    category: str,
    source: str,
) -> None:
    if not any(needle in haystack for needle in needles):
        joined = " | ".join(f"`{needle}`" for needle in needles)
        add_finding(findings, category, source, f"Missing any of {joined}")


def extract_json_ld(html: str) -> list[object]:
    matches = re.findall(
        r'<script[^>]+type="application/ld\+json"[^>]*>\s*(.*?)\s*</script>',
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    parsed: list[object] = []
    for raw in matches:
        try:
            parsed.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return parsed


def iter_events_from_json_ld(html: str) -> list[dict]:
    events: list[dict] = []
    for obj in extract_json_ld(html):
        if isinstance(obj, dict):
            if obj.get("@type") == "Event":
                events.append(obj)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict) and item.get("@type") == "Event":
                    events.append(item)
    return events


def parse_event_date(date_text: str | None) -> date | None:
    if not date_text:
        return None
    try:
        return datetime.fromisoformat(date_text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def is_near_future(chapter: ChapterCheck) -> bool:
    if not chapter.event_date_iso:
        return False
    event_day = parse_event_date(chapter.event_date_iso)
    if not event_day:
        return False
    delta = (event_day - TODAY).days
    return 0 <= delta <= NEAR_FUTURE_DAYS


def is_past_event(chapter: ChapterCheck) -> bool:
    if not chapter.event_date_iso:
        return False
    event_day = parse_event_date(chapter.event_date_iso)
    if not event_day:
        return False
    return event_day < TODAY


def search_results_url(chapter: ChapterCheck) -> str:
    return f"https://bsides.org/events/list/?tribe-bar-search={chapter.city_search}"


def extract_norway_chapter_names(chapters_html: str) -> set[str]:
    names = {
        match.strip()
        for match in re.findall(
            r'contact-list-card-last_name-value">([^<]+)</div>',
            chapters_html,
            flags=re.IGNORECASE,
        )
        if match.strip().startswith("BSides ")
    }
    return names


def check_local_pages(findings: list[Finding]) -> None:
    no_html = load_text(NO_INDEX)
    en_html = load_text(EN_INDEX)

    assert_contains(
        no_html,
        'src="assets-bsides-logo-original-mono.svg"',
        findings,
        "Local pages",
        "index.html",
    )
    assert_contains(
        en_html,
        'src="../assets-bsides-logo-original-mono.svg"',
        findings,
        "Local pages",
        "en/index.html",
    )
    assert_contains(no_html, '<a href="/en/">English</a>', findings, "Local pages", "index.html")
    assert_contains(en_html, '<a href="/">Norsk</a>', findings, "Local pages", "en/index.html")

    for chapter in CHAPTERS:
        assert_contains(
            no_html,
            f'<a class="chapter-link" data-city="{chapter.slug}" href="{chapter.local_url}">',
            findings,
            "Local pages",
            "index.html",
        )
        assert_contains(no_html, chapter.no_text, findings, "Local pages", f"index.html {chapter.title}")
        assert_contains(en_html, chapter.en_text, findings, "Local pages", f"en/index.html {chapter.title}")
        assert_contains(
            no_html,
            f'<a class="map-point map-point-{chapter.slug}" data-city="{chapter.slug}" href="{chapter.local_url}"',
            findings,
            "Local pages",
            f"index.html map {chapter.title}",
        )
        assert_contains(
            en_html,
            f'<a class="map-point map-point-{chapter.slug}" data-city="{chapter.slug}" href="{chapter.local_url}"',
            findings,
            "Local pages",
            f"en/index.html map {chapter.title}",
        )

    rules_url = "https://bsides.org/rules/"
    assert_contains(no_html, rules_url, findings, "Local pages", "index.html rules link")
    assert_contains(en_html, rules_url, findings, "Local pages", "en/index.html rules link")


def check_norway_chapters(findings: list[Finding]) -> None:
    url = "https://bsides.org/chapters/?cl_1=Norway&cl_2="
    try:
        html = fetch_text(url)
    except FETCH_EXCEPTIONS as exc:
        add_finding(findings, "Norway chapter listing", url, f"Fetch failed: {exc}")
        return

    found = extract_norway_chapter_names(html)
    expected = {chapter.title for chapter in CHAPTERS}

    missing = sorted(expected - found)
    extra = sorted(found - expected)

    for name in missing:
        add_finding(findings, "Norway chapter listing", url, f"Missing Norway chapter `{name}`")
    for name in extra:
        add_finding(findings, "Norway chapter listing", url, f"Unexpected Norway chapter `{name}`")


def check_rules_page(findings: list[Finding]) -> None:
    url = "https://bsides.org/rules/"
    try:
        rules_page = normalize(fetch_text(url))
    except FETCH_EXCEPTIONS as exc:
        add_finding(findings, "BSides Global rules", url, f"Fetch failed: {exc}")
        return

    assert_any_contains(
        rules_page,
        ("guidelines", "rules", "bsides"),
        findings,
        "BSides Global rules",
        url,
    )


def global_event_page_has_location_details(event_html: str, event_page: str) -> bool:
    return any(marker in event_page for marker in (" venue", "venue:", " directions"))


def compare_global_event_page(
    chapter: ChapterCheck,
    event_url: str,
    local_sources: str,
    findings: list[Finding],
) -> None:
    try:
        event_html = fetch_text(event_url)
    except FETCH_EXCEPTIONS as exc:
        add_finding(findings, "BSides Global event page", event_url, f"Fetch failed: {exc}")
        return

    event_page = normalize(event_html)
    compact_event_page = squeeze_spaces(event_html)
    compact_title = squeeze_spaces(chapter.title)

    if compact_title not in compact_event_page:
        add_finding(
            findings,
            "BSides Global event page",
            event_url,
            f"Missing chapter title `{chapter.title}`",
        )

    if chapter.event_date_iso:
        assert_contains(
            event_page,
            chapter.event_date_iso,
            findings,
            "BSides Global event page",
            event_url,
        )

    if chapter.location_display and global_event_page_has_location_details(event_html, event_page):
        local_has_location = chapter.location_display.casefold() in local_sources
        global_has_location = chapter.location_display.casefold() in event_page
        if local_has_location and not global_has_location:
            add_finding(
                findings,
                "BSides Global event page",
                event_url,
                f"Missing location clue `{chapter.location_display}` that exists on the local source",
            )


def check_local_and_global_event_state(chapter: ChapterCheck, findings: list[Finding]) -> None:
    try:
        response = fetch_response(chapter.local_url)
        local_html = response.text
    except FETCH_EXCEPTIONS as exc:
        add_finding(findings, "Local chapter site", chapter.local_url, f"Fetch failed: {exc}")
        return

    local_page = normalize(local_html)
    compact_local = squeeze_spaces(local_html)
    compact_title = squeeze_spaces(chapter.title)
    local_sources = local_page

    if chapter.venue_url:
        try:
            venue_html = fetch_text(chapter.venue_url)
        except FETCH_EXCEPTIONS as exc:
            add_finding(findings, "Local venue page", chapter.venue_url, f"Fetch failed: {exc}")
        else:
            local_sources = f"{local_sources} {normalize(venue_html)}"

    if compact_title not in compact_local:
        add_finding(
            findings,
            "Local chapter site",
            chapter.local_url,
            f"Missing chapter title `{chapter.title}`. Response: {response_diagnostics(response)}",
        )

    if not is_past_event(chapter):
        for group in chapter.local_clue_groups:
            assert_any_contains(
                local_page,
                group,
                findings,
                "Local chapter site",
                chapter.local_url,
            )

    if not is_near_future(chapter):
        return

    results_url = search_results_url(chapter)
    try:
        results_html = fetch_text(results_url)
    except FETCH_EXCEPTIONS as exc:
        add_finding(findings, "BSides Global event search", results_url, f"Fetch failed: {exc}")
        return

    events = iter_events_from_json_ld(results_html)
    if not events:
        add_finding(
            findings,
            "BSides Global event search",
            results_url,
            f"No BSides Global event found for near-future local event `{chapter.title}`",
        )
        return

    matching_event: dict | None = None
    for event in events:
        name = squeeze_spaces(str(event.get("name", "")))
        start_date = str(event.get("startDate", ""))
        if compact_title in name and chapter.event_date_iso and start_date.startswith(chapter.event_date_iso):
            matching_event = event
            break

    if matching_event is None:
        add_finding(
            findings,
            "BSides Global event search",
            results_url,
            f"No matching BSides Global event found for `{chapter.title}` on `{chapter.event_date_iso}`",
        )
        return

    event_url = matching_event.get("url")
    if isinstance(event_url, str) and event_url:
        compare_global_event_page(chapter, event_url, local_sources, findings)


def render_findings_markdown(findings: list[Finding]) -> str:
    grouped: dict[str, list[Finding]] = {}
    for finding in findings:
        grouped.setdefault(finding.category, []).append(finding)

    lines = [
        "# Freshness check failed",
        "",
        f"- Findings: `{len(findings)}`",
        f"- Categories: `{len(grouped)}`",
        "",
        "## Findings",
        "",
    ]

    for category in sorted(grouped):
        lines.append(f"### {category}")
        lines.append("")
        for finding in grouped[category]:
            lines.append(f"- Source: `{finding.source}`")
            lines.append(f"  Problem: {finding.detail}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    findings: list[Finding] = []
    check_local_pages(findings)
    check_norway_chapters(findings)
    check_rules_page(findings)

    for chapter in CHAPTERS:
        check_local_and_global_event_state(chapter, findings)

    if findings:
        print(render_findings_markdown(findings), end="")
        return 1

    print("Freshness check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
