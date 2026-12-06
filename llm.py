"""
llm.py - the only file that talks to language models.

chat(agent, messages)      -> text answer
ask_json(agent, messages)  -> the answer parsed as a Python dict
Which provider/model/temperature an agent uses is decided in config.py.
"""
import base64
import json
import re
import time

import openai
from openai import OpenAI

import config

log = config.log
_clients = {}


class LLMError(Exception):
    """A model call failed. The message says (in plain English) what to do."""


def _client(cfg):
    key = (cfg["base_url"], cfg["api_key"])
    if key not in _clients:
        _clients[key] = OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"] or "none",
                               timeout=300, max_retries=3)
    return _clients[key]


def explain(error, cfg):
    """Turn an API error into one short sentence that says what to fix."""
    who = f"agent '{cfg['agent']}' ({cfg['provider']} / {cfg['model']})"
    text = str(error).lower()
    if "too large" in text:
        return f"The request is bigger than the per-minute token limit of the model, {who}. Lower max_tokens in config.py or pick another model."
    if "429" in text or "rate limit" in text:
        return f"Rate limit reached for {who}. Wait a minute, or give this agent another provider/model in .env."
    if "401" in text or "api key" in text:
        return f"The API key was rejected for {who}. Check {cfg['key_env']} in .env."
    if "403" in text or "permission" in text:
        return f"Access denied for {who}. The model may be blocked for your account or country."
    if "404" in text or "does not exist" in text or "not found" in text:
        return f"Model not found for {who}. List real names with: python check.py models"
    if "must be a string" in text or "image" in text:
        return f"This model cannot read images, {who}. Set IMAGE_REVIEWER_PROVIDER and IMAGE_REVIEWER_MODEL in .env."
    if "connection" in text or "timed out" in text:
        return f"Cannot connect to the provider of {who}. Check your network, VPN or proxy."
    return f"{type(error).__name__} for {who}: {str(error)[:200]}"


def chat(agent, messages, json_mode=False):
    """Send the messages to the model of this agent and return its text answer."""
    cfg = config.agent_config(agent)
    if not cfg["model"]:
        raise LLMError(f"Agent '{agent}' has provider '{cfg['provider']}' but no model. Set {agent.upper()}_MODEL in .env.")
    if not cfg["base_url"]:
        raise LLMError(f"Provider '{cfg['provider']}' is not defined in config.py (PROVIDERS).")

    request = dict(model=cfg["model"], messages=messages,
                   temperature=cfg["temperature"], max_tokens=cfg["max_tokens"])
    if json_mode:
        request["response_format"] = {"type": "json_object"}

    started = time.time()
    try:
        try:
            response = _client(cfg).chat.completions.create(**request)
        except openai.BadRequestError as e:
            if not json_mode or "response_format" not in str(e).lower():
                raise
            log.warning("[%s] this model has no JSON mode; asking for JSON in plain text instead", agent)
            request.pop("response_format")
            response = _client(cfg).chat.completions.create(**request)
    except openai.OpenAIError as e:
        log.debug("[%s] full API error: %s", agent, e)
        raise LLMError(explain(e, cfg)) from e

    text = (response.choices[0].message.content or "").strip()
    usage = response.usage
    log.info("[%s] %s / %s | %.1fs | tokens in/out: %s/%s", agent, cfg["provider"], cfg["model"],
             time.time() - started, getattr(usage, "prompt_tokens", "?"), getattr(usage, "completion_tokens", "?"))
    if not text:
        raise LLMError(f"The model returned an empty answer for agent '{agent}'. It probably spent all max_tokens "
                       f"thinking: raise max_tokens for this agent in config.py.")
    return text


def ask_json(agent, messages):
    """Like chat(), but returns a dict. If the answer is not valid JSON the model is asked once more."""
    messages = list(messages)
    for attempt in (1, 2):
        text = chat(agent, messages, json_mode=True)
        try:
            return parse_json(text)
        except ValueError as e:
            log.warning("[%s] answer was not valid JSON (attempt %d of 2): %s", agent, attempt, e)
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": "That was not valid JSON. Answer again with only the JSON object."}]
    raise LLMError(f"Agent '{agent}' did not return valid JSON twice. Try a stronger model for it.")


def parse_json(text):
    """Find the JSON object inside an answer (it may be wrapped in ``` fences or extra words)."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(str(e)) from e


def image_message(text, image_bytes, mime):
    """A user message that contains an image (for the image reviewer)."""
    data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode()}"
    return {"role": "user", "content": [{"type": "text", "text": text},
                                         {"type": "image_url", "image_url": {"url": data_url}}]}
