"""DeepSeek OCR for explicitly opted-in document reviews. Never forward a custom provider's key."""
import re

import httpx

from . import knowledge, llm_config, translation_service

SUPPORTED = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
MAX_BYTES = 100 * 1024 * 1024


def read(path, filename):
    """Return (status, pages). No automatic retries: a timed-out request can still be billed."""
    cfg = llm_config.current()
    if not cfg.configured or cfg.base_url.rstrip("/") not in ("https://api.deepseek.com",
                                                              "https://api.deepseek.com/v1"):
        return "config", []
    if path.stat().st_size > MAX_BYTES:
        return "limit", []
    try:
        with translation_service.client_factory() as client, path.open("rb") as stream:
            response = client.post("https://api.deepseek.com/v1/tools/ocr",
                                   headers={"Authorization": f"Bearer {cfg.api_key}"},
                                   files={"file": (filename, stream, knowledge.EXTS[knowledge.ext_of(filename)])},
                                   data={"purpose": "text_recognition"}, timeout=195, follow_redirects=False)
        if response.status_code in (401, 402, 403, 404):
            return "config", []
        if response.status_code == 413:
            return "limit", []
        if response.status_code == 429:
            return "busy", []
        result = response.json()
        if not response.is_success or "error" in result:
            message = str(result.get("error", "")).lower()
            if "password" in message:
                return "locked", []
            if "1000" in message or "1,000" in message:
                return "limit", []
            return "ocrError", []
        rows = result["pages"]
        if not 0 < len(rows) == result["page_count"] <= 1000:
            return "ocrError", []
        texts = []
        partial = False
        remaining = knowledge.MAX_CHARS
        for index, row in enumerate(rows):
            if row["index"] != index:
                return "ocrError", []
            raw = re.sub(r"<[|｜]box[|｜]>.*?<[|｜]/box[|｜]>", "", row["text"], flags=re.S)
            clean = knowledge._clean(re.sub(r"<[|｜]/?ref[|｜]>", "", raw))
            partial |= row.get("finish_reason") == "length" or len(clean) > remaining
            texts.append(clean[:remaining])
            remaining -= len(texts[-1])
        if not any(texts):
            return "blank", []
        return ("partial" if partial else "ocr"), texts
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OSError):
        return "ocrError", []
