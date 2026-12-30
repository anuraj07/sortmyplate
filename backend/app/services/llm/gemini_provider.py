import base64
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
import httpx
from app.core.config import settings
from app.domain.recipes import CustomFinish, Recipe
from app.domain.recommendations import IndividualClinicalRationale
from app.services.knowledge_retriever import (
    format_knowledge_for_prompt,
    retrieve_relevant_knowledge,
)
from app.services.llm.base import BaseLLMProvider
from app.services.llm.mock_provider import MockLLMProvider
from app.services.llm.prompts import (
    CLINICAL_REASONING_DEIDENTIFIED_SYSTEM_PROMPT,
    build_biomarker_extraction_system_prompt,
)

logger = logging.getLogger(__name__)


class GeminiProvider(BaseLLMProvider):
    """
    Google Gemini Clinical Reasoning & Multimodal Lab Extraction Provider.
    Supports Gemini Developer API keys via `x-goog-api-key`.
    """

    def __init__(self):
        self.api_key = settings.GEMINI_API_KEY.strip()
        self.model = settings.GEMINI_MODEL.strip() or "gemini-2.5-flash"
        self.base_url = (
            settings.GEMINI_BASE_URL.strip().rstrip("/")
            or "https://generativelanguage.googleapis.com/v1beta"
        )
        self._fallback = MockLLMProvider()
        self.last_provider_used = "gemini"

    async def _post_gemini_json(
        self,
        system_prompt: str,
        user_parts: List[dict],
        temperature: float = 0.0,
        timeout: float = 20.0,
        max_output_tokens: int = 2048,
    ) -> Optional[Any]:
        if not self.api_key:
            return None

        endpoint = f"{self.base_url}/models/{self.model}:generateContent"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    endpoint,
                    headers={
                        "x-goog-api-key": self.api_key,
                        "Content-Type": "application/json",
                    },
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [
                            {
                                "role": "user",
                                "parts": user_parts,
                            }
                        ],
                        "generationConfig": {
                            "temperature": temperature,
                            "responseMimeType": "application/json",
                            "maxOutputTokens": max_output_tokens,
                        },
                    },
                )

            if response.status_code != 200:
                logger.warning(f"Gemini API error {response.status_code}: {response.text[:300]}")
                return None

            raw_data = response.json()
            candidates = raw_data.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text_chunks = [
                p.get("text", "")
                for p in parts
                if isinstance(p, dict) and not p.get("thought") and p.get("text")
            ]
            text_content = "\n".join(text_chunks).strip()
            if not text_content:
                logger.warning("Gemini API returned empty content parts.")
                return None

            if "```json" in text_content:
                text_content = text_content.split("```json", 1)[1].split("```", 1)[0].strip()
            elif "```" in text_content:
                text_content = text_content.split("```", 1)[1].split("```", 1)[0].strip()

            return json.loads(text_content)
        except Exception as exc:
            logger.error(f"Gemini JSON call failed: {exc}")
            return None

    async def extract_biomarkers_from_text(
        self,
        redacted_text: str,
        allowed_codes: List[str],
    ) -> Optional[dict]:
        """
        Extracts structured biomarkers from PII-scrubbed diagnostic lab report text.
        Returns {"lab_provider": str | None, "markers": [{"code": str, "value": number, "unit": str}]}
        or None if the API call fails.
        """
        if not self.api_key or not redacted_text.strip():
            return None

        system_prompt = build_biomarker_extraction_system_prompt(allowed_codes, is_multimodal=False)
        parsed = await self._post_gemini_json(
            system_prompt=system_prompt,
            user_parts=[
                {
                    "text": (
                        "Extract all available biomarkers matching the allowed canonical codes "
                        "from this redacted blood lab report text:\n\n"
                        f"{redacted_text[:45000]}"
                    )
                }
            ],
            temperature=0.0,
            timeout=25.0,
            max_output_tokens=2048,
        )
        return self._coerce_extraction_payload(parsed)

    async def extract_biomarkers_from_pdf(
        self,
        pdf_bytes: bytes,
        allowed_codes: List[str],
    ) -> Optional[dict]:
        """
        Multimodal Gemini extraction for scanned / image-only / complex-table lab PDFs.
        Sends PDF directly as base64 inline_data and expects structured JSON output.
        """
        if not self.api_key or not pdf_bytes:
            return None

        pdf_b64 = base64.b64encode(pdf_bytes).decode("ascii")
        system_prompt = build_biomarker_extraction_system_prompt(allowed_codes, is_multimodal=True)
        parsed = await self._post_gemini_json(
            system_prompt=system_prompt,
            user_parts=[
                {
                    "inline_data": {
                        "mime_type": "application/pdf",
                        "data": pdf_b64,
                    }
                },
                {
                    "text": (
                        "Inspect all pages of this diagnostic blood report PDF and extract only the patient's "
                        "measured results for the allowed canonical codes as strict JSON."
                    )
                },
            ],
            temperature=0.0,
            timeout=45.0,
            max_output_tokens=2048,
        )
        return self._coerce_extraction_payload(parsed)

    def _coerce_extraction_payload(self, parsed: Any) -> Optional[dict]:
        if parsed is None:
            return None
        if isinstance(parsed, dict):
            markers = parsed.get("markers")
            if not isinstance(markers, list):
                markers = []
            return {
                "lab_provider": parsed.get("lab_provider"),
                "markers": markers,
            }
        if isinstance(parsed, list):
            return {"lab_provider": None, "markers": parsed}
        return None

    async def generate_clinical_reasoning(
        self,
        recipe: Recipe,
        contexts: list,
        assigned_finishes: Dict[str, CustomFinish],
    ) -> Tuple[str, List[IndividualClinicalRationale]]:
        if not self.api_key:
            logger.info("GEMINI_API_KEY not configured. Falling back to deterministic clinical provider.")
            self.last_provider_used = "mock"
            return await self._fallback.generate_clinical_reasoning(recipe, contexts, assigned_finishes)

        member_key_map: Dict[str, Tuple[object, str]] = {}
        serialized_members = []

        for idx, ctx in enumerate(contexts):
            member_key = f"M{idx + 1}"
            first_name = (ctx.user.full_name or "Member").strip().split()[0]
            member_key_map[member_key] = (ctx, first_name)

            finish = assigned_finishes.get(ctx.user.id)
            serialized_members.append(
                {
                    "member_key": member_key,
                    "diet_preference": ctx.user.diet_preference,
                    "abnormal_biomarkers": [obs.model_dump(mode="json") for obs in ctx.abnormals],
                    "custom_finish": finish.model_dump(mode="json") if finish else None,
                }
            )

        abnormal_codes = {
            obs.code.upper()
            for ctx in contexts
            for obs in getattr(ctx, "abnormals", [])
        }
        recipe_tags = {
            tag
            for ing in recipe.base_ingredients
            for tag in getattr(ing, "tags", [])
        }
        for finish in assigned_finishes.values():
            for ing in finish.ingredients:
                recipe_tags.update(getattr(ing, "tags", []))

        knowledge_snippets = retrieve_relevant_knowledge(
            biomarker_codes=abnormal_codes,
            query_tags=recipe_tags,
            top_k=5,
        )
        clinical_rag_context = format_knowledge_for_prompt(knowledge_snippets, compact=True)

        prompt_payload = {
            "recipe": {
                "title": recipe.title,
                "cuisine": recipe.cuisine,
                "description": recipe.description,
                "calories": recipe.calories,
                "protein_g": recipe.protein_g,
                "net_carbs_g": recipe.net_carbs_g,
                "fiber_g": recipe.fiber_g,
                "saturated_fat_g": recipe.saturated_fat_g,
                "glycemic_load": recipe.glycemic_load,
                "base_ingredients": [ing.model_dump(mode="json") for ing in recipe.base_ingredients],
            },
            "diners": serialized_members,
            "clinical_knowledge_context": clinical_rag_context,
        }

        system_prompt = CLINICAL_REASONING_DEIDENTIFIED_SYSTEM_PROMPT

        parsed = await self._post_gemini_json(
            system_prompt=system_prompt,
            user_parts=[{"text": json.dumps(prompt_payload)}],
            temperature=0.2,
            timeout=20.0,
            max_output_tokens=2048,
        )
        if not isinstance(parsed, dict):
            self.last_provider_used = "mock"
            return await self._fallback.generate_clinical_reasoning(recipe, contexts, assigned_finishes)

        try:
            overall_summary = _rehydrate_member_names(
                str(parsed.get("overall_summary") or "").strip(),
                member_key_map,
            )

            rationales_by_key = {}
            for item in parsed.get("individual_rationales") or []:
                if isinstance(item, dict) and item.get("member_key"):
                    rationales_by_key[str(item["member_key"]).strip()] = item

            rationales: List[IndividualClinicalRationale] = []
            for idx, ctx in enumerate(contexts):
                member_key = f"M{idx + 1}"
                user = ctx.user
                match = rationales_by_key.get(member_key, {})
                finish = assigned_finishes.get(user.id)
                finish_text = (
                    f"Add {finish.name} ({', '.join(i.name for i in finish.ingredients)}) - {finish.mechanism_benefit}"
                    if finish
                    else "Standard shared base serving is optimal."
                )
                target_strings = [
                    f"{obs.display_name} ({obs.numeric_value} {obs.unit})"
                    for obs in ctx.abnormals
                ]

                action_text = _rehydrate_member_names(
                    str(match.get("action") or "Metabolic Maintenance & Energy Stability").strip(),
                    member_key_map,
                )
                mechanism_text = _rehydrate_member_names(
                    str(match.get("mechanism") or "Balanced macronutrient pacing supporting metabolic resilience.").strip(),
                    member_key_map,
                )

                rationales.append(
                    IndividualClinicalRationale(
                        member_id=user.id,
                        member_name=user.full_name,
                        targeted_biomarkers=target_strings if target_strings else ["All Biomarkers Within Normal Range"],
                        action=action_text,
                        mechanism=mechanism_text,
                        suggested_custom_finish=finish_text,
                    )
                )

            if not overall_summary:
                overall_summary = (
                    f"Selected '{recipe.title}' tailored via Gemini clinical nutrition analysis."
                )

            self.last_provider_used = "gemini"
            return overall_summary, rationales

        except Exception as exc:
            logger.error(f"Gemini clinical response mapping failed: {exc}. Falling back to deterministic clinical engine.")
            self.last_provider_used = "mock"
            return await self._fallback.generate_clinical_reasoning(recipe, contexts, assigned_finishes)


def _rehydrate_member_names(text: str, member_key_map: Dict[str, Tuple[object, str]]) -> str:
    result = text
    for key in sorted(member_key_map.keys(), key=len, reverse=True):
        _, first_name = member_key_map[key]
        result = re.sub(rf"\b{re.escape(key)}\b", first_name, result)
    return result
