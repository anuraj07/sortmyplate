from typing import List
from fastapi import APIRouter, HTTPException, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.base import get_db
from app.db.models import UserDB
from app.domain.recipes import normalize_cuisine
from app.domain.recommendations import (
    MAX_DAILY_RECOMMENDATIONS_PER_SLOT,
    MealQuotaResponse,
    NextMealRequest,
    NextMealResponse,
    normalize_meal_slot,
)
from app.repositories.user_repo import user_repo
from app.repositories.group_repo import group_repo
from app.repositories.recommendation_repo import recommendation_repo, today_utc_date_str
from app.services.consensus_engine import consensus_engine
from app.services.llm.factory import get_llm_provider
from app.core.config import settings
from app.api.deps import get_current_user

router = APIRouter()


@router.get("/quota", response_model=MealQuotaResponse)
async def get_meal_recommendation_quota(
    current_user: UserDB = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """
    Returns the signed-in user's daily recommendation usage and remaining quota
    across BREAKFAST, LUNCH, DINNER, and SNACK (max 3 per slot per day).
    """
    date_key = today_utc_date_str()
    slots = await recommendation_repo.build_quota_summary(session, current_user.id, target_date=date_key)
    return MealQuotaResponse(
        date=date_key,
        daily_limit_per_slot=MAX_DAILY_RECOMMENDATIONS_PER_SLOT,
        slots=slots,
    )


@router.post("/next", response_model=NextMealResponse)
async def get_next_meal(
    body: NextMealRequest,
    current_user: UserDB = Depends(get_current_user),
    session: AsyncSession = Depends(get_db)
):
    """
    The Core 1-Click 'Next Meal' Engine.
    Evaluates participating individuals, intersects hard allergy/diet constraints,
    enforces daily 3-recommendation limit per meal slot per user, ensures no person
    dines alone as a group (2+ members required), and generates clinical reasoning.
    """
    try:
        normalized_slot = normalize_meal_slot(body.meal_slot)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))

    # Enforce daily per-user quota of 3 recommendations per slot
    today_str = today_utc_date_str()
    today_all_records = await recommendation_repo.get_all_records_today(
        session=session,
        user_id=current_user.id,
        target_date=today_str,
    )
    today_slot_records = [rec for rec in today_all_records if rec.meal_slot == normalized_slot]
    if len(today_slot_records) >= MAX_DAILY_RECOMMENDATIONS_PER_SLOT:
        slot_label = normalized_slot.title()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Daily limit reached: maximum {MAX_DAILY_RECOMMENDATIONS_PER_SLOT} "
                f"{slot_label} recommendations allowed per user per day. "
                "Choose another meal slot or return tomorrow."
            ),
        )

    participating_users: List[UserDB] = []

    # 1. Determine participating members (and enforce no-alone-in-a-group rule)
    if body.group_id:
        group = await group_repo.get_by_id(session, body.group_id)
        if not group:
            raise HTTPException(status_code=404, detail="Group not found")
        members = await group_repo.get_group_members(session, body.group_id)
        if not any(m.id == current_user.id for m in members):
            raise HTTPException(status_code=403, detail="You are not a member of this group")
        if len(members) < 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"'{group.name}' only has 1 member right now. A person cannot be alone in a group — "
                    f"invite at least one more person with code {group.invite_code} or switch to Solo Mode."
                ),
            )

        if body.active_member_ids and len(body.active_member_ids) > 0:
            unique_ids = list(dict.fromkeys(body.active_member_ids))
            member_by_id = {m.id: m for m in members}
            for uid in unique_ids:
                if uid not in member_by_id:
                    existing_user = await user_repo.get_by_id(session, uid)
                    if not existing_user:
                        raise HTTPException(status_code=404, detail=f"Member '{uid}' not found")
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"User '{uid}' is not a member of '{group.name}'.",
                    )
            if len(unique_ids) < 2:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="A person cannot be alone in a group meal. Select at least 2 members or choose Solo Mode.",
                )
            participating_users = [member_by_id[uid] for uid in unique_ids]
        else:
            participating_users = members
    elif body.active_member_ids and len(body.active_member_ids) > 0:
        unique_ids = list(dict.fromkeys(body.active_member_ids))
        for uid in unique_ids:
            u = await user_repo.get_by_id(session, uid)
            if not u:
                raise HTTPException(status_code=404, detail=f"Member '{uid}' not found")
            participating_users.append(u)
    else:
        # Solo eating mode
        participating_users = [current_user]

    if not participating_users:
        participating_users = [current_user]

    requested_cuisine = normalize_cuisine(body.cuisine) if body.cuisine is not None else None
    stored_cuisine = normalize_cuisine(getattr(current_user, "preferred_cuisine", "any"))
    effective_cuisine = requested_cuisine if requested_cuisine is not None else stored_cuisine
    recent_slot_recipe_ids = [rec.recipe_id for rec in today_slot_records]
    recent_day_recipe_ids = [rec.recipe_id for rec in today_all_records]

    # 2. Run multi-member clinical consensus algorithm
    try:
        best_recipe, all_allergens, contexts, assigned_finishes = await consensus_engine.select_best_meal(
            session=session,
            users=participating_users,
            meal_slot=normalized_slot,
            max_prep_time=body.max_prep_time_minutes or 35,
            preferred_cuisine=effective_cuisine,
            recent_recipe_ids=recent_slot_recipe_ids,
            day_recent_recipe_ids=recent_day_recipe_ids,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # 3. Generate clinical reasoning via configured LLM provider
    llm = get_llm_provider()
    group_summary, individual_rationales = await llm.generate_clinical_reasoning(
        recipe=best_recipe,
        contexts=contexts,
        assigned_finishes=assigned_finishes
    )

    # 4. Always persist the last explicitly chosen cuisine & log recommendation toward today's quota
    if requested_cuisine is not None:
        if requested_cuisine != stored_cuisine:
            current_user.preferred_cuisine = requested_cuisine
        saved_preferred_cuisine = requested_cuisine
    else:
        saved_preferred_cuisine = stored_cuisine

    await recommendation_repo.record_recommendation(
        session=session,
        user_id=current_user.id,
        meal_slot=normalized_slot,
        recipe_id=best_recipe.id,
        group_id=body.group_id,
        target_date=today_str,
        commit=True,
    )
    await session.refresh(current_user)
    updated_quotas = await recommendation_repo.build_quota_summary(
        session=session,
        user_id=current_user.id,
        target_date=today_str,
    )

    # 5. Assemble response
    macros = {
        "calories": float(best_recipe.calories),
        "protein_g": best_recipe.protein_g,
        "net_carbs_g": best_recipe.net_carbs_g,
        "fat_g": best_recipe.fat_g,
        "fiber_g": best_recipe.fiber_g,
        "saturated_fat_g": best_recipe.saturated_fat_g,
        "glycemic_load": best_recipe.glycemic_load
    }

    return NextMealResponse(
        meal_id=best_recipe.id,
        title=best_recipe.title,
        description=best_recipe.description,
        cuisine=best_recipe.cuisine,
        preferred_cuisine=saved_preferred_cuisine,
        meal_slot=normalized_slot,
        prep_time_minutes=best_recipe.prep_time_minutes,
        participating_members=[u.full_name for u in participating_users],
        allergens_strictly_avoided=list(all_allergens),
        macros_per_serving=macros,
        shared_base_ingredients=best_recipe.base_ingredients,
        prep_instructions=best_recipe.prep_instructions,
        member_customizations=individual_rationales,
        overall_consensus_reasoning=group_summary,
        llm_provider_used=getattr(llm, "last_provider_used", settings.LLM_PROVIDER),
        slot_quotas=updated_quotas,
    )
