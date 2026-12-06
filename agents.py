"""
agents.py - the agents. Every agent is one plain function:
build the prompt -> call the model (llm.py) -> return normal Python data.

  1. find_topics()         topic finder
  2. analyze_topic()       analyzer (article / solution / new service)
  3. write_article()       writer (works inside a conversation, so it can be told what to fix)
  4. review_article()      reviewer
  5. create_images()       image creator (images.py) + 6. image reviewer
Below them are small helpers that do not need a model (text matching, cleaning, checks).
"""
import json
import re
from urllib.parse import urljoin, urlsplit

import config
import images
import llm
import prompts
import html as html_lib 
import time

log = config.log


# =====================================================================
# Helpers: text matching (used for duplicate topics and internal links)
# =====================================================================
STOP_WORDS = set("از در به با برای که را این آن و یا تا چگونه چرا چیست آموزش راهنمای کامل vs".split())


def normalize(text):
    return text.replace("ي", "ی").replace("ك", "ک").lower()


def words_of(text):
    return {w for w in re.findall(r"\w+", normalize(text)) if w not in STOP_WORDS and len(w) > 1}


def similarity(a, b):
    """0..1: how many meaningful words two titles share."""
    wa, wb = words_of(a), words_of(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def is_duplicate(title, existing_titles):
    return any(similarity(title, t) >= 0.6 for t in existing_titles)


def keyword_in(text, keyword):
    """True if the text has the keyword, or all of its main words (so 'A vs B' matches 'A و B')."""
    text, keyword = normalize(text), normalize(keyword)
    if keyword in text:
        return True
    parts = words_of(keyword)
    return bool(parts) and all(p in text for p in parts)


def count_words(html):
    return len(re.sub(r"<[^>]+>", " ", html).split())


# =====================================================================
# Agent 1: topic finder
# =====================================================================
def find_topics(existing_titles):
    """Ask the model for topic ideas. Returns a list of dicts sorted by score, best first."""
    existing = "\n".join(f"- {t}" for t in existing_titles[-150:]) or "(هنوز مقاله‌ای نیست)"
    messages = [{"role": "system", "content": prompts.TOPIC_FINDER_SYSTEM},
                {"role": "user", "content": prompts.TOPIC_FINDER_TASK.format(existing=existing)}]
    data = llm.ask_json("topic_finder", messages)

    topics = []
    for item in data.get("topics", []):
        if item.get("title") and item.get("keyword"):
            try:
                score = float(item.get("score", 5))
            except (TypeError, ValueError):
                score = 5.0
            topics.append({"title": item["title"].strip(), "keyword": item["keyword"].strip(),
                           "score": score, "reason": item.get("reason", "")})
    topics.sort(key=lambda t: -t["score"])
    log.info("Topic finder suggested %d topics", len(topics))
    return topics


# =====================================================================
# Agent 2: analyzer
# =====================================================================
def analyze_topic(topic):
    """Decide the type (article / solution / service) and write a short brief for the writer."""
    messages = [{"role": "system", "content": prompts.ANALYZER_SYSTEM},
                {"role": "user", "content": prompts.ANALYZER_TASK.format(**topic)}]
    data = llm.ask_json("analyzer", messages)
    kind = data.get("type", "article")
    analysis = {"type": kind if kind in ("article", "solution", "service") else "article",
                "reason": data.get("reason", ""), "brief": data.get("brief", ""),
                "cta": data.get("cta", ""), "service_idea": data.get("service_idea", "")}
    log.info("Analyzer: '%s' is a '%s' (%s)", topic["title"], analysis["type"], analysis["reason"][:100])
    return analysis


# =====================================================================
# Internal links
# =====================================================================
def pick_internal_links(topic, site_content, limit=3):
    published = [
        {"title": item["title"], "url": item["url"]}
        for item in site_content
        if item.get("status") == "publish"
        and item.get("url")
    ]
    messages = [
        {
            "role": "system",
            "content": prompts.CHOSE_INTERNAL_LINKS_SYSTEM.format(limit=limit)
        },
        {
            "role": "user",
            "content": prompts.CHOSE_INTERNAL_LINKS_TASK.format(
                title=topic["title"],
                keyword=topic["keyword"],
                links=json.dumps(published, ensure_ascii=False)
            )
        }
    ]

    data = llm.ask_json("link_picker", messages)
   # فقط لینک‌هایی پذیرفته می‌شوند که واقعاً در فهرست وردپرس وجود دارند
    allowed = {item["url"]: item for item in published}

    selected = []
    used_urls = set()

    for item in data.get("links", []):
        url = item.get("url")

        if url in allowed and url not in used_urls:
            selected.append(allowed[url])
            used_urls.add(url)

        if len(selected) >= limit:
            break

    if not selected:
        contact = next(
            (item for item in published if "تماس" in item["title"]),
            None
        )

        pricing = next(
            (
                item for item in published
                if "هزینه" in item["title"] or "تعرفه" in item["title"]
            ),
            None
        )

        if contact:
            selected.append(contact)

        # صفحه تعرفه برای موضوعات مرتبط با خدمات طراحی و توسعه سایت
        topic_text = f"{topic['title']} {topic['keyword']}".lower()

        pricing_keywords = [
            "طراحی سایت", "وردپرس", "laravel", "لاراول",
            "next.js", "فروشگاه", "توسعه وب",
            "هزینه", "قیمت", "تعرفه"
        ]

        if pricing and any(word in topic_text for word in pricing_keywords):
            if pricing["url"] not in used_urls:
                selected.append(pricing)

        selected = selected[:limit]

    return selected
       
    """The published posts/pages most related to the topic. Weakly related pages are not suggested."""
    query = f"{topic['title']} {topic['keyword']}"
    published = [c for c in site_content if c["status"] == "publish"]
    scored = sorted(((similarity(query, c["title"]), c) for c in published), key=lambda x: -x[0])
    return [c for score, c in scored[:limit] if score >= 0.15]


def _normalize_url(url):
    parts = urlsplit(url)
    return parts.netloc.lower() + parts.path.rstrip("/")


def clean_links(html, site_content):
    """Keep only real internal links and (rarely) the home page of a trusted official site.
    Every other link is replaced by its plain text. Returns (new html, list of removed urls)."""
    allowed = {_normalize_url(c["url"]) for c in site_content if c["status"] == "publish"}
    removed, external_used = [], 0

    def check(match):
        nonlocal external_used
        href, text = match.group(1), match.group(2)
        parts = urlsplit(urljoin(config.WP_URL + "/", href))
        is_internal = _normalize_url(parts.geturl()) in allowed
        is_trusted_home = (parts.netloc.lower().removeprefix("www.") in config.TRUSTED_SITES
                           and parts.path in ("", "/") and external_used < config.MAX_EXTERNAL_LINKS)
        if href.startswith("#") or is_internal:
            return match.group(0)
        if is_trusted_home:
            external_used += 1
            return match.group(0)
        removed.append(href)
        return text

    anchor = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"']*)[\"'][^>]*>(.*?)</a>", re.S | re.I)
    return anchor.sub(check, html), removed


