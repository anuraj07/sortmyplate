import json
import httpx
import pytest
from fastapi.testclient import TestClient
from app.core.config import settings
from app.domain.biomarkers import BiomarkerObservation, BiomarkerStatus, ReferenceInterval
from app.domain.recipes import CustomFinish, Ingredient, Recipe
from app.main import app
from app.services.consensus_engine import MemberProfileContext
from app.services.llm.claude_provider import ClaudeProvider
from app.services.llm.deepseek_provider import DeepSeekProvider
from app.services.llm.gemini_provider import GeminiProvider
from app.services.llm.openai_provider import OpenAIProvider
from app.services.llm.prompts import (
    CLINICAL_REASONING_DEIDENTIFIED_SYSTEM_PROMPT,
    CLINICAL_REASONING_RAW_JSON_SYSTEM_PROMPT,
    CLINICAL_REASONING_SYSTEM_PROMPT,
    build_biomarker_extraction_system_prompt,
)


def test_llm_status_endpoint():
    with TestClient(app) as client:
        res = client.get("/health/llm-status")
        assert res.status_code == 200
        data = res.json()
        assert "provider" in data
        assert "status" in data
        # Default in test environment is "mock"
        assert data["provider"] == "mock"
        assert data["status"] == "ONLINE"


@pytest.mark.asyncio
async def test_gemini_status_and_clinical_reasoning(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")

    with TestClient(app) as client:
        unconf = client.get("/health/llm-status")
        assert unconf.status_code == 200
        assert unconf.json()["status"] == "UNCONFIGURED"

    captured_payloads = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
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

        async def get(self, url: str, headers=None):
            assert url.endswith("/models/gemini-2.5-flash")
            assert headers["x-goog-api-key"] == "AQ.fake-test-key"
            return _FakeResponse(200, {"name": "models/gemini-2.5-flash"})

        async def post(self, url: str, headers=None, json=None):
            assert url.endswith("/models/gemini-2.5-flash:generateContent")
            assert headers["x-goog-api-key"] == "AQ.fake-test-key"
            captured_payloads.append(json)
            return _FakeResponse(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "internal thought trace"},
                                    {
                                        "text": json_module.dumps(
                                            {
                                                "overall_summary": "This soluble-fiber bowl works cleanly for M1.",
                                                "individual_rationales": [
                                                    {
                                                        "member_key": "M1",
                                                        "action": "Lower ApoB & Balance Glucose",
                                                        "mechanism": "For M1, oat beta-glucan and extra-virgin olive oil support LDL clearance.",
                                                    }
                                                ],
                                            }
                                        )
                                    },
                                ]
                            }
                        }
                    ]
                },
            )

    json_module = json
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "AQ.fake-test-key")
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    with TestClient(app) as client:
        status_res = client.get("/health/llm-status")
        assert status_res.status_code == 200
        status_json = status_res.json()
        assert status_json["provider"] == "gemini"
        assert status_json["status"] == "CONNECTED"
        assert status_json["model"] == "gemini-2.5-flash"

    class _StubUser:
        id = "usr_123"
        full_name = "Alice Chen"
        email = "alice.private@gmail.com"
        diet_preference = "pescatarian"

    recipe = Recipe(
        id="rec_test",
        title="Herbed Lentil & Salmon Bowl",
        description="High soluble fiber and omega-3 dinner.",
        meal_slots=["DINNER"],
        diet_types=["pescatarian"],
        prep_time_minutes=20,
        calories=520,
        protein_g=34.0,
        net_carbs_g=28.0,
        fat_g=18.0,
        fiber_g=11.0,
        saturated_fat_g=2.4,
        glycemic_load=7.0,
        base_ingredients=[Ingredient(name="Red lentils", amount="120", unit="g")],
        prep_instructions=["Simmer lentils cleanly."],
    )
    obs = BiomarkerObservation(
        code="APOB",
        loinc_code="1884-6",
        display_name="Apolipoprotein B",
        category="Lipid Panel",
        numeric_value=118.0,
        unit="mg/dL",
        reference_interval=ReferenceInterval(low=40, high=90),
        status=BiomarkerStatus.HIGH,
    )
    finish = CustomFinish(
        for_biomarker="APOB",
        name="Flax & Walnut Crumble",
        ingredients=[Ingredient(name="Ground flaxseed", amount="15", unit="g")],
        mechanism_benefit="Binds bile acids with viscous mucilage.",
    )

    provider = GeminiProvider()
    summary, rationales = await provider.generate_clinical_reasoning(
        recipe=recipe,
        contexts=[MemberProfileContext(_StubUser(), [obs])],
        assigned_finishes={"usr_123": finish},
    )

    assert provider.last_provider_used == "gemini"
    assert "Alice" in summary
    assert "M1" not in summary
    assert len(rationales) == 1
    assert rationales[0].member_name == "Alice Chen"
    assert "Alice" in rationales[0].mechanism
    assert "Flax & Walnut Crumble" in rationales[0].suggested_custom_finish

    # Verify zero email/full_name PII sent to Gemini
    sent_json = json.dumps(captured_payloads[0])
    assert "alice.private@gmail.com" not in sent_json
    assert "Alice Chen" not in sent_json
    assert (
        captured_payloads[0]["systemInstruction"]["parts"][0]["text"]
        == CLINICAL_REASONING_DEIDENTIFIED_SYSTEM_PROMPT
    )


