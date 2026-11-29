"""One adapter per API route. Each turns a prompt into a request and a raw response into a NormalisedAnswer.

Keys are read from the environment by the caller and passed in headers; they never enter a stored request body.
"""
from dataclasses import dataclass, field

AZURE_RESPONSES_URL = "https://ayan-filter-resource.services.ai.azure.com/openai/v1/responses"
GEMINI_URL_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"

MAX_OUTPUT_TOKENS = 4000
# No endpoint caps searches per answer (wave 2). Wave 1 capped only Anthropic, at 5; see the wave 1 note.
# Chosen by the 2026-11-25 prototype (B4, B7, D4, twice each, no cap): web_search_20250305 had 0 rejected searches in 6
# calls (2 searches and 6.8 citations per answer); web_search_20260209, used in wave 1, had rejected searches in 5 of 6
# calls (21 in total) and 0.7 citations per answer.
ANTHROPIC_SEARCH_TOOL = "web_search_20250305"


@dataclass
class Endpoint:
    name: str
    model: str
    route: str
    key_variable: str
    input_price_per_million: float
    output_price_per_million: float
    search_price_each: float
    search_price_note: str


ENDPOINTS = {
    "openai": Endpoint("openai", "gpt-6-luna", "azure-openai-responses", "FOUNDRY_API_KEY", 0.10, 0.50, 0.010,
                       "Azure web search price unpublished; OpenAI list price assumed"),
    "google": Endpoint("google", "gemini-4-hydrogen", "gemini-api", "GEMINI_API_KEY", 1.50, 7.50, 0.014,
                       "charged per search query after any free allowance; upper bound assumed"),
    "anthropic": Endpoint("anthropic", "claude-haiku-5-5", "anthropic-messages", "ANTHROPIC_CONSOLE_API_KEY", 0.10, 0.50, 0.010,
                          "Anthropic list price per web search"),
}


@dataclass
class NormalisedAnswer:
    text: str
    citations: list[dict] = field(default_factory=list)
    retrieved: list[dict] = field(default_factory=list)
    search_count: int = 0
    search_errors: int | None = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    finish_reason: str = ""
    model_version: str = ""


def build_request(endpoint: Endpoint, system_prompt: str, user_prompt: str, search: bool, api_key: str) -> tuple[str, dict, dict]:
    """Return (url, headers, body). The body is stored verbatim; headers are not."""
    if endpoint.name == "openai":
        body = {"model": endpoint.model, "instructions": system_prompt, "input": user_prompt,
                "max_output_tokens": MAX_OUTPUT_TOKENS, "store": False}
        if search:
            body["tools"] = [{"type": "web_search"}]
            body["include"] = ["web_search_call.action.sources"]
        return AZURE_RESPONSES_URL, {"api-key": api_key}, body

    if endpoint.name == "google":
        body = {"systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"maxOutputTokens": MAX_OUTPUT_TOKENS}}
        if search:
            body["tools"] = [{"google_search": {}}]
        return GEMINI_URL_TEMPLATE.format(model=endpoint.model), {"x-goog-api-key": api_key}, body

    body = {"model": endpoint.model, "max_tokens": MAX_OUTPUT_TOKENS, "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}]}
    if search:
        body["tools"] = [{"type": ANTHROPIC_SEARCH_TOOL, "name": "web_search"}]
    return ANTHROPIC_URL, {"x-api-key": api_key, "anthropic-version": "2023-06-01"}, body


def parse_response(endpoint: Endpoint, payload: dict) -> NormalisedAnswer:
    if endpoint.name == "openai":
        output = payload.get("output", [])
        parts = [part for item in output if item.get("type") == "message" for part in item.get("content", [])]
        usage = payload.get("usage", {})
        return NormalisedAnswer(
            text="".join(part.get("text", "") for part in parts),
            citations=[{"url": annotation.get("url", ""), "title": annotation.get("title", "")}
                       for part in parts for annotation in part.get("annotations", []) if annotation.get("type") == "url_citation"],
            retrieved=[{"url": source.get("url", ""), "title": source.get("title", "")}
                       for item in output if item.get("type") == "web_search_call"
                       for source in (item.get("action") or {}).get("sources") or []],
            search_count=sum(item.get("type") == "web_search_call" and item.get("status") == "completed" for item in output),
            search_errors=sum(item.get("type") == "web_search_call" and item.get("status") != "completed" for item in output),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            reasoning_tokens=usage.get("output_tokens_details", {}).get("reasoning_tokens", 0),
            finish_reason=payload.get("status", "") + (":" + payload["incomplete_details"]["reason"] if payload.get("incomplete_details") else ""),
            model_version=payload.get("model", ""),
        )

    if endpoint.name == "google":
        candidate = (payload.get("candidates") or [{}])[0]
        grounding = candidate.get("groundingMetadata", {})
        chunks = grounding.get("groundingChunks", [])
        usage = payload.get("usageMetadata", {})
        thoughts = usage.get("thoughtsTokenCount", 0)
        return NormalisedAnswer(
            text="".join(part.get("text", "") for part in candidate.get("content", {}).get("parts", []) if not part.get("thought")),
            citations=[{"url": chunks[index].get("web", {}).get("uri", ""), "title": chunks[index].get("web", {}).get("title", "")}
                       for index in sorted({index for support in grounding.get("groundingSupports", [])
                                            for index in support.get("groundingChunkIndices", [])}) if index < len(chunks)],
            retrieved=[{"url": chunk.get("web", {}).get("uri", ""), "title": chunk.get("web", {}).get("title", "")} for chunk in chunks],
            search_count=len(grounding.get("webSearchQueries", [])),
            search_errors=None,
            input_tokens=usage.get("promptTokenCount", 0),
            output_tokens=usage.get("candidatesTokenCount", 0) + thoughts,
            reasoning_tokens=thoughts,
            finish_reason=candidate.get("finishReason", ""),
            model_version=payload.get("modelVersion", ""),
        )

    blocks = payload.get("content", [])
    text_blocks = [block for block in blocks if block.get("type") == "text"]
    usage = payload.get("usage", {})
    return NormalisedAnswer(
        text="".join(block.get("text", "") for block in text_blocks),
        citations=[{"url": citation.get("url", ""), "title": citation.get("title", "")}
                   for block in text_blocks for citation in block.get("citations") or [] if citation.get("url")],
        retrieved=[{"url": result.get("url", ""), "title": result.get("title", "")}
                   for block in blocks if block.get("type") == "web_search_tool_result" and isinstance(block.get("content"), list)
                   for result in block["content"] if result.get("type") == "web_search_result"],
        search_count=usage.get("server_tool_use", {}).get("web_search_requests", 0),
        search_errors=sum(block.get("type") == "web_search_tool_result" and isinstance(block.get("content"), dict)
                          and block["content"].get("type", "").endswith("_error") for block in blocks),
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        reasoning_tokens=usage.get("output_tokens_details", {}).get("thinking_tokens", 0),
        finish_reason=payload.get("stop_reason", ""),
        model_version=payload.get("model", ""),
    )


def estimate_cost(endpoint: Endpoint, answer: NormalisedAnswer) -> float:
    return (answer.input_tokens * endpoint.input_price_per_million / 1e6
            + answer.output_tokens * endpoint.output_price_per_million / 1e6
            + answer.search_count * endpoint.search_price_each)

