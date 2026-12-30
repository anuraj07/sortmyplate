import json
from pathlib import Path
import httpx
import pytest
from app.core.config import settings
from app.domain.biomarkers import BiomarkerObservation, BiomarkerStatus, ReferenceInterval
from app.domain.recipes import CustomFinish, Ingredient, Recipe
from app.services.consensus_engine import MemberProfileContext
from app.services.knowledge_retriever import (
    format_knowledge_for_prompt,
    retrieve_relevant_knowledge,
)
from app.services.llm.gemini_provider import GeminiProvider
from app.services.recipe_service import DEFAULT_CATALOG_PATH, RecipeService, recipe_service
from app.services.recipe_validator import validate_recipe, validate_recipe_batch
from scripts.generate_recipes_gemini import generate_and_verify_recipes


def _make_valid_recipe_dict(
    recipe_id: str = "rcp_indian_test_chana_bowl",
    title: str = "Test Spiced Kala Chana & Spinach Bowl",
) -> dict:
    return {
        "id": recipe_id,
        "title": title,
        "description": "High-fiber spiced black chickpea bowl with wilted spinach and lemon.",
        "cuisine": "indian",
        "meal_slots": ["LUNCH", "DINNER"],
        "diet_types": ["omnivore", "vegetarian", "vegan", "pescatarian"],
        "prep_time_minutes": 20,
        "difficulty": "EASY",
        "calories": 420,
        "protein_g": 20.0,
        "net_carbs_g": 42.0,
        "fat_g": 12.0,
        "fiber_g": 13.0,
        "saturated_fat_g": 1.6,
        "glycemic_load": 7.2,
        "base_allergens": [],
        "base_ingredients": [
            {
                "name": "Simmered Black Chickpeas (Kala Chana)",
                "amount": "140",
                "unit": "g",
                "allergens": [],
                "tags": ["high_soluble_fiber", "iron_rich"],
            },
            {
                "name": "Wilted Baby Spinach",
                "amount": "80",
                "unit": "g",
                "allergens": [],
                "tags": ["iron_rich", "folate"],
            },
            {
                "name": "Extra Virgin Olive Oil",
                "amount": "10",
                "unit": "mL",
                "allergens": [],
                "tags": ["polyphenol_rich"],
            },
        ],
        "prep_instructions": [
            "Simmer cooked black chickpeas with cumin, turmeric, and ginger.",
            "Fold in baby spinach until wilted and drizzle with olive oil.",
        ],
        "custom_finishes": [
            {
                "for_biomarker": "FERRITIN",
                "name": "Fresh Lime & Cilantro Splash",
                "ingredients": [{"name": "Fresh Lime Juice", "amount": "15", "unit": "mL", "allergens": [], "tags": ["ascorbic_acid_enhancer"]}],
                "mechanism_benefit": "Vitamin C boosts non-heme chickpea and spinach iron uptake.",
            },
            {
                "for_biomarker": "APOB",
                "name": "Roasted Flax & Pepita Podi",
                "ingredients": [{"name": "Ground Golden Flaxseed", "amount": "12", "unit": "g", "allergens": [], "tags": ["soluble_fiber"]}],
                "mechanism_benefit": "Soluble mucilage fiber traps intestinal bile acids to reduce ApoB.",
            },
            {
                "for_biomarker": "HBA1C",
                "name": "Toasted Fenugreek Tempering",
                "ingredients": [{"name": "Toasted Fenugreek Seeds", "amount": "4", "unit": "g", "allergens": [], "tags": ["insulin_sensitizer"]}],
                "mechanism_benefit": "Galactomannan fiber and 4-hydroxyisoleucine blunt post-meal glucose.",
            },
            {
                "for_biomarker": "HS_CRP",
                "name": "Turmeric Black-Pepper Drizzle",
                "ingredients": [{"name": "Black Pepper & Turmeric Oil", "amount": "8", "unit": "mL", "allergens": [], "tags": ["curcumin", "piperine"]}],
                "mechanism_benefit": "Curcumin and piperine downregulate NF-kB inflammatory cytokines.",
            },
        ],
        "is_low_saturated_fat": True,
        "is_low_glycemic": True,
        "is_high_soluble_fiber": True,
        "is_rich_iron": True,
        "is_high_omega3": False,
        "is_anti_inflammatory": True,
        "is_low_purine": True,
    }


