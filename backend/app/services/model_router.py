from typing import List, Optional, Tuple
from ..config import settings
from ..logging_config import logger
from ..models.companion import CompanionProfile

PROVIDER_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
}


def resolve_provider_chain(
    profile: Optional[CompanionProfile] = None,
    explicit_provider: Optional[str] = None,
    explicit_model: Optional[str] = None,
    explicit_api_key: Optional[str] = None,
) -> List[Tuple[str, str, str, str]]:
    """
    Builds an ordered sequential fallback chain:
    [(provider_name, model_name, endpoint_url, api_key), ...]
    Never runs providers concurrently and never leaks context across employees.
    """
    primary_provider = (
        explicit_provider
        or (profile.ai_provider if profile and profile.ai_provider else None)
        or settings.AI_PROVIDER
        or "groq"
    ).lower()
    primary_model = (
        explicit_model
        or (profile.ai_model if profile and profile.ai_model else None)
        or settings.GROQ_MODEL
        or "llama-3.3-70b-versatile"
    ).strip()

    groq_key = (explicit_api_key if explicit_api_key is not None else settings.GROQ_API_KEY).strip()
    openai_base = f"{settings.AI_BASE_URL.rstrip('/')}/chat/completions"

    chain: List[Tuple[str, str, str, str]] = []

    if primary_provider == "offline":
        return [("offline_contextual", "vcamp-contextual-engine", "", "")]

    if primary_provider == "groq":
        if groq_key:
            chain.append(("groq", primary_model, PROVIDER_ENDPOINTS["groq"], groq_key))
        # Sequential fallback if local/custom OpenAI-compatible server is configured
        is_default_groq_url = "api.groq.com" in settings.AI_BASE_URL.lower()
        if settings.AI_BASE_URL and "11434" not in settings.AI_BASE_URL and (not is_default_groq_url or groq_key):
            chain.append(("openai_compatible", primary_model, openai_base, groq_key))
    elif primary_provider == "openai_compatible":
        chain.append(("openai_compatible", primary_model, openai_base, groq_key))
        if groq_key:
            chain.append(("groq", settings.GROQ_MODEL, PROVIDER_ENDPOINTS["groq"], groq_key))

    chain.append(("offline_contextual", "vcamp-contextual-engine", "", ""))
    return chain


async def generate_with_sequential_fallback(
    system_prompt: str,
    user_prompt: str,
    profile: Optional[CompanionProfile] = None,
    explicit_provider: Optional[str] = None,
    explicit_model: Optional[str] = None,
    explicit_api_key: Optional[str] = None,
    temperature: float = 0.72,
    max_tokens: int = 110,
) -> Tuple[Optional[str], str, str]:
    """
    Executes LLM completion sequentially using employee-configured model first,
    then configured fallback providers, before cleanly falling back to offline synthesis.
    """
    chain = resolve_provider_chain(
        profile=profile,
        explicit_provider=explicit_provider,
        explicit_model=explicit_model,
        explicit_api_key=explicit_api_key,
    )

    for provider_name, model_name, endpoint, api_key in chain:
        if provider_name == "offline_contextual":
            return None, provider_name, model_name

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        try:
            import httpx

            async with httpx.AsyncClient(timeout=12.0) as client:
                res = await client.post(endpoint, headers=headers, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    content = (data["choices"][0]["message"]["content"] or "").strip()
                    if content:
                        return content, provider_name, model_name
                logger.warning(
                    "Model router provider %s returned HTTP %s; trying next sequential fallback",
                    provider_name,
                    res.status_code,
                )
        except Exception as exc:
            logger.warning(
                "Model router provider %s failed (%s); trying next sequential fallback",
                provider_name,
                type(exc).__name__,
            )

    return None, "offline_contextual", "vcamp-contextual-engine"
