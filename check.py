"""
check.py - test every connection BEFORE running the pipeline. Each test says OK or FAIL and what to fix.

    python check.py              run all tests
    python check.py env          only: is .env filled in?
    python check.py llm          only: does the model of every agent answer?
    python check.py wordpress    only: WordPress login (add --write to also create+delete a test draft)
    python check.py image        only: image generation + image reviewer
    python check.py models [agent]   list the models offered by the provider of an agent
"""
import struct
import sys
import zlib

import requests

import agents
import config
import images
import llm
import wordpress

config.setup_logging()
log = config.log


def ok(text):
    print(f"OK    {text}")


def fail(text):
    print(f"FAIL  {text}")


# ------------------------------------------------------------------ env
def check_env():
    print("== .env ==")
    good = True
    for name in ("WP_USER", "WP_APP_PASSWORD"):
        if not getattr(config, name):
            fail(f"{name} is empty in .env")
            good = False
    for agent in config.AGENTS:
        cfg = config.agent_config(agent)
        source = "custom" if cfg["custom"] else "default"
        print(f"      {agent:<15} {cfg['provider']} / {cfg['model'] or '(no model)'}  [{source}]  "
              f"temperature={cfg['temperature']} max_tokens={cfg['max_tokens']}")
        if not cfg["base_url"]:
            fail(f"provider '{cfg['provider']}' of agent '{agent}' is not defined in config.py (PROVIDERS)")
            good = False
        elif not cfg["api_key"]:
            fail(f"{cfg['key_env']} is empty in .env (needed by agent '{agent}')")
            good = False
        if not cfg["model"]:
            fail(f"agent '{agent}' has no model: set {agent.upper()}_MODEL in .env")
            good = False
    if config.agent_config("image_reviewer")["model"] == config.DEFAULT_MODEL:
        print("WARN  the image reviewer uses the default text model, which usually cannot read images. "
              "Set IMAGE_REVIEWER_PROVIDER and IMAGE_REVIEWER_MODEL in .env.")
    if good:
        ok(".env is complete")
    return good


# ------------------------------------------------------------------ llm
def red_png(size=64):
    """A tiny red picture, to test whether the image reviewer can really see."""
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * size for _ in range(size))

    def chunk(kind, data):
        body = struct.pack(">I", len(data)) + kind + data
        return body + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def check_llm():
    print("== models ==")
    good = True
    for agent in config.AGENTS:
        cfg = config.agent_config(agent)
        try:
            if agent == "image_reviewer":
                messages = [llm.image_message('What is the main color of this image? Answer as JSON: {"color": "..."}',
                                              red_png(), "image/png")]
            else:
                messages = [{"role": "user", "content": 'Answer as JSON: {"status": "ok"}'}]
            answer = llm.ask_json(agent, messages)
            ok(f"{agent:<15} {cfg['provider']} / {cfg['model']} -> {answer}")
        except llm.LLMError as e:
            fail(f"{agent:<15} {e}")
            good = False
    return good


# ------------------------------------------------------------------ wordpress
def check_wordpress(write=False):
    print("== WordPress ==")
    try:
        me = wordpress.whoami()
        ok(f"logged in as '{me.get('name')}', can publish: {me.get('capabilities', {}).get('publish_posts')}")
        content = wordpress.get_site_content()
        ok(f"found {len(content)} posts/pages (posts: {sum(c['type'] == 'posts' for c in content)}, "
           f"pages: {sum(c['type'] == 'pages' for c in content)})")
        if write:
            article = {"title": "Agent test post", "slug": "agent-test", "seo_title": "Test",
                       "meta_description": "test description", "keyword": "test"}
            post = wordpress.create_post(article, "<p>test</p>", status="draft")
            saved = wordpress.get_post_meta(post["id"]).get("_yoast_wpseo_focuskw") == "test"
            ok("test draft created") if saved else fail(
                "the Yoast fields were NOT saved: upload wp-plugin/codesazeh-yoast-meta.php to wp-content/mu-plugins/")
            wordpress.delete_post(post["id"])
            ok("test draft deleted")
        return True
    except wordpress.WordPressError as e:
        fail(str(e))
        return False


# ------------------------------------------------------------------ image
def check_image():
    print("== images ==")
    try:
        data, mime = images.make_image("a clean flat illustration of a laptop with code", seed=7)
        path = config.ROOT / "logs" / f"check_image.{mime.split('/')[-1]}"
        path.write_bytes(data)
        ok(f"image generated with '{config.IMAGE_PROVIDER}' and saved to {path}")
    except images.ImageError as e:
        fail(str(e))
        return False
    try:
        verdict = agents.review_image(data, mime, "Test article", "a laptop with code")
        ok(f"image reviewer answered: {verdict}")
        return True
    except llm.LLMError as e:
        fail(f"image reviewer: {e}")
        return False


# ------------------------------------------------------------------ models
def list_models(agent="image_reviewer"):
    if agent not in config.AGENTS:
        print(f"Unknown agent. Choose one of: {', '.join(config.AGENTS)}")
        return False
    cfg = config.agent_config(agent)
    print(f"Models offered by '{cfg['provider']}':")
    try:
        response = requests.get(f"{cfg['base_url']}/models", timeout=30,
                                headers={"Authorization": f"Bearer {cfg['api_key']}"})
        response.raise_for_status()
    except requests.RequestException as e:
        fail(f"could not list the models: {e}")
        return False
    hints = ("vision", "-vl", "qwen3", "llama-4", "gemma-3", "gpt-4o", "gemini", "pixtral", "llava")
    for model in sorted(response.json().get("data", []), key=lambda m: m["id"]):
        modalities = (model.get("architecture") or {}).get("input_modalities") or []
        sees = "image" in modalities or (not modalities and any(h in model["id"].lower() for h in hints))
        free = str((model.get("pricing") or {}).get("prompt")) in ("0", "0.0")
        print(f"  {'[sees images?]' if sees else '              '} {model['id']}{'  (free)' if free else ''}")
    return True


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    results = []
    if what == "models":
        sys.exit(0 if list_models(*sys.argv[2:3]) else 1)
    if what in ("all", "env"):
        results.append(check_env())
    if what in ("all", "llm"):
        results.append(check_llm())
    if what in ("all", "wordpress"):
        results.append(check_wordpress(write="--write" in sys.argv))
    if what in ("all", "image"):
        results.append(check_image())
    print("\nAll tests passed." if all(results) else "\nSome tests failed: fix the FAIL lines above.")
    sys.exit(0 if all(results) else 1)