def test_externalized_catalog_loads_cleanly():
    assert DEFAULT_CATALOG_PATH.exists()
    service = RecipeService()
    all_recipes = service.get_all_recipes()
    assert len(all_recipes) >= 51
    assert len(recipe_service.get_all_recipes()) == len(all_recipes)

    # Backward-compatible filtering still works
    vegan_indian_breakfasts = service.find_eligible_recipes(
        banned_allergens={"peanuts"},
        required_diet_types={"vegan"},
        meal_slot="BREAKFAST",
        max_prep_time=25,
        preferred_cuisine="indian",
    )
    assert len(vegan_indian_breakfasts) >= 1
    assert all(r.cuisine == "indian" for r in vegan_indian_breakfasts)

    # Validate all catalog recipes pass schema, allergen, diet, calorie, and core finish checks
    for recipe in all_recipes:
        result = validate_recipe(recipe, strict_flags=False, require_core_finishes=True)
        assert result.valid, f"Catalog recipe {recipe.id} failed validation: {result.errors}"


def test_validator_rejects_hidden_allergens_and_diet_contradictions():
    # 1. Hidden dairy (paneer) with empty base_allergens + vegan claim
    paneer_recipe = _make_valid_recipe_dict("rcp_bad_paneer", "Spinach Paneer Bowl")
    paneer_recipe["base_ingredients"].append(
        {"name": "Cubed Fresh Paneer", "amount": "80", "unit": "g", "allergens": [], "tags": []}
    )
    res_paneer = validate_recipe(paneer_recipe)
    assert not res_paneer.valid
    assert any("dairy" in err.lower() for err in res_paneer.errors)
    assert any("vegan" in err.lower() for err in res_paneer.errors)

    # 2. Hidden tree nuts (cashews) with base_allergens=[]
    cashew_recipe = _make_valid_recipe_dict("rcp_bad_cashew", "Creamy Cashew Lentil Curry")
    cashew_recipe["diet_types"] = ["vegan", "vegetarian", "omnivore", "pescatarian"]
    cashew_recipe["base_ingredients"].append(
        {"name": "Soaked Raw Cashews", "amount": "25", "unit": "g", "allergens": [], "tags": []}
    )
    res_cashew = validate_recipe(cashew_recipe)
    assert not res_cashew.valid
    assert any("tree nuts" in err.lower() for err in res_cashew.errors)

    # 3. Honey in vegan recipe
    honey_recipe = _make_valid_recipe_dict("rcp_bad_honey", "Honey Glazed Chickpeas")
    honey_recipe["base_ingredients"].append(
        {"name": "Raw Wildflower Honey", "amount": "10", "unit": "g", "allergens": [], "tags": []}
    )
    res_honey = validate_recipe(honey_recipe)
    assert not res_honey.valid
    assert any("vegan" in err.lower() for err in res_honey.errors)

    # 4. Hidden allergen in custom_finish not listed in base_allergens
    tahini_finish_recipe = _make_valid_recipe_dict("rcp_bad_finish_sesame", "Chickpea Bowl With Hidden Tahini")
    tahini_finish_recipe["custom_finishes"][0]["ingredients"].append(
        {"name": "Roasted Sesame Tahini", "amount": "10", "unit": "g", "allergens": [], "tags": []}
    )
    res_finish = validate_recipe(tahini_finish_recipe)
    assert not res_finish.valid
    assert any("sesame" in err.lower() for err in res_finish.errors)

    # 5. Safe compounds (coconut milk, buckwheat, eggplant, sunflower seed butter) must NOT trigger false positives
    safe_compounds_recipe = _make_valid_recipe_dict("rcp_safe_compounds", "Buckwheat Coconut Eggplant Bowl")
    safe_compounds_recipe["base_ingredients"] = [
        {"name": "Toasted Buckwheat Groats", "amount": "100", "unit": "g", "allergens": [], "tags": []},
        {"name": "Roasted Sicilian Eggplant", "amount": "120", "unit": "g", "allergens": [], "tags": []},
        {"name": "Light Coconut Milk", "amount": "60", "unit": "mL", "allergens": [], "tags": []},
        {"name": "Sunflower Seed Butter Drizzle", "amount": "15", "unit": "g", "allergens": [], "tags": []},
    ]
    res_safe = validate_recipe(safe_compounds_recipe)
    assert res_safe.valid, f"Safe plant compounds triggered false positives: {res_safe.errors}"


