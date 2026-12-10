"""Shared helper: send one PDF plus a prompt to the model and get structured output via a tool call.
(bank_pdf.py has its own copy of this logic; it works, so it was left untouched.)"""
import base64, hashlib, json
from pathlib import Path

MODEL = "claude-sonnet-5-5"   # decision 32: develop on Sonnet 5.5, then test Haiku 5.5
OUT_DIR = Path("outputs")
RETRY_MARK = "\nPrevious attempt had problems."   # retry wording (bank tags) starts with this; it is left out of the fingerprint


def stamp(tool: dict, prompt: str) -> dict:
    """What a saved answer was made with: the model and a fingerprint of the tool schema plus prompt text (decision 43).
    The retry wording added after a failed first attempt is NOT part of the fingerprint of the reader prompts."""
    h = hashlib.sha256((json.dumps(tool, sort_keys=True) + "\x1f" + prompt).encode()).hexdigest()[:12]
    return {"model": MODEL, "prompt_hash": h}


def is_stale(saved_usage: dict, expected: dict) -> bool:
    """True only when the saved answer carries a stamp that differs. Answers saved before stamps existed (legacy) are accepted."""
    got = saved_usage or {}
    if "model" not in got and "prompt_hash" not in got:
        return False
    return got.get("model") != expected["model"] or got.get("prompt_hash") != expected["prompt_hash"]


def call_tool(pdf_path: Path, tool: dict, prompt: str, extra: str = "", max_tokens: int = 8000):
    """Returns (tool_input_dict, usage_dict). If the model does not call the tool: {"_no_tool_call": True}."""
    import anthropic  # imported here so --dry-run works without the package
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    data = base64.standard_b64encode(pdf_path.read_bytes()).decode()
    msg = client.messages.create(
        model=MODEL, max_tokens=max_tokens, tools=[tool],  # forced tool_choice is not allowed for this model
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}},
            {"type": "text", "text": prompt + extra}]}])
    block = next((b for b in msg.content if b.type == "tool_use"), None)
    usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens,
             "stop_reason": msg.stop_reason, **stamp(tool, prompt)}
    return (block.input if block else {"_no_tool_call": True}), usage


def save_attempt(name: str, raw: dict, usage: dict):
    OUT_DIR.mkdir(exist_ok=True)
    json.dump({"raw": raw, "usage": usage}, open(OUT_DIR / f"{name}.json", "w"), indent=1)


def call_tool_content(tool: dict, prompt: str, pdf_bytes: bytes | None = None, text: str | None = None,
                      max_tokens: int = 1000):
    """Like call_tool, but the content is given directly: PDF bytes (e.g. one page) or plain text.
    The model never sees a file name. Returns (tool_input_dict, usage_dict)."""
    import anthropic
    client = anthropic.Anthropic()
    content = []
    if pdf_bytes is not None:
        data = base64.standard_b64encode(pdf_bytes).decode()
        content.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}})
    if text is not None:
        content.append({"type": "text", "text": "DOCUMENT START\n" + text + "\nDOCUMENT END"})
    content.append({"type": "text", "text": prompt})
    msg = client.messages.create(model=MODEL, max_tokens=max_tokens, tools=[tool],
                                 messages=[{"role": "user", "content": content}])
    block = next((b for b in msg.content if b.type == "tool_use"), None)
    usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens,
             "stop_reason": msg.stop_reason, **stamp(tool, prompt.split(RETRY_MARK)[0])}
    return (block.input if block else {"_no_tool_call": True}), usage