# =====================================================================
# Agent 3: writer
# =====================================================================
def start_writer_conversation(topic, analysis, links):
    """The first messages for the writer. This list grows during the run: the writer's answers and
    the reviewer's criticism are appended to it, so the writer always sees the whole history."""
    link_lines = "\n".join(f"- {l['title']}: {l['url']}" for l in links) or "(هیچ لینک مرتبطی نیست؛ لینک نگذار)"
    task = prompts.WRITER_TASK.format(title=topic["title"], keyword=topic["keyword"], kind=analysis["type"],
                                      brief=analysis["brief"], cta=analysis["cta"], links=link_lines)
    return [{"role": "system", "content": prompts.WRITER_SYSTEM.format(min_words=config.MIN_WORDS)}, {"role": "user", "content": task}]


def write_article(messages, keyword):
    """Ask the writer (using the conversation so far) and return the parsed article.
    The writer's answer is appended to `messages`. A wrongly formatted answer is sent back once."""
    for attempt in (1, 2):
        raw = chat_patient("writer", messages)
        messages.append({"role": "assistant", "content": raw})
        try:
            return parse_article(raw, keyword)
        except ValueError as e:
            log.warning("Writer used the wrong format (attempt %d of 2): %s", attempt, e)
            messages.append({"role": "user", "content": prompts.FORMAT_FIX_TASK.format(error=e)})
    raise llm.LLMError("The writer did not follow the answer format twice. Try a stronger model for the writer.")