def test_validator_macro_and_clinical_flag_consistency():
    # 1. Calorie mismatch (120 kcal reported vs ~420 kcal from macros)
    bad_cal = _make_valid_recipe_dict("rcp_bad_cal", "Calorie Hallucination Bowl")
    bad_cal["calories"] = 120
    res_cal = validate_recipe(bad_cal)
    assert not res_cal.valid
    assert any("calorie sanity" in err.lower() for err in res_cal.errors)

    # 2. Saturated fat exceeds total fat
    bad_fat = _make_valid_recipe_dict("rcp_bad_satfat", "Impossible SatFat Bowl")
    bad_fat["fat_g"] = 5.0
    bad_fat["saturated_fat_g"] = 8.0
    res_fat = validate_recipe(bad_fat)
    assert not res_fat.valid
    assert any("saturated_fat_g" in err.lower() for err in res_fat.errors)

    # 3. Clinical flag mismatch against ConsensusEngine numeric thresholds
    bad_flags = _make_valid_recipe_dict("rcp_bad_flags", "Misflagged Bowl")
    bad_flags["saturated_fat_g"] = 6.0  # > 4.0 -> is_low_saturated_fat cannot be True
    bad_flags["glycemic_load"] = 14.0   # > 10.0 -> is_low_glycemic cannot be True
    bad_flags["fiber_g"] = 4.0          # < 8.0 -> is_high_soluble_fiber cannot be True
    res_flags = validate_recipe(bad_flags)
    assert not res_flags.valid
    assert any("is_low_saturated_fat" in err for err in res_flags.errors)
    assert any("is_low_glycemic" in err for err in res_flags.errors)
    assert any("is_high_soluble_fiber" in err for err in res_flags.errors)

    # 4. High-purine ingredient with is_low_purine=True
    bad_purine = _make_valid_recipe_dict("rcp_bad_purine", "Sardine Lentil Bowl")
    bad_purine["diet_types"] = ["omnivore", "pescatarian"]
    bad_purine["base_allergens"] = ["fish"]
    bad_purine["base_ingredients"].append(
        {"name": "Grilled Atlantic Sardines", "amount": "90", "unit": "g", "allergens": ["fish"], "tags": []}
    )
    res_purine = validate_recipe(bad_purine)
    assert not res_purine.valid
    assert any("is_low_purine" in err for err in res_purine.errors)

    # 5. Duplicate ID / title rejected in batch validation
    valid_a = _make_valid_recipe_dict("rcp_unique_1", "Unique Harvest Bowl")
    dup_title = _make_valid_recipe_dict("rcp_unique_2", "unique  harvest bowl")
    accepted, rejected = validate_recipe_batch([valid_a, dup_title])
    assert len(accepted) == 1
    assert len(rejected) == 1
    assert any("duplicate recipe title" in e.lower() for e in rejected[0][1])


