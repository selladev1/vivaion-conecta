import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import Base, StudentCourseCatalogMapping
from app.services.student_course_mappings import resolve_course_search_topics


def test_course_topic_override_wins_when_present_and_source_topics_remain_fallback():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    course_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        assert resolve_course_search_topics(db, student_course_id=course_id, source_topics=["fala"]) == ["fala"]
        db.add(StudentCourseCatalogMapping(
            student_course_id=course_id, course_title="Pós-graduação em CAA",
            search_topics=["CAA", "comunicação alternativa"], updated_by="synthetic-admin",
        ))
        db.flush()
        assert resolve_course_search_topics(db, student_course_id=course_id, source_topics=["fala"]) == ["CAA", "comunicação alternativa"]
    engine.dispose()
