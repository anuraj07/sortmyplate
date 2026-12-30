from datetime import datetime, timezone
from typing import Dict, List, Optional
from sqlalchemy import select, delete, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import MealRecommendationDB
from app.domain.recommendations import (
    MAX_DAILY_RECOMMENDATIONS_PER_SLOT,
    VALID_MEAL_SLOTS,
    SlotQuotaStatus,
)


def today_utc_date_str() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class RecommendationRepository:
    async def get_all_records_today(
        self,
        session: AsyncSession,
        user_id: str,
        target_date: Optional[str] = None,
    ) -> List[MealRecommendationDB]:
        date_key = target_date or today_utc_date_str()
        stmt = (
            select(MealRecommendationDB)
            .where(
                MealRecommendationDB.user_id == user_id,
                MealRecommendationDB.recommendation_date == date_key,
            )
            .order_by(MealRecommendationDB.created_at.asc(), MealRecommendationDB.id.asc())
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_slot_records_today(
        self,
        session: AsyncSession,
        user_id: str,
        meal_slot: str,
        target_date: Optional[str] = None,
    ) -> List[MealRecommendationDB]:
        date_key = target_date or today_utc_date_str()
        stmt = (
            select(MealRecommendationDB)
            .where(
                MealRecommendationDB.user_id == user_id,
                MealRecommendationDB.meal_slot == meal_slot,
                MealRecommendationDB.recommendation_date == date_key,
            )
            .order_by(MealRecommendationDB.created_at.asc(), MealRecommendationDB.id.asc())
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_all_slot_counts_today(
        self,
        session: AsyncSession,
        user_id: str,
        target_date: Optional[str] = None,
    ) -> Dict[str, int]:
        date_key = target_date or today_utc_date_str()
        stmt = (
            select(MealRecommendationDB.meal_slot, func.count(MealRecommendationDB.id))
            .where(
                MealRecommendationDB.user_id == user_id,
                MealRecommendationDB.recommendation_date == date_key,
            )
            .group_by(MealRecommendationDB.meal_slot)
        )
        rows = (await session.execute(stmt)).all()
        counts = {slot: 0 for slot in VALID_MEAL_SLOTS}
        for slot_name, cnt in rows:
            if slot_name in counts:
                counts[slot_name] = int(cnt or 0)
        return counts

    async def build_quota_summary(
        self,
        session: AsyncSession,
        user_id: str,
        target_date: Optional[str] = None,
    ) -> Dict[str, SlotQuotaStatus]:
        counts = await self.get_all_slot_counts_today(session, user_id, target_date=target_date)
        summary: Dict[str, SlotQuotaStatus] = {}
        for slot in VALID_MEAL_SLOTS:
            used = counts.get(slot, 0)
            remaining = max(0, MAX_DAILY_RECOMMENDATIONS_PER_SLOT - used)
            summary[slot] = SlotQuotaStatus(
                meal_slot=slot,
                limit=MAX_DAILY_RECOMMENDATIONS_PER_SLOT,
                used=used,
                remaining=remaining,
                exhausted=remaining == 0,
            )
        return summary

    async def record_recommendation(
        self,
        session: AsyncSession,
        user_id: str,
        meal_slot: str,
        recipe_id: str,
        group_id: Optional[str] = None,
        target_date: Optional[str] = None,
        commit: bool = True,
    ) -> MealRecommendationDB:
        row = MealRecommendationDB(
            user_id=user_id,
            meal_slot=meal_slot,
            recipe_id=recipe_id,
            group_id=group_id,
            recommendation_date=target_date or today_utc_date_str(),
        )
        session.add(row)
        if commit:
            await session.commit()
            await session.refresh(row)
        else:
            await session.flush()
        return row

    async def delete_recommendations_for_user(
        self,
        session: AsyncSession,
        user_id: str,
        commit: bool = True,
    ) -> int:
        stmt = delete(MealRecommendationDB).where(MealRecommendationDB.user_id == user_id)
        result = await session.execute(stmt)
        if commit:
            await session.commit()
        else:
            await session.flush()
        return int(result.rowcount or 0)


recommendation_repo = RecommendationRepository()
