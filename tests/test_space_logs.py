import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("space_logs", Path(__file__).resolve().parent.parent / "deploy" / "space_logs.py")
sl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sl)

FIELDS = "#Fields: date time x-edge-location sc-bytes c-ip cs-method cs(Host) cs-uri-stem sc-status cs(Referer) cs(User-Agent)"
PHONE = "Mozilla/5.0 (iPhone)"


def line(time, ip, path, status="200", ua=PHONE, date="2026-12-08"):
    return f"{date}\t{time}\tCPT50\t1000\t{ip}\tGET\tcdn.example\t{path}\t{status}\t-\t{ua}"


def log(*lines):
    return "\n".join(["#Version: 1.0", FIELDS, *lines])


def test_parse_reads_the_columns_named_in_the_files_own_header_and_skips_other_lines():
    recs = list(sl.parse(log(line("10:00:00", "1.2.3.4", "/albums/a/p1-aaaa/320.webp"), "short line", "")))
    assert len(recs) == 1 and recs[0]["cs-uri-stem"] == "/albums/a/p1-aaaa/320.webp" and recs[0]["c-ip"] == "1.2.3.4"
    assert list(sl.parse("no header here\tat all")) == []


def test_addresses_are_masked_to_the_first_three_parts():
    assert sl.mask_ip("196.21.45.77") == "196.21.45" and sl.mask_ip("2001:db8:85a3:8d3:1319::370") == "2001:db8:85a3"


def test_opens_count_viewer_jpegs_only_not_thumbnails_originals_or_failures():
    recs = sl.parse(log(
        line("10:00:00", "1.2.3.4", "/albums/a/p1-aaaa/a_p1.jpg"),
        line("10:00:01", "1.2.3.5", "/albums/a/p1-aaaa/a_p1.jpg"),
        line("10:00:02", "1.2.3.4", "/albums/a/p2-bbbb/a_p2.jpg", status="304"),
        line("10:00:03", "1.2.3.4", "/albums/a/p2-bbbb/a_p2.jpg", status="404"),
        line("10:00:04", "1.2.3.4", "/albums/a/p1-aaaa/original.jpg"),
        line("10:00:05", "1.2.3.4", "/albums/a/p1-aaaa/320.webp"),
        line("10:00:06", "1.2.3.4", "/static/css/site.css"),
        line("10:00:07", "1.2.3.4", "/albums/a/p1-aaaa/a_p1.jpg", ua="Googlebot/2.1")))
    opens, _ = sl.summarise(recs)
    assert opens == {("a", "a_p1.jpg"): 2, ("a", "a_p2.jpg"): 1}


def test_a_visit_is_one_masked_address_and_browser_and_counts_distinct_thumbnails():
    recs = list(sl.parse(log(
        *[line(f"10:00:{i:02d}", "5.6.7.8", f"/albums/a/p{i}-x/320.webp") for i in range(5)],
        line("10:00:09", "5.6.7.8", "/albums/a/p1-x/400.webp"),           # a second size of a photo already counted
        line("10:00:10", "5.6.7.99", "/albums/a/p5-x/320.webp"),          # the same /24 and browser: the same visit
        line("11:00:00", "5.6.7.8", "/albums/a/p0-x/320.webp"),           # an hour later: a new visit
        line("10:00:00", "9.9.9.9", "/albums/b/q0-x/320.webp", ua="Android"))))
    _, visits = sl.summarise(recs)
    assert sorted(visits["a"]) == [1, 6] and visits["b"] == [1]


def test_the_report_names_no_address_and_says_so_when_there_is_nothing():
    recs = list(sl.parse(log(line("10:00:00", "1.2.3.4", "/albums/a/p1-x/a_p1.jpg"), line("10:00:01", "1.2.3.4", "/albums/a/p1-x/320.webp"))))
    text = sl.report(*sl.summarise(recs), days=7, files=1, lines=2)
    assert "a_p1.jpg" in text and "1.2.3" not in text and "Last 7 days: 1 log files, 2 requests" in text
    assert sl.report(*sl.summarise([]), days=7, files=0, lines=0).count("none") == 2
