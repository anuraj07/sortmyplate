#!/usr/bin/env python3
"""
Gemini-powered batch recipe generator + deterministic safety/clinical verifier CLI.

Usage examples (run from backend/):
  # Dry-run preview
  GEMINI_API_KEY="your-key" .venv/bin/python3 scripts/generate_recipes_gemini.py \
    --cuisine indian --meal-slot DINNER --diet vegan --count 4 --dry-run

  # Generate balanced recipes across all cuisines, meal slots, and prep times up to 520 total
  GEMINI_API_KEY="your-key" .venv/bin/python3 scripts/generate_recipes_gemini.py \
    --cuisine any --meal-slot ALL --diet mixed --target-total 520 --concurrency 4 --batch-size 8
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import httpx

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import settings
from app.domain.recipes import Recipe, SUPPORTED_CUISINES, normalize_cuisine
from app.services.knowledge_retriever import (
    format_knowledge_for_prompt,
    retrieve_relevant_knowledge,
)
from app.services.recipe_service import DEFAULT_CATALOG_PATH, load_recipes_from_catalog
from app.services.recipe_validator import (
    HIGH_SOLUBLE_FIBER_MIN_G,
    LOW_GLYCEMIC_MAX,
    LOW_SAT_FAT_MAX_G,
    VALID_DIET_TYPES,
    VALID_MEAL_SLOTS,
    validate_recipe_batch,
)

logger = logging.getLogger("generate_recipes_gemini")

TARGET_GENERATION_BIOMARKERS = [
    "FERRITIN",
    "APOB",
    "HBA1C",
    "HS_CRP",
    "VITAMIN_D3",
    "VITAMIN_B12",
    "TSH",
    "URIC_ACID",
]

PREP_TIME_BUCKETS: Tuple[Tuple[str, int, int], ...] = (
    ("quick", 5, 15),
    ("medium", 16, 25),
    ("hearty", 26, 40),
)

MIXED_DIET_CYCLE: Tuple[str, ...] = (
    "vegan",
    "vegan",
    "vegan",
    "vegan",
    "vegetarian",
    "pescatarian",
    "omnivore",
)


def build_generation_prompts(
    *,
    cuisine: str,
    meal_slot: str,
    diet: str,
    count: int,
    existing_recipes: Sequence[Recipe],
    knowledge_context: str,
    prep_time_range: Tuple[int, int] = (10, 35),
) -> Tuple[str, str]:
    diet_compatibility_note = {
        "vegan": '["omnivore", "vegetarian", "vegan", "pescatarian"]',
        "vegetarian": '["omnivore", "vegetarian", "pescatarian"]',
        "pescatarian": '["omnivore", "pescatarian"]',
        "omnivore": '["omnivore"]',
    }[diet]

    cuisine_existing = [r for r in existing_recipes if normalize_cuisine(r.cuisine) == cuisine]
    if len(cuisine_existing) < 10:
        cuisine_existing = list(existing_recipes)
    existing_titles = [r.title for r in cuisine_existing][-120:]
    existing_ids = [r.id for r in cuisine_existing][-120:]

    min_prep, max_prep = prep_time_range

    system_prompt = (
        "You are a clinical culinary nutritionist and recipe architect for SortMyPlate. "
        "Generate culturally authentic, delicious, practical recipes following the exact "
        "Shared-Base + Personalized Custom-Finish architecture.\n"
        "Return ONLY valid JSON matching: {\"recipes\": [Recipe, ...]}.\n"
        "EXACT Recipe JSON Schema (every field is required with these exact keys and types):\n"
        "{\n"
        '  "id": "rcp_<cuisine>_<unique_slug>",\n'
        '  "title": "Human-readable dish title",\n'
        '  "description": "1-2 sentence appetizing summary of flavors and clinical benefits",\n'
        '  "cuisine": "indian" | "mediterranean" | "asian" | "mexican" | "american",\n'
        '  "meal_slots": ["DINNER"],\n'
        '  "diet_types": ["omnivore", "vegetarian", "vegan", "pescatarian"],\n'
        '  "prep_time_minutes": 20,\n'
        '  "difficulty": "EASY" | "MEDIUM",\n'
        '  "calories": 420,\n'
        '  "protein_g": 20.0,\n'
        '  "net_carbs_g": 42.0,\n'
        '  "fat_g": 12.0,\n'
        '  "fiber_g": 13.0,\n'
        '  "saturated_fat_g": 1.6,\n'
        '  "glycemic_load": 7.2,\n'
        '  "base_allergens": [],\n'
        '  "base_ingredients": [\n'
        '    {"name": "Ingredient Name", "amount": "140", "unit": "g", "allergens": [], "tags": ["high_soluble_fiber"]}\n'
        '  ],\n'
        '  "prep_instructions": ["Step 1...", "Step 2...", "Step 3..."],\n'
        '  "custom_finishes": [\n'
        '    {\n'
        '      "for_biomarker": "FERRITIN",\n'
        '      "name": "Topping Name",\n'
        '      "ingredients": [{"name": "Fresh Lime Juice", "amount": "15", "unit": "mL", "allergens": [], "tags": ["ascorbic_acid_enhancer"]}],\n'
        '      "mechanism_benefit": "Clinical mechanism explanation."\n'
        '    },\n'
        '    {"for_biomarker": "APOB", "name": "...", "ingredients": [...], "mechanism_benefit": "..."},\n'
        '    {"for_biomarker": "HBA1C", "name": "...", "ingredients": [...], "mechanism_benefit": "..."},\n'
        '    {"for_biomarker": "HS_CRP", "name": "...", "ingredients": [...], "mechanism_benefit": "..."}\n'
        '  ],\n'
        '  "is_low_saturated_fat": true,\n'
        '  "is_low_glycemic": true,\n'
        '  "is_high_soluble_fiber": true,\n'
        '  "is_rich_iron": true,\n'
        '  "is_high_omega3": false,\n'
        '  "is_anti_inflammatory": true,\n'
        '  "is_low_purine": true\n'
        "}\n"
        "IMPORTANT: Every ingredient `amount` MUST be a JSON string (e.g. \"140\", \"15\"), NOT a number.\n"
        "Strict Safety & Clinical Consistency Rules:\n"
        "1. id: unique snake_case string starting with 'rcp_<cuisine>_'.\n"
        "2. meal_slots: list containing the requested slot (and optionally 1 more closely fitting slot from ['BREAKFAST', 'LUNCH', 'DINNER', 'SNACK']).\n"
        "3. diet_types: accurate list matching ingredients:\n"
        "   - 'vegan' recipes MUST NOT contain meat, poultry, fish, shellfish, dairy (milk, paneer, yogurt, ghee, butter, cheese), eggs, or honey.\n"
        "   - 'vegetarian' recipes MUST NOT contain meat, poultry, fish, or shellfish.\n"
        "   - 'pescatarian' recipes MUST NOT contain land meat or poultry.\n"
        "4. base_allergens: MUST declare EVERY allergen present in base_ingredients AND custom_finishes:\n"
        "   - dairy (milk, paneer, yogurt, ghee, butter, cheese, cream, whey)\n"
        "   - gluten (wheat, barley, rye, farro, spelt, seitan, couscous, soy sauce)\n"
        "   - peanuts (peanut, groundnut)\n"
        "   - tree nuts (almond, cashew, walnut, pecan, pistachio, hazelnut, pine nut)\n"
        "   - soy (tofu, tempeh, edamame, miso, tamari, soy)\n"
        "   - shellfish (shrimp, prawn, crab, lobster, clam, mussel, oyster, scallop)\n"
        "   - fish (salmon, tuna, cod, mackerel, sardine, anchovy, trout)\n"
        "   - egg (egg, mayonnaise)\n"
        "   - sesame (sesame, tahini)\n"
        "   Prefer allergen-free bases (base_allergens: []) when natural for the dish, or declare allergens explicitly.\n"
        "5. Macro & calorie sanity: all numeric values >= 0, calories > 0 (integer), saturated_fat_g <= fat_g, "
        "and calories closely matches 4*protein_g + 4*net_carbs_g + 9*fat_g + 2*fiber_g.\n"
        f"6. Clinical flag exact consistency:\n"
        f"   - is_low_saturated_fat MUST equal (saturated_fat_g <= {LOW_SAT_FAT_MAX_G})\n"
        f"   - is_low_glycemic MUST equal (glycemic_load <= {LOW_GLYCEMIC_MAX})\n"
        f"   - is_high_soluble_fiber MUST equal (fiber_g >= {HIGH_SOLUBLE_FIBER_MIN_G})\n"
        "   - is_low_purine MUST be false if recipe uses meat, poultry, organ meats, anchovies, sardines, mackerel, herring, salmon, tuna, or shellfish.\n"
        "7. custom_finishes: MUST include at least all 4 core markers ['FERRITIN', 'APOB', 'HBA1C', 'HS_CRP'] "
        "(and may also include 'VITAMIN_D3', 'VITAMIN_B12', 'TSH', 'URIC_ACID'). "
        "Use allergen-free finishing ingredients (pumpkin seeds, sunflower seeds, ground flaxseed, chia seeds, hemp hearts, avocado, lemon/lime, herbs, spices, olive oil, vinegar) — "
        "NEVER put walnuts, almonds, cashews, sesame/tahini, dairy, or soy in custom_finishes unless also declared in base_allergens.\n"
    )

    user_prompt = (
        f"Generate exactly {count} distinct, culturally authentic {cuisine.title()} recipe(s) "
        f"for meal slot '{meal_slot}' with prep_time_minutes strictly between {min_prep} and {max_prep} minutes.\n"
        f"Target diet '{diet}' (use diet_types={diet_compatibility_note}).\n"
        "Ensure each recipe is a distinct regional/traditional dish or creative culinary preparation—vary proteins, grains, legumes, vegetables, spices, and cooking techniques.\n"
        f"Avoid reusing any of these existing IDs: {json.dumps(existing_ids)}\n"
        f"Avoid duplicating any of these existing titles: {json.dumps(existing_titles)}\n\n"
        "Clinical Nutrition Knowledge Rules (RAG Context):\n"
        f"{knowledge_context}"
    )
    return system_prompt, user_prompt


async def call_gemini_generate_recipes(
    *,
    api_key: str,
    model: str,
    base_url: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.75,
    max_retries: int = 2,
    timeout: float = 120.0,
    max_output_tokens: int = 32768,
    fallback_models: Sequence[str] = (
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3-flash-preview",
        "gemini-flash-latest",
    ),
) -> List[Dict[str, Any]]:
    """
    Calls Gemini generateContent with strict JSON mode, exponential backoff on
    rate limits / 5xx, and automatic fallback across alternative Flash models
    when the primary model returns 503/429.
    """
    if not api_key.strip():
        raise ValueError("GEMINI_API_KEY is required to generate recipes.")

    models_to_try: List[str] = []
    for m in [model, *fallback_models]:
        cleaned_m = m.strip()
        if cleaned_m and cleaned_m not in models_to_try:
            models_to_try.append(cleaned_m)

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "maxOutputTokens": max_output_tokens,
        },
    }

    last_error: Optional[Exception] = None
    for candidate_model in models_to_try:
        endpoint = f"{base_url.rstrip('/')}/models/{candidate_model}:generateContent"
        for attempt in range(max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(
                        endpoint,
                        headers={
                            "x-goog-api-key": api_key.strip(),
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )

                if response.status_code == 200:
                    raw_data = response.json()
                    candidates = raw_data.get("candidates") or []
                    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
                    text_chunks = [
                        p.get("text", "")
                        for p in parts
                        if isinstance(p, dict) and not p.get("thought") and p.get("text")
                    ]
                    text_content = "\n".join(text_chunks).strip()
                    if "```json" in text_content:
                        text_content = text_content.split("```json", 1)[1].split("```", 1)[0].strip()
                    elif "```" in text_content:
                        text_content = text_content.split("```", 1)[1].split("```", 1)[0].strip()

                    parsed = json.loads(text_content)
                    if isinstance(parsed, dict) and isinstance(parsed.get("recipes"), list):
                        return parsed["recipes"]
                    if isinstance(parsed, list):
                        return parsed
                    raise ValueError("Gemini JSON response did not contain a 'recipes' list.")

                if response.status_code in (429, 500, 502, 503, 504):
                    if attempt < max_retries:
                        retry_after = response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            delay = float(retry_after)
                        elif response.status_code == 429:
                            delay = 15.0 * (attempt + 1)
                        else:
                            delay = min(12.0, 3.0 * (attempt + 1))
                        logger.warning(
                            "Gemini (%s) error %s. Retrying in %.1fs...",
                            candidate_model,
                            response.status_code,
                            delay,
                        )
                        await asyncio.sleep(delay)
                        continue
                    last_error = RuntimeError(f"Gemini API error {response.status_code} ({candidate_model}): {response.text[:250]}")
                    logger.warning("Switching from overloaded/rate-limited model %s...", candidate_model)
                    break

                if response.status_code == 404:
                    last_error = RuntimeError(f"Gemini model not found ({candidate_model}): {response.text[:200]}")
                    break

                raise RuntimeError(f"Gemini API error {response.status_code}: {response.text[:400]}")

            except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
                last_error = exc
                if attempt < max_retries:
                    delay = min(8.0, 2.0 ** attempt)
                    logger.warning("Gemini (%s) request error (%s). Retrying in %.1fs...", candidate_model, exc, delay)
                    await asyncio.sleep(delay)
                    continue
                break

    if last_error:
        raise last_error
    return []


def _choose_next_cell(
    recipes: Sequence[Recipe],
    cuisines_cycle: Sequence[str],
    slots_cycle: Sequence[str],
    offset: int,
) -> Tuple[str, str, Tuple[str, int, int]]:
    """
    Pick the (cuisine, meal_slot) pair with the fewest existing recipes
    and select the least-represented prep-time bucket for that cell.
    """
    cell_counts: Dict[Tuple[str, str], int] = {
        (c, s): 0 for c in cuisines_cycle for s in slots_cycle
    }
    bucket_counts: Dict[Tuple[str, str, str], int] = {
        (c, s, b_name): 0
        for c in cuisines_cycle
        for s in slots_cycle
        for b_name, _, _ in PREP_TIME_BUCKETS
    }

    for r in recipes:
        rc = normalize_cuisine(r.cuisine)
        if rc not in cuisines_cycle:
            continue
        b_name = (
            "quick"
            if r.prep_time_minutes <= 15
            else "medium"
            if r.prep_time_minutes <= 25
            else "hearty"
        )
        for rs in r.meal_slots:
            if rs in slots_cycle:
                cell_counts[(rc, rs)] = cell_counts.get((rc, rs), 0) + 1
                bucket_counts[(rc, rs, b_name)] = bucket_counts.get((rc, rs, b_name), 0) + 1

    ordered_cells = sorted(
        cell_counts.keys(),
        key=lambda k: (cell_counts[k], k[0], k[1]),
    )
    target_c, target_s = ordered_cells[offset % min(len(ordered_cells), 5)]
    best_bucket = min(
        PREP_TIME_BUCKETS,
        key=lambda b: (bucket_counts[(target_c, target_s, b[0])], b[1]),
    )
    return target_c, target_s, best_bucket


def _normalize_raw_recipe_types(raw: Any) -> Any:
    if not isinstance(raw, dict):
        return raw
    item = dict(raw)
    if isinstance(item.get("calories"), float):
        item["calories"] = int(round(item["calories"]))
    if isinstance(item.get("prep_time_minutes"), float):
        item["prep_time_minutes"] = int(round(item["prep_time_minutes"]))
    for ing_list_key in ("base_ingredients",):
        ings = item.get(ing_list_key)
        if isinstance(ings, list):
            for ing in ings:
                if isinstance(ing, dict) and isinstance(ing.get("amount"), (int, float)):
                    ing["amount"] = str(ing["amount"])
    finishes = item.get("custom_finishes")
    if isinstance(finishes, list):
        for fin in finishes:
            if isinstance(fin, dict) and isinstance(fin.get("ingredients"), list):
                for ing in fin["ingredients"]:
                    if isinstance(ing, dict) and isinstance(ing.get("amount"), (int, float)):
                        ing["amount"] = str(ing["amount"])
    return item


def _persist_accepted_recipes(output_path: Path, accepted_chunk: Sequence[Recipe]) -> int:
    if not accepted_chunk:
        return len(load_recipes_from_catalog(output_path)) if output_path.exists() else 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base_to_write = load_recipes_from_catalog(output_path) if output_path.exists() else []
    existing_ids = {r.id for r in base_to_write}
    new_items = [r for r in accepted_chunk if r.id not in existing_ids]
    merged = base_to_write + new_items
    serialized = [r.model_dump(mode="json") for r in merged]
    tmp_path = output_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(serialized, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(output_path)
    return len(merged)


async def generate_and_verify_recipes(
    *,
    cuisine: str,
    meal_slot: str,
    diet: str,
    count: int,
    output_path: Path,
    dry_run: bool = False,
    temperature: float = 0.75,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    catalog_for_dedup: Path = DEFAULT_CATALOG_PATH,
    batch_size: int = 5,
    concurrency: int = 1,
    target_total: Optional[int] = None,
    prep_bucket: str = "rotate",
    delay_seconds: float = 0.0,
    rotate_models: bool = False,
) -> Tuple[List[Recipe], List[Tuple[str, List[str]]]]:
    norm_cuisine = normalize_cuisine(cuisine)
    cuisines_cycle = (
        [c for c in SUPPORTED_CUISINES if c != "any"]
        if norm_cuisine == "any"
        else [norm_cuisine]
    )

    slot_upper = meal_slot.strip().upper()
    slots_cycle = (
        sorted(VALID_MEAL_SLOTS) if slot_upper == "ALL" else [slot_upper]
    )
    if any(s not in VALID_MEAL_SLOTS for s in slots_cycle):
        raise ValueError(f"Unsupported meal_slot '{meal_slot}'.")

    diet_lower = diet.strip().lower()
    if diet_lower != "mixed" and diet_lower not in VALID_DIET_TYPES:
        raise ValueError(f"Unsupported diet '{diet}'. Allowed: {sorted(VALID_DIET_TYPES)} or 'mixed'")

    existing_recipes: List[Recipe] = []
    if output_path.exists():
        existing_recipes = load_recipes_from_catalog(output_path)
    elif catalog_for_dedup.exists():
        existing_recipes = load_recipes_from_catalog(catalog_for_dedup)

    if target_total is not None:
        needed = max(0, target_total - len(existing_recipes))
        if needed == 0:
            logger.info("Catalog already has %d recipes (>= target %d).", len(existing_recipes), target_total)
            return [], []
    else:
        needed = max(0, count)

    knowledge_entries = retrieve_relevant_knowledge(
        biomarker_codes=TARGET_GENERATION_BIOMARKERS,
        top_k=len(TARGET_GENERATION_BIOMARKERS),
    )
    knowledge_context = format_knowledge_for_prompt(knowledge_entries, compact=False)

    resolved_key = (api_key if api_key is not None else settings.GEMINI_API_KEY).strip()
    resolved_model = (model if model is not None else settings.GEMINI_MODEL).strip() or "gemini-2.5-flash"
    resolved_url = (base_url if base_url is not None else settings.GEMINI_BASE_URL).strip()

    all_accepted: List[Recipe] = []
    all_rejected: List[Tuple[str, List[str]]] = []
    running_existing = list(existing_recipes)
    lock = asyncio.Lock()

    bucket_map = {b[0]: b for b in PREP_TIME_BUCKETS}

    model_rotation = (
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
    )

    async def _run_chunk(chunk_idx: int, chunk_count: int) -> None:
        if delay_seconds > 0 and chunk_idx > 0:
            await asyncio.sleep(delay_seconds)
        async with lock:
            if target_total is not None and len(running_existing) >= target_total:
                return
            if prep_bucket in bucket_map:
                target_cuisine = cuisines_cycle[chunk_idx % len(cuisines_cycle)]
                target_slot = slots_cycle[chunk_idx % len(slots_cycle)]
                b_info = bucket_map[prep_bucket]
            else:
                target_cuisine, target_slot, b_info = _choose_next_cell(
                    running_existing, cuisines_cycle, slots_cycle, offset=chunk_idx
                )
            target_diet = (
                MIXED_DIET_CYCLE[chunk_idx % len(MIXED_DIET_CYCLE)]
                if diet_lower == "mixed"
                else diet_lower
            )
            snapshot_existing = list(running_existing)

        system_prompt, user_prompt = build_generation_prompts(
            cuisine=target_cuisine,
            meal_slot=target_slot,
            diet=target_diet,
            count=chunk_count,
            existing_recipes=snapshot_existing,
            knowledge_context=knowledge_context,
            prep_time_range=(b_info[1], b_info[2]),
        )

        chunk_model = (
            model_rotation[chunk_idx % len(model_rotation)]
            if rotate_models
            else resolved_model
        )
        try:
            raw_candidates = await call_gemini_generate_recipes(
                api_key=resolved_key,
                model=chunk_model,
                base_url=resolved_url,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
            )
        except Exception as exc:
            logger.error("Chunk %d (%s/%s/%s) failed: %s", chunk_idx, target_cuisine, target_slot, b_info[0], exc)
            return

        async with lock:
            normalized_candidates = [_normalize_raw_recipe_types(c) for c in raw_candidates]
            accepted, rejected = validate_recipe_batch(
                normalized_candidates,
                existing_recipes=running_existing,
                strict_flags=True,
                require_core_finishes=True,
            )
            if target_total is not None:
                room = max(0, target_total - len(running_existing))
                accepted = accepted[:room]

            all_accepted.extend(accepted)
            all_rejected.extend(rejected)
            running_existing.extend(accepted)

            total_now = len(running_existing)
            if not dry_run and accepted:
                total_now = _persist_accepted_recipes(output_path, accepted)

            logger.info(
                "Chunk %d [%s | %s | %s (%d-%dm) | %s]: +%d accepted, %d rejected -> total %d",
                chunk_idx,
                target_cuisine,
                target_slot,
                b_info[0],
                b_info[1],
                b_info[2],
                target_diet,
                len(accepted),
                len(rejected),
                total_now,
            )

    safe_batch_size = max(1, batch_size)
    safe_concurrency = max(1, concurrency)

    if target_total is not None:
        # Loop in waves until we reach target_total (with safety cap on waves)
        chunk_idx = 0
        max_waves = max(10, (needed // safe_batch_size) * 3 + 10)
        wave = 0
        while len(running_existing) < target_total and wave < max_waves:
            remaining_needed = target_total - len(running_existing)
            wave_tasks = []
            # Over-request slightly only if close to target? No, exact chunk_count capped by room
            chunks_this_wave = min(
                safe_concurrency,
                max(1, (remaining_needed + safe_batch_size - 1) // safe_batch_size),
            )
            for _ in range(chunks_this_wave):
                chunk_count = min(safe_batch_size, max(1, remaining_needed))
                wave_tasks.append(_run_chunk(chunk_idx, chunk_count))
                chunk_idx += 1
            await asyncio.gather(*wave_tasks)
            wave += 1
    else:
        tasks = []
        remaining = needed
        chunk_idx = 0
        sem = asyncio.Semaphore(safe_concurrency)

        async def _bounded_chunk(idx: int, c_count: int) -> None:
            async with sem:
                await _run_chunk(idx, c_count)

        while remaining > 0:
            c_count = min(remaining, safe_batch_size)
            tasks.append(_bounded_chunk(chunk_idx, c_count))
            chunk_idx += 1
            remaining -= c_count
        await asyncio.gather(*tasks)

    return all_accepted, all_rejected


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate and deterministically verify SortMyPlate recipes using Gemini."
    )
    parser.add_argument(
        "--cuisine",
        default="mediterranean",
        choices=["any", "indian", "mediterranean", "asian", "mexican", "american"],
        help="Target cuisine (or 'any' to rotate across supported cuisines).",
    )
    parser.add_argument(
        "--meal-slot",
        default="DINNER",
        choices=["BREAKFAST", "LUNCH", "DINNER", "SNACK", "ALL"],
        help="Target meal slot (or 'ALL' to rotate).",
    )
    parser.add_argument(
        "--diet",
        default="vegan",
        choices=["omnivore", "vegetarian", "vegan", "pescatarian", "mixed"],
        help="Minimum diet compatibility for generated recipes (or 'mixed' across diets).",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=3,
        help="Number of recipes to request from Gemini (ignored if --target-total is set).",
    )
    parser.add_argument(
        "--target-total",
        type=int,
        default=None,
        help="Keep generating verified recipes until catalog reaches at least this total count.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=5,
        help="Recipes requested per Gemini API call.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Maximum parallel Gemini API calls.",
    )
    parser.add_argument(
        "--prep-bucket",
        default="rotate",
        choices=["rotate", "quick", "medium", "hearty"],
        help="Prep-time bracket ('quick' 5-15m, 'medium' 16-25m, 'hearty' 26-40m, or 'rotate').",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="JSON catalog file to append verified recipes into.",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.75,
        help="Gemini sampling temperature.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional Gemini model override (defaults to settings.GEMINI_MODEL).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Seconds to pause before each chunk to avoid RPM rate limits.",
    )
    parser.add_argument(
        "--rotate-models",
        action="store_true",
        help="Rotate primary Flash model across chunks to distribute RPM quota.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and verify recipes without writing to the output JSON file.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args(argv)

    accepted, rejected = asyncio.run(
        generate_and_verify_recipes(
            cuisine=args.cuisine,
            meal_slot=args.meal_slot,
            diet=args.diet,
            count=args.count,
            output_path=args.output,
            dry_run=args.dry_run,
            temperature=args.temperature,
            model=args.model,
            batch_size=args.batch_size,
            concurrency=args.concurrency,
            target_total=args.target_total,
            prep_bucket=args.prep_bucket,
            delay_seconds=args.delay,
            rotate_models=args.rotate_models,
        )
    )

    print(f"Accepted: {len(accepted)} | Rejected: {len(rejected)} | Dry-run: {args.dry_run}")
    for r in accepted[:20]:
        print(f"  [PASS] {r.id} - {r.title} ({r.cuisine}, {r.meal_slots}, {r.prep_time_minutes}m)")
    if len(accepted) > 20:
        print(f"  ... and {len(accepted) - 20} more accepted recipes.")
    for label, errs in rejected[:20]:
        print(f"  [FAIL] {label}: {'; '.join(errs)}")
    if len(rejected) > 20:
        print(f"  ... and {len(rejected) - 20} more rejected recipes.")
    if not args.dry_run and accepted:
        print(f"Saved {len(accepted)} verified recipe(s) to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
