"""
main.py - runs the whole pipeline for ONE article. Read it top to bottom: it is the story of a run.

    python main.py                              the program picks the topic
    python main.py --title "..." --keyword "..."   you pick the topic
    python main.py --dry-run                    do everything but do not touch WordPress

Every run creates a folder output/<time>/ with the article, the reviews and the images.
"""
import argparse
import json
import sys
import time

import agents
import config
import images
import llm
import prompts
import wordpress

log = config.log


# ------------------------------------------------------------------ small helpers
def step(number, text):
    log.info("========== STEP %d/6: %s ==========", number, text)


class Output:
    """The output/<time>/ folder of this run."""

    def __init__(self):
        self.folder = config.ROOT / "output" / time.strftime("%Y%m%d-%H%M%S")
        self.folder.mkdir(parents=True, exist_ok=True)
        log.info("Everything of this run is saved in: %s", self.folder)

    def save(self, name, content):
        path = self.folder / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        elif isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        else:
            path.write_text(json.dumps(
                content, ensure_ascii=False, indent=2), encoding="utf-8")
        return path


# ------------------------------------------------------------------ STEP 2
def choose_topic(args, site_content):
    """Returns (topic, analysis). Either the topic you gave, or the best new topic the agents find."""
    existing_titles = [c["title"] for c in site_content if c["type"] == "posts"]

    if args.title:                                    # you chose the title yourself
        topic = {"title": args.title, "keyword": args.keyword or args.title}
        if agents.is_duplicate(topic["title"], existing_titles):
            log.warning(
                "A very similar article already exists on the site. Continuing because you chose this title.")
        analysis = agents.analyze_topic(topic)
        # you asked for an article, so write an article
        if analysis["type"] == "service":
            analysis["type"] = "article"
        return topic, analysis

    log.info("Agent 1 (topic finder) is looking for topics...")
    for topic in agents.find_topics(existing_titles):
        if agents.is_duplicate(topic["title"], existing_titles):
            log.info("Skipped, too similar to an existing article: %s",
                     topic["title"])
            continue
        analysis = agents.analyze_topic(topic)        # Agent 2
        if analysis["type"] == "service":
            with open(config.ROOT / "service_ideas.md", "a", encoding="utf-8") as f:
                f.write(f"## {topic['title']}\n{analysis['service_idea']}\n\n")
            log.info(
                "This topic is a new-service idea, saved to service_ideas.md. Trying the next topic.")
            continue
        return topic, analysis
    raise RuntimeError(
        "No new topic was found. Run again, or choose one with --title.")


# ------------------------------------------------------------------ STEP 4
def write_and_review(topic, analysis, links, site_content, out):
    """Writer -> clean -> reviewer. If the article is rejected, the writer gets the criticism inside the
    same conversation (so it sees its own previous article) and rewrites it, up to MAX_REWRITES times.
    Returns (article, review)."""
    messages = agents.start_writer_conversation(topic, analysis, links)
    previous_problems = None

    for version in range(1, config.MAX_REWRITES + 2):
        log.info("Agent 3 (writer) is writing version %d...", version)
        article = agents.write_article(messages, topic["keyword"])

        fixes = agents.clean_article(article, site_content)
        
        if fixes:
            log.info("Automatic fixes: %s", " | ".join(fixes))
        out.save(f"article_v{version}.html", article["html"])

        log.info("Agent 4 (reviewer) is checking version %d...", version)
        review = agents.review_article(article, previous_problems)
        out.save(f"review_v{version}.json", review)
        if review["approved"]:
            return article, review

        log.info("Version %d was rejected. Problems: %s",
                 version, review["problems"])
        if version > config.MAX_REWRITES:
            break
        previous_problems = review["problems"]
        messages.append({"role": "user", "content": prompts.REWRITE_TASK.format(
            problems="\n".join(f"- {p}" for p in review["problems"]))})

    log.warning("The article was not approved after %d versions. It will be saved as a DRAFT for you to edit.",
                config.MAX_REWRITES + 1)
    return article, review


# ------------------------------------------------------------------ the whole run
def run(args):
    out = Output()

    step(1, "Read the existing posts and pages from WordPress")
    try:
        site_content = wordpress.get_site_content()
        log.info("Found %d posts/pages", len(site_content))
    except wordpress.WordPressError as e:
        if not args.dry_run:
            raise
        log.warning(
            "Could not read WordPress (dry run, continuing without it): %s", e)
        site_content = []

    step(2, "Choose the topic")
    topic, analysis = choose_topic(args, site_content)
    out.save("topic.json", {"topic": topic, "analysis": analysis})
    log.info("Topic: %s | keyword: %s | type: %s",
             topic["title"], topic["keyword"], analysis["type"])

    step(3, "Pick the internal links the writer may use")
    links = agents.pick_internal_links(topic, site_content)
    for link in links:
        log.info("  may link to: %s", link["title"])
    if not links:
        log.info("  no related page found, the article will have no internal link")

    step(4, "Write the article and review it")
    article, review = write_and_review(topic, analysis, links, site_content, out)
    out.save("article.json", article)

    step(5, "Create the images")
    # created = agents.create_images(article, out.save)
    created = agents.create_images(article, out.save)

    step(6, "Publish to WordPress" if not args.dry_run else "Dry run: build the final page without WordPress")
    html, featured_id = article["html"], None

    for number, image in enumerate(created, 1):
        filename = f"{article['slug']}-{number}.{image['mime'].split('/')[-1].replace('jpeg', 'jpg')}"
        if args.dry_run:
            src = out.save(f"final_{filename}", image["data"]).name
        else:
            media_id, src = wordpress.upload_image( image["data"], filename, image["mime"], image["alt"])
            featured_id = featured_id or media_id
        figure = f'<figure class="wp-block-image"><img src="{src}" alt="{image["alt"]}"/></figure>'
        html = html.replace(f"[[IMAGE_{number}]]", figure)
    out.save("final.html", html)

    if args.dry_run:
        log.info("Dry run finished. Open %s in your browser to see the article.",
                 out.folder / "final.html")
        return

    # An article the reviewer did not approve is never published directly, even if WP_POST_STATUS=publish.
    status = config.WP_POST_STATUS if review["approved"] else "draft"
    post = wordpress.create_post(article, html, featured_id, status)
    log.info("DONE. Post created (%s): %s", post["status"], post["link"])


def main():
    parser = argparse.ArgumentParser(
        description="Write one article and save it to WordPress.")
    parser.add_argument(
        "--title", help="article title (skips topic discovery)")
    parser.add_argument("--keyword", help="focus keyword (default: the title)")
    parser.add_argument("--dry-run", action="store_true",
                        help="do not change anything in WordPress")
    args = parser.parse_args()

    config.setup_logging()
    try:
        run(args)
    except (llm.LLMError, wordpress.WordPressError, images.ImageError, RuntimeError) as e:
        # a known problem: one clear sentence
        log.error("STOPPED: %s", e)
        return 1
    except Exception as e:                             # a bug: the full traceback goes to logs/app.log
        log.error("UNEXPECTED ERROR: %s: %s (details in logs/app.log)",
                  type(e).__name__, e)
        log.debug("traceback", exc_info=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