def parse_article(raw, keyword):
    """Turn the writer's text (7 header lines, then ---, then HTML) into a dict."""
    parts = re.split(r"^\s*-{3,}\s*$", raw, maxsplit=1, flags=re.M)
    if len(parts) != 2:
        raise ValueError("there is no line containing only --- between the header lines and the HTML")
    header, html = parts

    faq_match = re.search(
        r"(?ims)^\s*FAQS\s*=\s*\n?(.*)\s*$",
        html
    )
    if not faq_match:
        raise ValueError("The FAQS section is missing")
    faqs = faq_match.group(1).strip()

    html = html[:faq_match.start()].strip() 

    html = re.sub(r"^\s*```(?:html)?|```\s*$", "", html.strip()).strip()

    fields, image_specs = {}, []
    for line in header.splitlines():
        match = re.match(r"^[\s*`#>-]*(TITLE|SEO_TITLE|META_DESCRIPTION|SLUG|IMAGE_\d)\s*:\s*(.+?)[\s*`]*$", line)
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip()
        if name.startswith("IMAGE_"):
            prompt, _, alt = value.partition("|")
            image_specs.append({"prompt": prompt.strip(), "alt": alt.strip()})
        else:
            fields[name] = value

    for name in ("TITLE", "SEO_TITLE", "META_DESCRIPTION", "SLUG"):
        if not fields.get(name):
            raise ValueError(f"the {name} line is missing")
    if len(image_specs) < config.IMAGE_COUNT:
        raise ValueError(f"I need {config.IMAGE_COUNT} IMAGE lines (IMAGE_1 to IMAGE_{config.IMAGE_COUNT})")
    if len(html) < 500:
        raise ValueError("the HTML article is missing or far too short")

    slug = re.sub(r"[^a-z0-9-]+", "-", fields["SLUG"].lower()).strip("-") or "article"
    for spec in image_specs:
        spec["alt"] = spec["alt"] or fields["TITLE"]
    return {"title": fields["TITLE"], "seo_title": fields["SEO_TITLE"], "meta_description": fields["META_DESCRIPTION"],
            "slug": slug, "keyword": keyword, "html": html, "images": image_specs, "faqs": faqs}


# =====================================================================
# Cleaning and automatic checks (no model, no tokens)
# =====================================================================
def cut_at_word(text, limit):
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ،,.:;-–—")

CODE_BLOCK = re.compile(r"<pre\b[^>]*>\s*<code\b([^>]*)>(.*?)</code>\s*</pre>", re.S | re.I)
LANGUAGE_ALIASES = {"js": "javascript", "sh": "bash", "shell": "bash", "html": "markup", "xml": "markup",
                    "py": "python", "yml": "yaml", "text": "plaintext", "txt": "plaintext"}


def guess_language(code):
    first = code.strip()[:200]
    if first.startswith("<?php") or "$this->" in code or re.search(r"\$\w+\s*=", code):
        return "php"
    if re.match(r"^(\$ |composer |npm |npx |git |php artisan|pip |cd |sudo |mkdir )", first):
        return "bash"
    if re.search(r"^\s*(def |import |from \w+ import|print\()", code, re.M):
        return "python"
    if re.search(r"\b(const|let|function)\b|=>", code):
        return "javascript"
    if re.search(r"^\s*(SELECT|INSERT|UPDATE|CREATE TABLE)\b", code, re.I | re.M):
        return "sql"
    if re.search(r"[.#]?[\w-]+\s*\{[^}]*:[^}]*\}", code):
        return "css"
    if first.startswith("<") or "</" in code:
        return "markup"
    return "plaintext"


def style_code_blocks(html):
    """Wrap every code block in <div class="cs-code" dir="ltr" data-lang="...">; the plugin styles it."""
    def wrap(match):
        attributes, code = match.group(1), match.group(2)
        if "<" in code and "&lt;" not in code:        # the writer forgot to escape the code
            code = html_lib.escape(code, quote=False)
        found = re.search(r"language-([\w+-]+)", attributes)
        language = found.group(1).lower() if found else guess_language(html_lib.unescape(code))
        language = LANGUAGE_ALIASES.get(language, language)
        return (f'<div class="cs-code" dir="ltr" data-lang="{language}"><pre class="language-{language}">'
                f'<code class="language-{language}">{code}</code></pre></div>')
    return CODE_BLOCK.sub(wrap, html)


