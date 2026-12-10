"""The card a pasted link shows in WhatsApp, Telegram and the like: Open Graph tags in the head (app/templates/base.html)."""
import re

import pytest
from fakes import FakeClient

from app import db
from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    conn = db.connect(app.config["DATABASE"])
    conn.execute("INSERT INTO albums (slug, title) VALUES ('oweek', 'O-Week')")
    conn.execute("INSERT INTO albums (slug, title) VALUES ('empty', 'Empty')")
    for i, name in enumerate(["first.jpg", None, "third.jpg"]):
        conn.execute(
            """INSERT INTO photos (album_id, base_key, width, height, caption, placeholder, original_ext, variants, viewer_name, sort_order)
               VALUES (1, ?, 1200, 800, ?, 'x', 'jpg', '400,800,1600', ?, ?)""", (f"albums/oweek/k{i}", f"Caption {i}" if i == 2 else None, name, i + 1))
    conn.commit()
    conn.close()
    return app


def tags(html):
    """{property: content} of the og: and twitter: tags in the head."""
    head = html.split("</head>", 1)[0]
    return dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[a-z_:]+)" content="([^"]*)"', head))


def test_the_front_page_shows_the_site_name_the_o_week_line_and_the_hero_as_a_jpeg(site, client):
    t = tags(client.get("/").text)
    assert t["og:title"] == "UCT Ballroom and Latin Dancing Society" and t["og:description"] == "Join us at O-Week!"
    assert t["og:image"].startswith("http://localhost/static/img/og-home.jpg?v=")  # an absolute address: previews cannot follow relative ones
    assert t["og:url"] == "http://localhost/" and t["og:site_name"] == "UCT Ballroom and Latin Dancing Society"
    assert t["og:type"] == "website" and t["twitter:card"] == "summary_large_image"


def test_the_address_follows_the_proxy_so_a_link_to_the_live_site_says_https(site, client):
    t = tags(client.get("/", headers={"X-Forwarded-Proto": "https", "Host": "www.uctballroom.co.za"}).text)
    assert t["og:url"] == "https://www.uctballroom.co.za/" and t["og:image"].startswith("https://www.uctballroom.co.za/static/img/og-home.jpg")


def test_the_preview_picture_is_a_real_small_jpeg_in_the_right_shape():
    from pathlib import Path

    from PIL import Image
    path = Path("app/static/img/og-home.jpg")
    assert path.stat().st_size < 300_000  # WhatsApp skips big preview pictures
    with Image.open(path) as im:
        assert im.format == "JPEG" and im.width >= 600 and 1.7 < im.width / im.height < 2.0


def test_an_album_shows_its_title_and_its_chosen_cover_as_a_jpeg(site, client):
    conn = db.connect(site.config["DATABASE"])
    conn.execute("UPDATE albums SET cover_photo_id = 3 WHERE id = 1")
    conn.commit()
    conn.close()
    t = tags(client.get("/albums/oweek").text)
    assert t["og:title"] == "O-Week · UCT Ballroom"
    assert t["og:image"] == "https://cdn.example/albums/oweek/k2/third.jpg"  # the viewer JPEG of the cover photo
    assert t["og:url"] == "http://localhost/albums/oweek"


def test_an_album_without_a_chosen_cover_uses_its_first_photo(site, client):
    t = tags(client.get("/albums/oweek").text)
    assert t["og:image"] == "https://cdn.example/albums/oweek/k0/first.jpg"


def test_a_photo_without_a_viewer_jpeg_falls_back_to_its_large_webp(site, client):
    conn = db.connect(site.config["DATABASE"])
    conn.execute("UPDATE albums SET cover_photo_id = 2 WHERE id = 1")  # the photo with no viewer JPEG yet
    conn.commit()
    conn.close()
    assert tags(client.get("/albums/oweek").text)["og:image"] == "https://cdn.example/albums/oweek/k1/1600.webp"


def test_an_album_with_no_photos_still_gets_a_card_with_the_site_picture(site, client):
    t = tags(client.get("/albums/empty").text)
    assert t["og:title"] == "Empty · UCT Ballroom" and "/static/img/og-home.jpg" in t["og:image"]


def test_a_photo_page_uses_its_caption_and_its_own_picture_with_no_duplicate_tags(site, client):
    html = client.get("/photo/3").text
    t = tags(html)
    assert t["og:title"] == "Caption 2" and t["og:image"] == "https://cdn.example/albums/oweek/k2/third.jpg"
    assert html.split("</head>", 1)[0].count('property="og:title"') == 1  # the page's own tags replaced the defaults, not added to them
    assert tags(client.get("/photo/1").text)["og:title"] == "Photo from O-Week"


def test_quotes_in_a_title_cannot_break_out_of_the_tag(site, client):
    conn = db.connect(site.config["DATABASE"])
    conn.execute("UPDATE albums SET title = 'Say \"hello\" <b>' WHERE id = 1")
    conn.commit()
    conn.close()
    head = client.get("/albums/oweek").text.split("</head>", 1)[0]
    assert 'content="Say &#34;hello&#34; &lt;b&gt; · UCT Ballroom"' in head
