"""Conecta-owned metadata overlays for Student course events."""
from __future__ import annotations

import uuid
from sqlalchemy.orm import Session

from app.db.models import StudentCourseCatalogMapping


def resolve_course_search_topics(
    session: Session, *, student_course_id: uuid.UUID | None, source_topics: list[str],
) -> list[str]:
    """Use an explicit Conecta mapping when present; otherwise preserve Student topics."""
    if student_course_id is None:
        return list(source_topics)
    mapping = session.get(StudentCourseCatalogMapping, student_course_id)
    if mapping is None:
        return list(source_topics)
    return list(mapping.search_topics or [])