def test_build_biomarker_extraction_system_prompt():
    text_prompt = build_biomarker_extraction_system_prompt(["APOB", "HBA1C"], is_multimodal=False)
    mm_prompt = build_biomarker_extraction_system_prompt(["APOB", "HBA1C"], is_multimodal=True)

    assert "APOB, HBA1C" in text_prompt
    assert "PII-redacted text" in text_prompt
    assert "scanned pages or complex tables" in mm_prompt
    assert '{"lab_provider": string | null' in text_prompt


@pytest.mark.asyncio
async def test_other_providers_use_centralized_system_prompts(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-openai")
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "sk-test-deepseek")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-test-claude")

    captured = []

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
            captured.append((url, json))
            body = json_module.dumps(
                {
                    "overall_summary": "Balanced meal.",
                    "individual_rationales": [
                        {"member_name": "Alice Chen", "action": "Support Lipids", "mechanism": "Soluble fiber."}
                    ],
                }
            )
            if "anthropic.com" in url:
                return _FakeResponse({"content": [{"text": body}]})
            return _FakeResponse({"choices": [{"message": {"content": body}}]})

    json_module = json
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    class _StubUser:
        id = "usr_123"
        full_name = "Alice Chen"
        email = "alice@example.com"
        diet_preference = "omnivore"

    recipe = Recipe(
        id="rec_test",
        title="Oat & Berry Bowl",
        description="Soluble fiber breakfast.",
        meal_slots=["BREAKFAST"],
        diet_types=["omnivore"],
        prep_time_minutes=10,
        calories=350,
        protein_g=14.0,
        net_carbs_g=32.0,
        fat_g=10.0,
        fiber_g=9.0,
        saturated_fat_g=1.5,
        glycemic_load=6.0,
        base_ingredients=[Ingredient(name="Rolled oats", amount="60", unit="g")],
        prep_instructions=["Cook oats."],
    )
    contexts = [MemberProfileContext(_StubUser(), [])]

    await OpenAIProvider().generate_clinical_reasoning(recipe, contexts, {})
    await DeepSeekProvider().generate_clinical_reasoning(recipe, contexts, {})
    await ClaudeProvider().generate_clinical_reasoning(recipe, contexts, {})

    assert len(captured) == 3
    assert captured[0][1]["messages"][0]["content"] == CLINICAL_REASONING_SYSTEM_PROMPT
    assert captured[1][1]["messages"][0]["content"] == CLINICAL_REASONING_SYSTEM_PROMPT
    assert captured[2][1]["system"] == CLINICAL_REASONING_RAW_JSON_SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_other_providers_inject_zero_phi_rag_clinical_knowledge(monkeypatch):
    from app.services.llm import claude_provider as claude_mod
    from app.services.llm import deepseek_provider as deepseek_mod
    from app.services.llm import openai_provider as openai_mod
    from app.services.knowledge_retriever import retrieve_relevant_knowledge as real_retrieve

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-openai")
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "sk-test-deepseek")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-test-claude")

    retriever_calls = []

    def _spy_retrieve(biomarker_codes=(), query_tags=(), top_k=6, knowledge_path=None):
        retriever_calls.append(
            {
                "biomarker_codes": set(biomarker_codes),
                "query_tags": set(query_tags),
                "top_k": top_k,
            }
        )
        return real_retrieve(
            biomarker_codes=biomarker_codes,
            query_tags=query_tags,
            top_k=top_k,
            knowledge_path=knowledge_path,
        )

    monkeypatch.setattr(openai_mod, "retrieve_relevant_knowledge", _spy_retrieve)
    monkeypatch.setattr(deepseek_mod, "retrieve_relevant_knowledge", _spy_retrieve)
    monkeypatch.setattr(claude_mod, "retrieve_relevant_knowledge", _spy_retrieve)

    captured = []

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
            captured.append((url, json))
            body = json_module.dumps(
                {
                    "overall_summary": "Targeted lipid-lowering bowl.",
                    "individual_rationales": [
                        {"member_name": "Alice Chen", "action": "Lower ApoB", "mechanism": "Soluble fiber."}
                    ],
                }
            )
            if "anthropic.com" in url:
                return _FakeResponse({"content": [{"text": body}]})
            return _FakeResponse({"choices": [{"message": {"content": body}}]})

    json_module = json
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    class _StubUser:
        id = "usr_123"
        full_name = "Alice Chen"
        email = "alice.private@gmail.com"
        diet_preference = "pescatarian"

    recipe = Recipe(
        id="rec_rag",
        title="Oat & Salmon Bowl",
        description="Soluble fiber and omega-3 dinner.",
        meal_slots=["DINNER"],
        diet_types=["pescatarian"],
        prep_time_minutes=20,
        calories=480,
        protein_g=32.0,
        net_carbs_g=30.0,
        fat_g=16.0,
        fiber_g=10.0,
        saturated_fat_g=2.0,
        glycemic_load=6.5,
        base_ingredients=[Ingredient(name="Rolled oats", amount="60", unit="g", tags=["soluble_fiber"])],
        prep_instructions=["Cook oats."],
    )
    obs = BiomarkerObservation(
        code="APOB",
        loinc_code="1884-6",
        display_name="Apolipoprotein B",
        category="Lipid Panel",
        numeric_value=118.0,
        unit="mg/dL",
        reference_interval=ReferenceInterval(low=40, high=90),
        status=BiomarkerStatus.HIGH,
    )
    finish = CustomFinish(
        for_biomarker="APOB",
        name="Flax Crumble",
        ingredients=[Ingredient(name="Ground flaxseed", amount="15", unit="g", tags=["omega3"])],
        mechanism_benefit="Binds bile acids.",
    )
    contexts = [MemberProfileContext(_StubUser(), [obs])]
    finishes = {"usr_123": finish}

    await OpenAIProvider().generate_clinical_reasoning(recipe, contexts, finishes)
    await DeepSeekProvider().generate_clinical_reasoning(recipe, contexts, finishes)
    await ClaudeProvider().generate_clinical_reasoning(recipe, contexts, finishes)

    assert len(retriever_calls) == 3
    for call in retriever_calls:
        assert call["biomarker_codes"] == {"APOB"}
        assert call["query_tags"] == {"soluble_fiber", "omega3"}
        assert call["top_k"] == 5

    assert len(captured) == 3
    openai_payload = json.loads(captured[0][1]["messages"][1]["content"])
    deepseek_payload = json.loads(captured[1][1]["messages"][1]["content"])
    claude_payload = json.loads(captured[2][1]["messages"][0]["content"])

    for payload in (openai_payload, deepseek_payload, claude_payload):
        rag_text = payload.get("clinical_knowledge_context", "")
        assert isinstance(rag_text, str) and len(rag_text) > 0
        assert "APOB" in rag_text
        assert "alice.private@gmail.com" not in rag_text
        assert "Alice Chen" not in rag_text


