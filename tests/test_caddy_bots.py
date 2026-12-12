"""The Caddy rules that turn away crawlers and scripts (deploy/bots.caddy). CI can't run Caddy, so these read
the patterns out of the file and check them against user-agents seen in the access log, and against browsers
and link previews that must keep working. The patterns use only syntax that Go's RE2 and Python agree on."""

import re
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
BOTS = (DEPLOY / "bots.caddy").read_text()


def pattern(name):
    """The header_regexp pattern on the line of the @unwanted_agent block that does (or doesn't) start with not."""
    block = BOTS.split("@unwanted_agent {", 1)[1].split("}", 1)[0]
    for line in block.strip().splitlines():
        line = line.strip()
        if line.startswith("not ") == (name == "allowed"):
            return re.compile(line.split("User-Agent ", 1)[1])
    raise AssertionError(name)


def turned_away(agent):
    return bool(pattern("blocked").search(agent)) and not pattern("allowed").search(agent)


@pytest.mark.parametrize("agent", [
    # From the access log, 29 Nov to 2 Dec 2026
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36 "
    "(compatible; meta-webindexer/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler))"),
    "meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler)",
    # Meta's crawler in its browser-like disguises, from the access log 29 Nov to 9 Dec 2026 (about 10,100 requests in all)
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36 Edg/145.0.0.0 "
     "(compatible; meta-webindexer/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler))"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:147.0) Gecko/20100101 Firefox/147.0 "
     "(compatible; meta-webindexer/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler))"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36 "
     "(compatible; meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler))"),
    "Mozilla/5.0 (compatible; CensysInspect/1.1; +https://about.censys.io/)",
    "python-httpx/0.28.1",
    "curl/8.6.0",
    "Mozilla/5.0",
    # Other well-known crawlers and tools
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2; +https://openai.com/gptbot)",
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ClaudeBot/1.0; +claudebot@anthropic.com)",
    "CCBot/2.0 (https://commoncrawl.org/faq/)",
    "Mozilla/5.0 (Linux; Android 5.0) AppleWebKit/537.36 (KHTML, like Gecko) Mobile Safari/537.36 (compatible; Bytespider)",
    "python-requests/2.32.3",
    "Wget/1.21.4",
    "Go-http-client/1.1",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/120.0.0.0 Safari/537.36",
])
def test_crawlers_and_scripts_are_turned_away(agent):
    assert turned_away(agent)


@pytest.mark.parametrize("agent", [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7 "
    "Mobile/15E148 Safari/604.1"),
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Mobile Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:134.0) Gecko/20100101 Firefox/134.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36 Edg/138.0.0.0",
    # Link previews
    "WhatsApp/2.24.6.77 A",
    "TelegramBot (like TwitterBot)",
    "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
    "facebookexternalhit/1.1 Facebot Twitterbot/1.0",  # iMessage
])
def test_browsers_and_link_previews_get_through(agent):
    assert not turned_away(agent)


def test_rules_run_before_anything_is_served():
    """abort sorts after handle in Caddy's default order, so the rules only work inside a route, ahead of the
    handle blocks."""
    caddyfile = (DEPLOY / "Caddyfile").read_text()
    route = caddyfile.split("route {", 1)[1]
    assert route.index("import bots.caddy") < route.index("handle")
    for matcher in ("@unwanted_agent", "@no_agent", "@probe"):
        assert f"abort {matcher}" in BOTS


def test_probe_paths_leave_the_site_alone():
    probes = BOTS.split("@probe path ", 1)[1].split("\n", 1)[0].split()
    for path in ("/.env*", "/.git*", "/wp-*", "*.php"):
        assert path in probes
    assert not any(p.startswith(("/static", "/.well-known", "/albums", "/photo", "/admin")) for p in probes)


def test_no_real_page_of_the_app_looks_like_a_probe(app):
    """The probe paths are dropped without an answer, so none of the app's own routes may match one (the app has grown since the rules were
    written: the sign-up form, the stats beacon, the activity screens). Each route is turned into an example address and tried against the globs."""
    from fnmatch import fnmatch
    probes = BOTS.split("@probe path ", 1)[1].split("\n", 1)[0].split()
    for rule in app.url_map.iter_rules():
        example = re.sub(r"<(?:int:)?[a-z_]+>", "1", rule.rule)
        hits = [p for p in probes if fnmatch(example, p)]
        assert not hits, f"{rule.rule} would be dropped by the probe pattern {hits}"
