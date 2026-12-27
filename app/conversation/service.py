"""Conversation persistence: POST /siris/chat's turn-by-turn history.

Like MemoryStore, opens its own short-lived DB session per call rather than
using FastAPI's `get_db` dependency, since callers include plain methods on
SirisAI as well as HTTP routes.
"""

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.core import secrets_guard
from app.db.models import Conversation, Message


class ConversationStore:
    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    def create_conversation(self) -> str:
        with self._session_factory() as session:
            conversation = Conversation()
            session.add(conversation)
            session.commit()
            return conversation.id

    def conversation_exists(self, conversation_id: str) -> bool:
        with self._session_factory() as session:
            return session.get(Conversation, conversation_id) is not None

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str | None = None,
        tool_name: str | None = None,
        tool_arguments: dict[str, Any] | None = None,
    ) -> None:
        with self._session_factory() as session:
            session.add(
                Message(
                    conversation_id=conversation_id,
                    role=role,
                    content=secrets_guard.redact(content),   # 4.49: no secrets kept in the chat history
                    tool_name=tool_name,
                    tool_arguments=secrets_guard.redact(json.dumps(tool_arguments)) if tool_arguments is not None else None,
                )
            )
            session.commit()

    def replace_answer(self, conversation_id: str, old: str, new: str) -> bool:
        """4.57: an answer that was corrected before it was shown is corrected in the history too, so the next turn
        doesn't build on "I couldn't find that". Only when the last thing said is exactly `old`."""
        with self._session_factory() as session:
            row = session.scalars(
                select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id.desc()).limit(1)
            ).first()
            if row is None or row.role != "assistant" or (row.content or "") != (secrets_guard.redact(old) or ""):
                return False
            row.content = secrets_guard.redact(new)
            session.commit()
            return True

    def drop_answer(self, conversation_id: str, said: str) -> bool:
        """An answer that was wrong and is about to be given again (4.97.0). Only when it's the last thing said."""
        with self._session_factory() as session:
            row = session.scalars(
                select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id.desc()).limit(1)
            ).first()
            if row is None or row.role != "assistant" or (row.content or "") != (secrets_guard.redact(said) or ""):
                return False
            session.delete(row)
            session.commit()
            return True

    def search_messages(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """What the user and SirisAI actually said, newest first, for
        'what did we talk about' questions. Tool rows are skipped."""
        like = f"%{query.strip().lower()}%"
        with self._session_factory() as session:
            rows = session.scalars(
                select(Message)
                .where(Message.role.in_(("user", "assistant")), func.lower(Message.content).like(like))
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(limit)
            ).all()
            return [
                {
                    "conversation_id": m.conversation_id,
                    "role": m.role,
                    "when": m.created_at.isoformat(),
                    "text": (m.content or "")[:300],
                }
                for m in rows
            ]

    def asked_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """What the user said in that time, oldest first (NEXT_VERSION); never the self-test's or the evals' own questions."""
        first, last = (t.astimezone(UTC).replace(tzinfo=None) for t in (start, end))
        with self._session_factory() as session:
            rows = session.scalars(select(Message).where(Message.role == "user", Message.created_at >= first, Message.created_at < last,
                                                         Message.conversation_id.not_like("self-test%"), Message.conversation_id.not_like("eval-%"))
                                   .order_by(Message.created_at, Message.id)).all()
            return [{"content": m.content, "at": m.created_at.replace(tzinfo=UTC)} for m in rows if (m.content or "").strip()]

    def recent_conversations(self, limit: int = 10) -> list[dict[str, Any]]:
        """Conversations that have at least one user message, newest first,
        each with its opening request -- for a history list."""
        with self._session_factory() as session:
            newest = (
                select(Message.conversation_id, func.max(Message.created_at).label("last_at"), func.count(Message.id).label("n"))
                .where(Message.role.in_(("user", "assistant")), Message.conversation_id.not_like("self-test%"), Message.conversation_id.not_like("eval-%"))
                .group_by(Message.conversation_id)
                .order_by(func.max(Message.created_at).desc())
                .limit(limit)
            )
            out = []
            for conversation_id, last_at, count in session.execute(newest).all():
                first = session.scalars(
                    select(Message)
                    .where(Message.conversation_id == conversation_id, Message.role == "user")
                    .order_by(Message.id)
                    .limit(1)
                ).first()
                if first is None:
                    continue
                out.append(
                    {
                        "conversation_id": conversation_id,
                        "started_with": (first.content or "")[:120],
                        "last_at": last_at.isoformat(),
                        "messages": count,
                    }
                )
            return out

    def get_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            stmt = (
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at, Message.id)
            )
            rows = session.scalars(stmt).all()
            return [
                {
                    "role": row.role,
                    "content": row.content,
                    "tool_name": row.tool_name,
                    "tool_arguments": json.loads(row.tool_arguments) if row.tool_arguments else None,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]
