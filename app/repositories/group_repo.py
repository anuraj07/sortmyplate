import uuid
from typing import Optional, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from app.db.models import GroupDB, GroupMemberDB, UserDB

class GroupRepository:
    async def create_group(self, session: AsyncSession, owner_id: str, name: str) -> GroupDB:
        invite_code = uuid.uuid4().hex[:6].upper()
        group = GroupDB(
            name=name,
            invite_code=invite_code,
            owner_id=owner_id
        )
        session.add(group)
        await session.flush()

        member = GroupMemberDB(group_id=group.id, user_id=owner_id)
        session.add(member)

        await session.commit()
        await session.refresh(group)
        return group

    async def get_by_id(self, session: AsyncSession, group_id: str) -> Optional[GroupDB]:
        stmt = select(GroupDB).where(GroupDB.id == group_id)
        result = await session.execute(stmt)
        return result.scalars().first()

    async def get_by_invite_code(self, session: AsyncSession, invite_code: str) -> Optional[GroupDB]:
        stmt = select(GroupDB).where(GroupDB.invite_code == invite_code.strip().upper())
        result = await session.execute(stmt)
        return result.scalars().first()

    async def join_group(self, session: AsyncSession, user_id: str, invite_code: str) -> Optional[GroupDB]:
        group = await self.get_by_invite_code(session, invite_code)
        if not group:
            return None

        # Check if already joined
        stmt = select(GroupMemberDB).where(
            GroupMemberDB.group_id == group.id,
            GroupMemberDB.user_id == user_id
        )
        existing = (await session.execute(stmt)).scalars().first()
        if not existing:
            member = GroupMemberDB(group_id=group.id, user_id=user_id)
            session.add(member)
            await session.commit()

        return group

    async def leave_group(self, session: AsyncSession, user_id: str, group_id: str) -> Optional[dict]:
        stmt = delete(GroupMemberDB).where(
            GroupMemberDB.group_id == group_id,
            GroupMemberDB.user_id == user_id
        )
        result = await session.execute(stmt)
        if not result.rowcount:
            await session.rollback()
            return None

        await session.flush()

        remaining_stmt = (
            select(GroupMemberDB)
            .where(GroupMemberDB.group_id == group_id)
            .order_by(GroupMemberDB.joined_at.asc(), GroupMemberDB.id.asc())
        )
        remaining_members = list((await session.execute(remaining_stmt)).scalars().all())
        group = await self.get_by_id(session, group_id)

        if len(remaining_members) < 2:
            await session.execute(
                delete(GroupMemberDB).where(GroupMemberDB.group_id == group_id)
            )
            if group:
                await session.delete(group)
            await session.commit()
            return {"dissolved": True, "remaining_count": 0}

        if group and group.owner_id == user_id:
            group.owner_id = remaining_members[0].user_id

        await session.commit()
        return {"dissolved": False, "remaining_count": len(remaining_members)}

    async def get_group_members(self, session: AsyncSession, group_id: str) -> List[UserDB]:
        stmt = (
            select(UserDB)
            .join(GroupMemberDB, GroupMemberDB.user_id == UserDB.id)
            .where(GroupMemberDB.group_id == group_id)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_user_groups(self, session: AsyncSession, user_id: str) -> List[GroupDB]:
        stmt = (
            select(GroupDB)
            .join(GroupMemberDB, GroupMemberDB.group_id == GroupDB.id)
            .where(GroupMemberDB.user_id == user_id)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def remove_user_from_all_groups(
        self,
        session: AsyncSession,
        user_id: str,
        commit: bool = True
    ) -> dict:
        member_gids_stmt = select(GroupMemberDB.group_id).where(GroupMemberDB.user_id == user_id)
        owned_gids_stmt = select(GroupDB.id).where(GroupDB.owner_id == user_id)
        affected_ids = set((await session.execute(member_gids_stmt)).scalars().all())
        affected_ids.update((await session.execute(owned_gids_stmt)).scalars().all())

        del_stmt = delete(GroupMemberDB).where(GroupMemberDB.user_id == user_id)
        del_result = await session.execute(del_stmt)
        await session.flush()

        transferred_count = 0
        deleted_count = 0

        if affected_ids:
            affected_groups = list(
                (await session.execute(select(GroupDB).where(GroupDB.id.in_(affected_ids)))).scalars().all()
            )
            for group in affected_groups:
                remaining_stmt = (
                    select(GroupMemberDB)
                    .where(
                        GroupMemberDB.group_id == group.id,
                        GroupMemberDB.user_id != user_id
                    )
                    .order_by(GroupMemberDB.joined_at.asc(), GroupMemberDB.id.asc())
                )
                remaining_members = list((await session.execute(remaining_stmt)).scalars().all())
                if len(remaining_members) < 2:
                    await session.execute(
                        delete(GroupMemberDB).where(GroupMemberDB.group_id == group.id)
                    )
                    await session.delete(group)
                    deleted_count += 1
                elif group.owner_id == user_id:
                    group.owner_id = remaining_members[0].user_id
                    transferred_count += 1

        if commit:
            await session.commit()
        else:
            await session.flush()

        return {
            "removed_memberships": del_result.rowcount or 0,
            "transferred_groups": transferred_count,
            "deleted_groups": deleted_count,
        }

group_repo = GroupRepository()
