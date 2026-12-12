import hashlib
import uuid
from collections.abc import Sequence
from decimal import Decimal

import numpy as np
import pytest
from app.api.routes.matching import get_matching_service
from app.core.errors import ConflictError
from app.main import app
from app.matching.embeddings import embedding_text_hash, skill_embedding_text
from app.matching.scoring import cosine_similarity
from app.models import (
    MatchingRun,
    Project,
    Skill,
    SkillEmbeddingCache,
    Task,
    TaskSkillRequirement,
    Worker,
    WorkerSkill,
)
from app.services.matching import MatchingService
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tests.http_client import HTTPXTestClient


class FakeEncoder:
    model_name = "test/sentence-encoder"
    model_revision = "test-revision"
    encoder_version = "test-library-version"
    dimension = 384

    def __init__(self, zero_vectors: bool = False, identical_vectors: bool = True) -> None:
        self.zero_vectors = zero_vectors
        self.identical_vectors = identical_vectors
        self.encode_calls: list[list[str]] = []

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        self.encode_calls.append(list(texts))
        if self.zero_vectors:
            return np.zeros((len(texts), self.dimension), dtype=np.float32)
        if self.identical_vectors:
            return np.ones((len(texts), self.dimension), dtype=np.float32)
        vectors = []
        for text in texts:
            vector = np.zeros(self.dimension, dtype=np.float32)
            vector[int(hashlib.sha256(text.encode()).hexdigest()[:4], 16) % self.dimension] = 1
            vectors.append(vector)
        return np.asarray(vectors, dtype=np.float32)


def _skill(name: str, description: str | None = None) -> Skill:
    return Skill(id=uuid.uuid4(), name=name, description=description)


def _vectors(*skills: Skill, zero: bool = False) -> dict[str, np.ndarray]:
    vector = np.zeros(384, dtype=np.float32) if zero else np.ones(384, dtype=np.float32)
    return {
        embedding_text_hash(skill_embedding_text(skill.name, skill.description)): vector
        for skill in skills
    }


def test_exact_skill_and_additional_skills_are_eligible() -> None:
    python = _skill("Ｐｙｔｈｏｎ ", "Python application development")
    normalized_python = _skill("python", "Python application development")
    sql = _skill("SQL", "Database queries")
    vectors = _vectors(python, normalized_python, sql)

    exact = MatchingService._match_pair(
        uuid.uuid4(), uuid.uuid4(), [(python, 3)], [(normalized_python, 3)], vectors
    )
    additional = MatchingService._match_pair(
        uuid.uuid4(),
        uuid.uuid4(),
        [(python, 3)],
        [(normalized_python, 3), (sql, 2)],
        vectors,
    )

    assert exact.eligible is True
    assert exact.cosine_similarity == pytest.approx(1.0)
    assert additional.eligible is True
    assert additional.cosine_similarity == pytest.approx(1.0)
    assert additional.missing_skills == []
    assert additional.proficiency_gaps == []


def test_semantic_similarity_never_overrides_missing_exact_qualification() -> None:
    required = _skill("Python", "Programming language")
    profile = _skill("SQL", "Database language")
    result = MatchingService._match_pair(
        uuid.uuid4(), uuid.uuid4(), [(required, 3)], [(profile, 5)], _vectors(required, profile)
    )

    assert result.eligible is False
    assert result.cosine_similarity == pytest.approx(1.0)
    assert result.missing_skills == ["Python"]
    assert "Not eligible" in result.explanation
    assert "does not determine eligibility" in result.explanation


def test_insufficient_proficiency_is_a_separate_hard_eligibility_failure() -> None:
    python = _skill("Python")
    result = MatchingService._match_pair(
        uuid.uuid4(), uuid.uuid4(), [(python, 4)], [(python, 2)], _vectors(python)
    )

    assert result.eligible is False
    assert result.missing_skills == []
    assert [(gap.required_level, gap.worker_level) for gap in result.proficiency_gaps] == [(4, 2)]


def test_empty_skill_profile_and_zero_vectors_have_undefined_similarity() -> None:
    python = _skill("Python")
    empty_profile = MatchingService._match_pair(
        uuid.uuid4(), uuid.uuid4(), [(python, 1)], [], _vectors(python)
    )
    zero_embedding = MatchingService._match_pair(
        uuid.uuid4(), uuid.uuid4(), [(python, 1)], [(python, 1)], _vectors(python, zero=True)
    )

    assert empty_profile.eligible is False
    assert empty_profile.missing_skills == ["Python"]
    assert empty_profile.cosine_similarity is None
    assert zero_embedding.eligible is True
    assert zero_embedding.cosine_similarity is None
    assert cosine_similarity(np.zeros(384), np.ones(384)) is None