def clean_article(article, site_content):
    """Fix small mechanical problems in place. Returns what was fixed (for the log)."""
    fixes, html = [], article["html"]

    stripped = re.sub(r"<(script|style|iframe)\b.*?</\1>", "", html, flags=re.S | re.I)
    if stripped != html:
        fixes.append("removed script/style/iframe")
    html = stripped

    converted = re.sub(r"<(/?)h1\b", r"<\1h2", html, flags=re.I)
    if converted != html:
        fixes.append("changed h1 to h2")
    html = converted

    html, removed = clean_links(html, site_content)
    if removed:
        fixes.append(f"removed {len(removed)} link(s) that are not real internal pages: {removed[:3]}")


    styled = style_code_blocks(html)
    if styled != html:
        fixes.append("styled the code blocks")
    html = styled



    for i in range(2, config.IMAGE_COUNT + 1):          # make sure every image marker exists
        marker = f"[[IMAGE_{i}]]"
        if marker not in html:
            html = _insert_marker(html, marker, section=2 * i - 1)
            fixes.append(f"added missing {marker}")
    article["html"] = html

    for field, limit in (("meta_description", 155), ("seo_title", 60)):
        short = cut_at_word(article[field], limit)
        if short != article[field]:
            fixes.append(f"shortened {field} to {len(short)} characters")
            article[field] = short
    return fixes


def _insert_marker(html, marker, section):
    """Put a marker before the n-th <h2> (or at the end if there are not enough headings)."""
    positions = [m.start() for m in re.finditer(r"<h2", html, flags=re.I)]
    index = positions[section] if section < len(positions) else len(html)
    return html[:index] + f"\n{marker}\n" + html[index:]


def basic_checks(article):
    """Rules the code can verify. Returns a list of problems (empty = all good)."""
    html, keyword = article["html"], article["keyword"]
    text = re.sub(r"<[^>]+>", " ", html)
    problems = []
    words = count_words(html)
    if words < config.MIN_WORDS:
        problems.append(f"The article has {words} words but needs at least {config.MIN_WORDS}. Expand every section with details and examples.")
    if not keyword_in(article["title"], keyword):
        problems.append(f"The title must contain the keyword '{keyword}'.")
    if not keyword_in(article["meta_description"], keyword):
        problems.append(f"META_DESCRIPTION must contain the keyword '{keyword}'.")
    if not keyword_in(" ".join(text.split()[:100]), keyword):
        problems.append(f"The first 100 words must contain the keyword '{keyword}'.")
    if len(re.findall(r"<h2", html, flags=re.I)) < 3:
        problems.append("Use at least 3 <h2> headings.")
    return problems


# =====================================================================
# Agent 4: reviewer
# =====================================================================
def review_article(article, previous_problems=None):
    """Returns {"approved": bool, "score": int or None, "problems": [str]}.
    The automatic checks run first; if they fail the model is not even asked (saves time and tokens)."""
    problems = basic_checks(article)
    if problems:
        return {"approved": False, "score": None, "problems": problems}

    previous = prompts.REVIEWER_PREVIOUS.format(problems="; ".join(previous_problems)) if previous_problems else ""
    
    task = prompts.REVIEWER_TASK.format(title=article["title"], keyword=article["keyword"],
                                        previous=previous, html=article["html"][:14000], faqs=article.get("faqs", "[]"))
    
    data = llm.ask_json("reviewer", [{"role": "system", "content": prompts.REVIEWER_SYSTEM},
                                     {"role": "user", "content": task}])
    try:
        score = int(float(data.get("score", 0)))
    except (TypeError, ValueError):
        score = 0
    problems = [str(p) for p in data.get("problems", [])][:5]
    approved = score >= config.MIN_SCORE
    log.info("Reviewer score: %d (needed: %d) | problems: %d", score, config.MIN_SCORE, len(problems))
    return {"approved": approved, "score": score, "problems": problems}


# =====================================================================
# Agents 5 and 6: image creator + image reviewer
# =====================================================================
def review_image(image_bytes, mime, article_title, alt):
    task = prompts.IMAGE_REVIEWER_TASK.format(title=article_title, alt=alt)
    messages = [{"role": "system", "content": prompts.IMAGE_REVIEWER_SYSTEM},
                llm.image_message(task, image_bytes, mime)]
    data = llm.ask_json("image_reviewer", messages)
    try:
        score = int(float(data.get("score", 0)))
    except (TypeError, ValueError):
        score = 0
    return {"score": score, "relevant": bool(data.get("relevant", True)), "better_prompt": data.get("better_prompt", "")}


