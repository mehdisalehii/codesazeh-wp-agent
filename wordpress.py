"""
wordpress.py - talks to WordPress through its REST API (/wp-json/wp/v2).

Functions:
  get_site_content()  all posts and pages (for duplicate detection and internal links)
  upload_image()      upload one image to the media library
  create_post()       create the article with its Yoast SEO fields
"""
import html

import requests

import config

log = config.log
API = f"{config.WP_URL}/wp-json/wp/v2"

session = requests.Session()
session.auth = (config.WP_USER, config.WP_APP_PASSWORD)
# Some hosts and Cloudflare block the default python user agent.
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; CodesazehBot/1.0)"


class WordPressError(Exception):
    pass


def _call(method, path, **kwargs):
    url = f"{API}/{path}"
    try:
        response = session.request(
            method, url, timeout=kwargs.pop("timeout", 90), **kwargs)
    except requests.RequestException as e:
        raise WordPressError(
            f"Cannot reach {url}. Check WP_URL and your network. ({e})") from e
    if response.status_code in (401, 403):
        raise WordPressError(f"WordPress refused the login (HTTP {response.status_code}). "
                             f"Check WP_USER and WP_APP_PASSWORD, and that the user may edit posts.")
    if not response.ok:
        log.debug("WordPress answer: %s", response.text[:600])
        raise WordPressError(
            f"{method} {path} failed with HTTP {response.status_code}: {response.text[:200]}")
    return response


def whoami():
    return _call("GET", "users/me", params={"context": "edit"}).json()


def _get_all(kind, statuses):
    """Read every item of 'posts' or 'pages' (the API returns 100 per page)."""
    items, page, total_pages = [], 1, 1
    while page <= total_pages:
        response = _call("GET", kind, params={"per_page": 100, "page": page, "status": statuses,
                                              "_fields": "id,title,link,status"})
        total_pages = int(response.headers.get("X-WP-TotalPages", 1))
        for item in response.json():
            items.append({"id": item["id"], "title": html.unescape(item["title"]["rendered"]),
                          "url": item["link"], "status": item["status"], "type": kind})
        page += 1
    return items


def get_site_content():
    """All posts (including drafts) and published pages: [{id, title, url, status, type}]."""
    return _get_all("posts", "publish,draft,pending,future") + _get_all("pages", "publish")


def upload_image(data, filename, mime, alt):
    """Upload an image and return its (media id, public url)."""
    response = _call("POST", "media", data=data, timeout=180, headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Content-Type": mime})
    media = response.json()
    _call("POST", f"media/{media['id']}", json={"alt_text": alt, "title": alt})
    return media["id"], media["source_url"]


def _category_id(name):
    for category in _call("GET", "categories", params={"search": name, "per_page": 50}).json():
        if html.unescape(category["name"]) == name:
            return category["id"]
    return _call("POST", "categories", json={"name": name}).json()["id"]


def create_post(article, content_html, featured_media=None, status="draft"):
    """Create the post. The Yoast fields need wp-plugin/codesazeh-yoast-meta.php on the site."""
    payload = {
        "title": article["title"], "slug": article["slug"], "content": content_html,
        "excerpt": article["meta_description"], "status": status,
        "categories": [_category_id(config.WP_CATEGORY)],
        "meta": {"_yoast_wpseo_title": article["seo_title"],
                 "_yoast_wpseo_metadesc": article["meta_description"],
                 "_yoast_wpseo_focuskw": article["keyword"],
                 "cs_faq": article['faqs']
                 },
    }
    if featured_media:
        payload["featured_media"] = featured_media

    # log.info("post created data payload: %s", payload)
    return _call("POST", "posts", json=payload, timeout=120).json()


def get_post_meta(post_id):
    return _call("GET", f"posts/{post_id}", params={"context": "edit"}).json().get("meta", {}) or {}


def delete_post(post_id):
    _call("DELETE", f"posts/{post_id}", params={"force": "true"})