@pytest.mark.asyncio
async def test_other_providers_offline_fallback_without_network(monkeypatch):
    def _fail_if_called(*args, **kwargs):
        raise AssertionError("Network client should not be called when API key is missing")

    monkeypatch.setattr(httpx, "AsyncClient", _fail_if_called)

    class _StubUser:
        id = "usr_123"
        full_name = "Alice Chen"
        email = "alice@example.com"
        diet_preference = "omnivore"

    recipe = Recipe(
        id="rec_offline",
        title="Oat & Berry Bowl",
        description="Soluble fiber breakfast.",
        meal_slots=["BREAKFAST"],
        diet_types=["omnivore"],
        prep_time_minutes=10,
        calories=350,
        protein_g=14.0,
        net_carbs_g=32.0,
        fat_g=10.0,
        fiber_g=9.0,
        saturated_fat_g=1.5,
        glycemic_load=6.0,
        base_ingredients=[Ingredient(name="Rolled oats", amount="60", unit="g")],
        prep_instructions=["Cook oats."],
    )
    contexts = [MemberProfileContext(_StubUser(), [])]

    for provider in (OpenAIProvider(), DeepSeekProvider(), ClaudeProvider()):
        summary, rationales = await provider.generate_clinical_reasoning(recipe, contexts, {})
        assert summary
        assert len(rationales) == 1
        assert rationales[0].member_name == "Alice Chen"