@pytest.mark.asyncio
async def test_mocked_gemini_batch_generation_and_verification(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-batch-key")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")

    valid_generated = _make_valid_recipe_dict(
        recipe_id="rcp_mediterranean_mock_fennel_lentil",
        title="Mocked Fennel & White Bean Citrus Bowl",
    )
    valid_generated["cuisine"] = "mediterranean"

    invalid_generated = _make_valid_recipe_dict(
        recipe_id="rcp_mediterranean_invalid_ghee",
        title="Mocked Unsafe Vegan Ghee Bowl",
    )
    invalid_generated["cuisine"] = "mediterranean"
    invalid_generated["base_ingredients"].append(
        {"name": "Clarified Butter Ghee", "amount": "15", "unit": "g", "allergens": [], "tags": []}
    )

    captured_requests = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)
            self.headers = {}

        def json(self) -> dict:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, json=None):
            captured_requests.append((url, headers, json))
            return _FakeResponse(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json_module.dumps(
                                            {"recipes": [valid_generated, invalid_generated]}
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

    json_module = json
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    output_file = tmp_path / "generated_catalog.json"

    # Dry-run verifies without writing output file
    accepted_dry, rejected_dry = await generate_and_verify_recipes(
        cuisine="mediterranean",
        meal_slot="DINNER",
        diet="vegan",
        count=2,
        output_path=output_file,
        dry_run=True,
    )
    assert len(accepted_dry) == 1
    assert len(rejected_dry) == 1
    assert not output_file.exists()

    # Non-dry-run persists ONLY the verified recipe
    accepted, rejected = await generate_and_verify_recipes(
        cuisine="mediterranean",
        meal_slot="DINNER",
        diet="vegan",
        count=2,
        output_path=output_file,
        dry_run=False,
    )
    assert len(accepted) == 1
    assert accepted[0].id == "rcp_mediterranean_mock_fennel_lentil"
    assert len(rejected) == 1
    assert output_file.exists()

    saved_recipes = RecipeService(catalog_path=output_file).get_all_recipes()
    assert len(saved_recipes) == 1
    assert saved_recipes[0].id == "rcp_mediterranean_mock_fennel_lentil"

    # Verify RAG knowledge was injected into the generation prompt
    assert len(captured_requests) == 2
    sent_payload = captured_requests[0][2]
    assert sent_payload["generationConfig"]["responseMimeType"] == "application/json"
    user_text = sent_payload["contents"][0]["parts"][0]["text"]
    assert "Clinical Nutrition Knowledge Rules" in user_text
    assert "APOB" in user_text
    assert "FERRITIN" in user_text


@pytest.mark.asyncio
async def test_rag_knowledge_retrieval_and_gemini_provider_injection(monkeypatch):
    snippets = retrieve_relevant_knowledge(
        biomarker_codes=["APOB", "FERRITIN"],
        query_tags=["soluble_fiber", "ascorbic_acid_enhancer"],
        top_k=3,
    )
    assert len(snippets) >= 2
    codes = {s["biomarker_code"] for s in snippets}
    assert "APOB" in codes
    assert "FERRITIN" in codes
    formatted = format_knowledge_for_prompt(snippets, compact=True)
    assert "APOB" in formatted and "FERRITIN" in formatted

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-rag-key")
    captured_payloads = []

    class _FakeResponse:
        def __init__(self, payload: dict):
            self.status_code = 200
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self) -> dict:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, headers=None, json=None):
            captured_payloads.append(json)
            return _FakeResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json_module.dumps(
                                            {
                                                "overall_summary": "Targeted meal for M1.",
                                                "individual_rationales": [
                                                    {
                                                        "member_key": "M1",
                                                        "action": "Lower ApoB",
                                                        "mechanism": "For M1, soluble fiber traps bile acids.",
                                                    }
                                                ],
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

    json_module = json
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    class _StubUser:
        id = "usr_rag_1"
        full_name = "Priya Nair"
        email = "priya.secret@gmail.com"
        diet_preference = "vegan"

    recipe = Recipe.model_validate(_make_valid_recipe_dict())
    obs = BiomarkerObservation(
        code="APOB",
        loinc_code="1884-6",
        display_name="Apolipoprotein B",
        category="Lipid Panel",
        numeric_value=115.0,
        unit="mg/dL",
        reference_interval=ReferenceInterval(low=40, high=90),
        status=BiomarkerStatus.HIGH,
    )
    finish = CustomFinish(
        for_biomarker="APOB",
        name="Flax Podi",
        ingredients=[Ingredient(name="Flax", amount="12", unit="g", tags=["soluble_fiber"])],
        mechanism_benefit="Traps bile acids.",
    )

    provider = GeminiProvider()
    summary, _ = await provider.generate_clinical_reasoning(
        recipe=recipe,
        contexts=[MemberProfileContext(_StubUser(), [obs])],
        assigned_finishes={"usr_rag_1": finish},
    )
    assert "Priya" in summary
    sent_str = json.dumps(captured_payloads[0])
    assert "priya.secret@gmail.com" not in sent_str
    assert "Priya Nair" not in sent_str
    assert "clinical_knowledge_context" in sent_str
    assert "APOB" in sent_str