def _section_context(html, number):
    """The h2 and the start of the section right before [[IMAGE_n]]: what this image must be about."""
    pos = html.find(f"[[IMAGE_{number}]]")
    if pos == -1:
        return ""
    before = html[:pos]
    headings = re.findall(r"<h2[^>]*>(.*?)</h2>", before, flags=re.S | re.I)
    heading = re.sub(r"<[^>]+>", "", headings[-1]).strip() if headings else ""
    last_section = re.split(r"<h2", before, flags=re.I)[-1]
    last_section = re.sub(r"<pre\b.*?</pre>", " ", last_section, flags=re.S | re.I)
    text = " ".join(re.sub(r"<[^>]+>", " ", last_section).split())
    return f"عنوان بخش (h2): {heading}\nمتن بخش: {text[:1000]}"


def build_image_prompts(article):
    """Agent: write a FLUX prompt for every image from the real content around it.
    If the model fails, the writer's own prompts stay in place."""
    html = article["html"]
    plain = " ".join(re.sub(r"<[^>]+>", " ", html).split())
    all_headings = [re.sub(r"<[^>]+>", "", h).strip()
                    for h in re.findall(r"<h2[^>]*>(.*?)</h2>", html, flags=re.S | re.I)]
    blocks = []
    for n in range(1, config.IMAGE_COUNT + 1):
        if n == 1:
            context = f"تصویر شاخص. ابتدای مقاله: {plain[:600]}"
        else:
            middle = len(plain) // 2
            context = _section_context(html, n) or f"بخشی از مقاله: {plain[middle:middle + 600]}"
        blocks.append(f"IMAGE_{n}:\n{context}")
    task = prompts.IMAGE_PROMPTER_TASK.format(
        title=article["title"], keyword=article["keyword"], headings=" | ".join(all_headings),
        count=config.IMAGE_COUNT, contexts="\n\n".join(blocks))
    try:
        data = llm.ask_json("image_prompter", [{"role": "system", "content": prompts.IMAGE_PROMPTER_SYSTEM},
                                               {"role": "user", "content": task}])
    except llm.LLMError as e:
        log.warning("Image prompter failed, using the writer's prompts: %s", e)
        return
    for number, (spec, item) in enumerate(zip(article["images"], data.get("images", [])), 1):
        new_prompt = str(item.get("prompt", "")).strip()[:1900]
        if len(new_prompt) > 40:
            spec["prompt"] = new_prompt
        if item.get("alt"):
            spec["alt"] = str(item["alt"]).strip()
        log.info("Image %d plan: [%s] %s", number, item.get("visual_type", "?"), item.get("concept", "")[:120])
        

def create_images(article, save_image):
    """Returns the list of images (the first one is the featured image).
    Review is optional: it only makes sense with a model that can SEE images."""
    build_image_prompts(article)
    use_review = getattr(config, "IMAGE_REVIEW", False)
    tries = config.MAX_IMAGE_TRIES if use_review else 1
    results = []
    for number, spec in enumerate(article["images"][:config.IMAGE_COUNT], 1):
        prompt, best = spec["prompt"], None
        for attempt in range(1, tries + 1):
            full_prompt = f"{prompt}, {prompts.IMAGE_STYLE}"
            data, mime = images.make_image(full_prompt, seed=number * 100 + attempt)
            save_image(f"image{number}_try{attempt}.{mime.split('/')[-1]}", data)
            if not use_review:
                best = {"data": data, "mime": mime, "alt": spec["alt"], "score": -1}
                break
            try:
                verdict = review_image(data, mime, article["title"], spec["alt"])
            except llm.LLMError as e:
                log.warning("Image %d could not be reviewed, using it without review: %s", number, e)
                best = {"data": data, "mime": mime, "alt": spec["alt"], "score": -1}
                break
            log.info("Image %d, try %d of %d: score %d, relevant: %s", number, attempt, tries,
                     verdict["score"], verdict["relevant"])
            if best is None or verdict["score"] > best["score"]:
                best = {"data": data, "mime": mime, "alt": spec["alt"], "score": verdict["score"]}
            if verdict["score"] >= config.MIN_IMAGE_SCORE and verdict["relevant"]:
                break
            prompt = verdict["better_prompt"] or prompt
        results.append(best)
    return results


def chat_patient(agent, messages, tries=4):
    """llm.chat, but waits a minute and retries when the provider says 'too many requests' (429)."""
    for attempt in range(1, tries + 1):
        try:
            return llm.chat(agent, messages)
        except llm.LLMError as e:
            text = str(e).lower()
            is_rate_limit = "429" in text or "rate limit" in text or "too many requests" in text
            if not is_rate_limit or attempt == tries:
                raise
            log.warning("Rate limit hit for '%s' (attempt %d of %d), waiting 65 seconds...", agent, attempt, tries)
            time.sleep(65)