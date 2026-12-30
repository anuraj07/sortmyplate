import json
import logging
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
import httpx
from app.core.config import settings

logger = logging.getLogger(__name__)

DEFAULT_KNOWLEDGE_PATH = (
    Path(__file__).resolve().parent.parent / "knowledge" / "clinical_nutrition.json"
)


def load_clinical_knowledge(knowledge_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Load curated biomarker nutrition rules from JSON."""
    path = Path(knowledge_path) if knowledge_path else DEFAULT_KNOWLEDGE_PATH
    if not path.exists():
        logger.warning("Clinical nutrition knowledge file not found at %s", path)
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("biomarkers"), list):
        return payload["biomarkers"]
    if isinstance(payload, list):
        return payload
    return []


def _cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _fetch_gemini_embedding(
    text: str,
    api_key: str,
    base_url: str,
    embedding_model: str = "text-embedding-004",
) -> Optional[List[float]]:
    """Optional Gemini embedding helper; returns None cleanly on any failure."""
    if not api_key or not text.strip():
        return None
    endpoint = f"{base_url.rstrip('/')}/models/{embedding_model}:embedContent"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                endpoint,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={"content": {"parts": [{"text": text[:2000]}]}},
            )
        if resp.status_code != 200:
            return None
        data = resp.json()
        values = (data.get("embedding") or {}).get("values")
        if isinstance(values, list) and values:
            return [float(v) for v in values]
    except Exception as exc:
        logger.debug("Gemini embedding lookup skipped (%s); using offline keyword retrieval.", exc)
    return None


def retrieve_relevant_knowledge(
    biomarker_codes: Iterable[str] = (),
    query_tags: Iterable[str] = (),
    top_k: int = 6,
    knowledge_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """
    Deterministic offline RAG retriever over `clinical_nutrition.json`.
    Scores entries by exact biomarker code match plus overlapping clinical tags/keywords.
    """
    entries = load_clinical_knowledge(knowledge_path)
    if not entries:
        return []

    target_codes = {c.strip().upper() for c in biomarker_codes if c and c.strip()}
    target_tokens = {
        t.strip().lower().replace("-", "_")
        for t in query_tags
        if t and t.strip()
    }

    scored = []
    for idx, entry in enumerate(entries):
        code = str(entry.get("biomarker_code") or "").strip().upper()
        aliases = {str(a).strip().upper() for a in entry.get("aliases") or []}
        entry_keywords = {
            str(k).strip().lower().replace("-", "_")
            for k in entry.get("keywords") or []
        }

        score = 0.0
        if code in target_codes or aliases.intersection(target_codes):
            score += 100.0

        # Keyword overlap from recipe tags or clinical goal text
        overlap = target_tokens.intersection(entry_keywords)
        score += 12.0 * len(overlap)

        # Partial token match inside beneficial ingredients / mechanism text
        if target_tokens:
            blob = " ".join(
                [
                    str(entry.get("clinical_goal") or ""),
                    str(entry.get("mechanism_summary") or ""),
                    " ".join(str(i) for i in entry.get("beneficial_ingredients") or []),
                ]
            ).lower()
            for tok in target_tokens:
                if tok.replace("_", " ") in blob:
                    score += 3.0

        if score > 0 or not (target_codes or target_tokens):
            scored.append((score, -idx, entry))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:top_k]]


async def retrieve_relevant_knowledge_async(
    biomarker_codes: Iterable[str] = (),
    query_tags: Iterable[str] = (),
    top_k: int = 6,
    use_embeddings: bool = False,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    knowledge_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """
    Retrieves relevant clinical nutrition snippets. Uses deterministic keyword
    retrieval first, and optionally re-ranks via Gemini embeddings when explicitly
    enabled and configured.
    """
    keyword_hits = retrieve_relevant_knowledge(
        biomarker_codes=biomarker_codes,
        query_tags=query_tags,
        top_k=max(top_k, 8),
        knowledge_path=knowledge_path,
    )
    if not keyword_hits or not use_embeddings:
        return keyword_hits[:top_k]

    key = (api_key if api_key is not None else settings.GEMINI_API_KEY).strip()
    url = (base_url if base_url is not None else settings.GEMINI_BASE_URL).strip()
    if not key:
        return keyword_hits[:top_k]

    query_text = " ".join(
        [
            "Biomarkers:",
            ", ".join(sorted({c.upper() for c in biomarker_codes if c})),
            "Tags:",
            ", ".join(sorted({t.lower() for t in query_tags if t})),
        ]
    ).strip()
    query_vec = await _fetch_gemini_embedding(query_text, api_key=key, base_url=url)
    if not query_vec:
        return keyword_hits[:top_k]

    rescored = []
    for idx, entry in enumerate(keyword_hits):
        entry_text = (
            f"{entry.get('biomarker_code')} {entry.get('display_name')}: "
            f"{entry.get('clinical_goal')} {entry.get('mechanism_summary')}"
        )
        entry_vec = await _fetch_gemini_embedding(entry_text, api_key=key, base_url=url)
        sim = _cosine_similarity(query_vec, entry_vec) if entry_vec else 0.0
        rescored.append((sim, -idx, entry))

    rescored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in rescored[:top_k]]


def format_knowledge_for_prompt(entries: List[Dict[str, Any]], compact: bool = False) -> str:
    """Formats retrieved biomarker knowledge snippets for LLM prompt injection."""
    if not entries:
        return ""
    lines: List[str] = []
    for entry in entries:
        code = entry.get("biomarker_code", "")
        name = entry.get("display_name", code)
        goal = entry.get("clinical_goal", "")
        mech = entry.get("mechanism_summary", "")
        if compact:
            lines.append(f"- {code} ({name}): {goal} Mechanism: {mech}")
        else:
            thresholds = entry.get("recipe_thresholds") or {}
            ingredients = ", ".join((entry.get("beneficial_ingredients") or [])[:6])
            finishes = "; ".join((entry.get("custom_finish_ideas") or [])[:3])
            avoid = "; ".join((entry.get("avoid_or_limit") or [])[:2])
            lines.append(
                f"### {code} ({name})\n"
                f"- Goal: {goal}\n"
                f"- Thresholds: {json.dumps(thresholds)}\n"
                f"- Beneficial Ingredients: {ingredients}\n"
                f"- Custom Finish Ideas: {finishes}\n"
                f"- Avoid/Limit: {avoid}\n"
                f"- Mechanism: {mech}"
            )
    return "\n".join(lines)