def test_cosine_similarity_is_bounded_and_empty_requirements_are_explicit() -> None:
    positive = np.zeros(384, dtype=np.float32)
    negative = np.zeros(384, dtype=np.float32)
    positive[0] = 1
    negative[0] = -1
    score = cosine_similarity(positive, negative)
    no_requirements = MatchingService._match_pair(uuid.uuid4(), uuid.uuid4(), [], [], {})

    assert score == pytest.approx(-1)
    assert score is not None and -1 <= score <= 1
    assert no_requirements.eligible is True
    assert no_requirements.cosine_similarity is None


def _create_matching_project(db: Session) -> tuple[Project, Task, Worker]:
    project = Project(name="Matching project", priority=1, status="planned")
    skill = Skill(name="Python", description="Python service development")
    worker = Worker(name="Ada", capacity=Decimal("40"), availability_status="available")
    task = Task(
        project=project,
        title="Implement a service",
        duration=Decimal("4"),
        priority=1,
        status="pending",
    )
    db.add_all([project, skill, worker, task])
    db.flush()
    db.add_all(
        [
            TaskSkillRequirement(task_id=task.id, skill_id=skill.id, proficiency_level=3),
            WorkerSkill(worker_id=worker.id, skill_id=skill.id, proficiency_level=4),
        ]
    )
    db.commit()
    return project, task, worker


def test_repeated_matching_reuses_database_embedding_cache(engine) -> None:
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    encoder = FakeEncoder()
    service = MatchingService(encoder=encoder)
    with testing_session() as db:
        project, _task, _worker = _create_matching_project(db)
        first = service.run(db, project.id)
        second = service.run(db, project.id)
        cached_count = db.scalar(select(func.count()).select_from(SkillEmbeddingCache))
        run_count = db.scalar(select(func.count()).select_from(MatchingRun))

    assert first.matches[0].eligible is True
    assert first.matches[0].cosine_similarity == pytest.approx(1)
    assert first.embedding_model == encoder.model_name
    assert first.model_revision == encoder.model_revision
    assert first.encoder_version == encoder.encoder_version
    assert second.matching_run_id != first.matching_run_id
    assert len(encoder.encode_calls) == 1
    assert cached_count == 1
    assert run_count == 2


def test_model_revision_cannot_change_after_matching_history_exists(engine) -> None:
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    with testing_session() as db:
        project, _task, _worker = _create_matching_project(db)
        MatchingService(encoder=FakeEncoder()).run(db, project.id)
        different_encoder = FakeEncoder()
        different_encoder.model_revision = "different-revision"
        with pytest.raises(ConflictError, match="embedding model/version differs"):
            MatchingService(encoder=different_encoder).run(db, project.id)


def test_match_api_persists_and_reads_project_and_task_results(
    client: HTTPXTestClient,
) -> None:
    project_response = client.post(
        "/api/projects",
        json={"name": "API matching project"},
        headers={"X-Actor": "matching-test"},
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["id"]

    skill_response = client.post(
        "/api/skills",
        json={"name": "Python", "description": "Python services"},
        headers={"X-Actor": "matching-test"},
    )
    assert skill_response.status_code == 201
    skill_id = skill_response.json()["id"]

    worker_response = client.post(
        "/api/workers",
        json={"name": "Ada", "capacity": "40", "availability_status": "available"},
        headers={"X-Actor": "matching-test"},
    )
    assert worker_response.status_code == 201
    worker_id = worker_response.json()["id"]
    assert (
        client.put(
            f"/api/workers/{worker_id}/skills",
            json=[{"skill_id": skill_id, "proficiency_level": 4}],
            headers={"X-Actor": "matching-test"},
        ).status_code
        == 200
    )

    task_response = client.post(
        "/api/tasks",
        json={
            "project_id": project_id,
            "title": "Build API",
            "duration": "4",
            "required_skills": [{"skill_id": skill_id, "proficiency_level": 3}],
        },
        headers={"X-Actor": "matching-test"},
    )
    assert task_response.status_code == 201
    task_id = task_response.json()["id"]

    service = MatchingService(encoder=FakeEncoder())
    app.dependency_overrides[get_matching_service] = lambda: service
    try:
        run_response = client.post("/api/matching/run", json={"project_id": project_id})
        project_results = client.get(f"/api/matching/{project_id}")
        task_results = client.get(f"/api/matching/task/{task_id}")
    finally:
        app.dependency_overrides.pop(get_matching_service, None)

    assert run_response.status_code == 201
    assert run_response.json()["eligibility_matrix"] == [[True]]
    assert run_response.json()["compatibility_matrix"][0][0] == pytest.approx(1)
    assert project_results.status_code == 200
    assert project_results.json()["matches"][0]["eligible"] is True
    assert task_results.status_code == 200
    assert task_results.json()["task_id"] == task_id
    assert task_results.json()["eligibility_row"] == [True]
