import json
from typing import List, Dict, Set, Tuple, Optional, Iterable
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import UserDB
from app.domain.recipes import Recipe, CustomFinish, normalize_cuisine
from app.domain.biomarkers import BiomarkerObservation
from app.repositories.biomarker_repo import biomarker_repo
from app.services.recipe_service import recipe_service

class MemberProfileContext:
    def __init__(self, user: UserDB, abnormals: List[BiomarkerObservation]):
        self.user = user
        self.abnormals = abnormals
        self.abnormal_codes: Set[str] = {obs.code.upper() for obs in abnormals}

class ConsensusEngine:
    async def resolve_participating_members(
        self,
        session: AsyncSession,
        users: List[UserDB]
    ) -> Tuple[Set[str], Set[str], List[MemberProfileContext]]:
        """
        Extracts combined safety constraints and biomarker profiles from encrypted DB vault.
        """
        all_allergens: Set[str] = set()
        required_diets: Set[str] = set()
        member_contexts: List[MemberProfileContext] = []

        for user in users:
            allergies_list = json.loads(user.allergies) if user.allergies else []
            for allergen in allergies_list:
                all_allergens.add(allergen.lower().strip())
            
            if user.diet_preference in ["vegan", "vegetarian", "pescatarian"]:
                required_diets.add(user.diet_preference)

            # Decrypts findings on demand for scoring
            abnormals = await biomarker_repo.get_abnormal_markers(session, user.subject_token)
            member_contexts.append(MemberProfileContext(user, abnormals))

        return all_allergens, required_diets, member_contexts

    def score_recipe_for_group(self, recipe: Recipe, contexts: List[MemberProfileContext]) -> float:
        score = 100.0

        total_apob_need = sum(
            1 for c in contexts
            if "APOB" in c.abnormal_codes or "LDL_C" in c.abnormal_codes or "TRIGLYCERIDES" in c.abnormal_codes
        )
        total_hba1c_need = sum(1 for c in contexts if "HBA1C" in c.abnormal_codes or "FASTING_GLUCOSE" in c.abnormal_codes)
        total_ferritin_need = sum(1 for c in contexts if "FERRITIN" in c.abnormal_codes)
        total_hscrp_need = sum(1 for c in contexts if "HS_CRP" in c.abnormal_codes)
        total_uric_acid_need = sum(1 for c in contexts if "URIC_ACID" in c.abnormal_codes)

        if total_apob_need > 0:
            if recipe.is_low_saturated_fat: score += 25.0 * total_apob_need
            if recipe.is_high_soluble_fiber: score += 30.0 * total_apob_need
            if recipe.saturated_fat_g > 4.0: score -= 20.0 * total_apob_need

        if total_hba1c_need > 0:
            if recipe.is_low_glycemic: score += 30.0 * total_hba1c_need
            if recipe.glycemic_load <= 10.0: score += 20.0 * total_hba1c_need
            if recipe.glycemic_load > 15.0: score -= 30.0 * total_hba1c_need

        if total_ferritin_need > 0:
            if recipe.is_rich_iron: score += 25.0 * total_ferritin_need

        if total_hscrp_need > 0:
            if recipe.is_anti_inflammatory: score += 25.0 * total_hscrp_need

        if total_uric_acid_need > 0:
            if not recipe.is_low_purine: score -= 45.0 * total_uric_acid_need

        for context in contexts:
            for finish in recipe.custom_finishes:
                if finish.for_biomarker in context.abnormal_codes:
                    score += 15.0

        return score

    async def select_best_meal(
        self,
        session: AsyncSession,
        users: List[UserDB],
        meal_slot: str,
        max_prep_time: int,
        preferred_cuisine: str = "any",
        recent_recipe_ids: Optional[Iterable[str]] = None,
        day_recent_recipe_ids: Optional[Iterable[str]] = None,
    ) -> Tuple[Recipe, Set[str], List[MemberProfileContext], Dict[str, CustomFinish]]:
        all_allergens, required_diets, contexts = await self.resolve_participating_members(session, users)
        desired_cuisine = normalize_cuisine(preferred_cuisine)

        slot_counts: Dict[str, int] = {}
        slot_last_index: Dict[str, int] = {}
        for idx, rid in enumerate(recent_recipe_ids or ()):
            slot_counts[rid] = slot_counts.get(rid, 0) + 1
            slot_last_index[rid] = idx

        day_counts: Dict[str, int] = {}
        day_last_index: Dict[str, int] = {}
        for idx, rid in enumerate(day_recent_recipe_ids or ()):
            day_counts[rid] = day_counts.get(rid, 0) + 1
            day_last_index[rid] = idx

        recent_slot_set = set(slot_counts.keys())

        candidates = recipe_service.find_eligible_recipes(
            banned_allergens=all_allergens,
            required_diet_types=required_diets,
            meal_slot=meal_slot,
            max_prep_time=max_prep_time,
            preferred_cuisine=desired_cuisine
        )

        if not candidates or all(r.id in recent_slot_set for r in candidates):
            relaxed = recipe_service.find_eligible_recipes(
                banned_allergens=all_allergens,
                required_diet_types=required_diets,
                meal_slot=meal_slot,
                max_prep_time=max_prep_time + 15,
                preferred_cuisine=desired_cuisine
            )
            if relaxed and (not candidates or any(r.id not in recent_slot_set for r in relaxed)):
                candidates = relaxed

        # Safety guardrail: if strict allergens/diets eliminate every recipe in a specific cuisine,
        # gracefully fall back to the safest eligible dish across other cuisines rather than failing.
        if not candidates and desired_cuisine != "any":
            candidates = recipe_service.find_eligible_recipes(
                banned_allergens=all_allergens,
                required_diet_types=required_diets,
                meal_slot=meal_slot,
                max_prep_time=max_prep_time + 15,
                preferred_cuisine="any"
            )

        if not candidates:
            raise ValueError(f"No safe recipe found matching allergen constraints: {list(all_allergens)}")

        recipe_cuisine_by_id = {r.id: normalize_cuisine(r.cuisine) for r in recipe_service.get_all_recipes()}
        slot_cuisine_counts: Dict[str, int] = {}
        for rid, cnt in slot_counts.items():
            c = recipe_cuisine_by_id.get(rid)
            if c:
                slot_cuisine_counts[c] = slot_cuisine_counts.get(c, 0) + cnt
        day_cuisine_counts: Dict[str, int] = {}
        for rid, cnt in day_counts.items():
            c = recipe_cuisine_by_id.get(rid)
            if c:
                day_cuisine_counts[c] = day_cuisine_counts.get(c, 0) + cnt

        scored = [(r, self.score_recipe_for_group(r, contexts)) for r in candidates]
        scored.sort(
            key=lambda x: (
                slot_counts.get(x[0].id, 0) == 0,
                -slot_counts.get(x[0].id, 0),
                -slot_last_index.get(x[0].id, -1),
                day_counts.get(x[0].id, 0) == 0,
                -day_counts.get(x[0].id, 0),
                -day_last_index.get(x[0].id, -1),
                x[1],
                slot_cuisine_counts.get(normalize_cuisine(x[0].cuisine), 0) == 0,
                -slot_cuisine_counts.get(normalize_cuisine(x[0].cuisine), 0),
                day_cuisine_counts.get(normalize_cuisine(x[0].cuisine), 0) == 0,
                -day_cuisine_counts.get(normalize_cuisine(x[0].cuisine), 0),
            ),
            reverse=True,
        )
        best_recipe = scored[0][0]

        assigned_finishes: Dict[str, CustomFinish] = {}
        for context in contexts:
            for finish in best_recipe.custom_finishes:
                if finish.for_biomarker in context.abnormal_codes:
                    assigned_finishes[context.user.id] = finish
                    break

        return best_recipe, all_allergens, contexts, assigned_finishes

consensus_engine = ConsensusEngine()
