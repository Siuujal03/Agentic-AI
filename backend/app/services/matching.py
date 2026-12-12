from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.matching.embeddings import (
    EMBEDDING_DIMENSION,
    SentenceTransformerEncoder,
    SkillEncoder,
    embedding_text_hash,
    normalize_skill_name,
    skill_embedding_text,
)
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
from app.schemas.matching import (
    MatchingPairResult,
    MatchingRunResponse,
    ProficiencyGap,
    TaskMatchingResponse,
)

logger = logging.getLogger(__name__)


class MatchingService:
    def __init__(
        self,
        encoder: SkillEncoder | None = None,
        encoder_factory: Callable[[], SkillEncoder] = SentenceTransformerEncoder,
    ) -> None:
        self._encoder = encoder
        self._encoder_factory = encoder_factory
        self._encoder_lock = threading.Lock()

    def run(self, db: Session, project_id: UUID) -> MatchingRunResponse:
        project = db.get(Project, project_id)
        if project is None:
            raise NotFoundError("Project", project_id)

        tasks = list(
            db.scalars(
                select(Task)
                .options(
                    selectinload(Task.skill_requirements).joinedload(TaskSkillRequirement.skill)
                )
                .where(Task.project_id == project_id)
                .order_by(Task.id)
            ).unique()
        )
        workers = list(
            db.scalars(
                select(Worker)
                .options(selectinload(Worker.skills).joinedload(WorkerSkill.skill))
                .order_by(Worker.id)
            ).unique()
        )
        encoder = self._get_encoder()
        self._ensure_model_consistency(db, encoder)
        task_requirements, worker_profiles = self._skill_profiles(tasks, workers)
        all_texts = {
            skill_embedding_text(skill.name, skill.description)
            for requirements in task_requirements.values()
            for skill, _level in requirements
        }
        all_texts.update(
            skill_embedding_text(skill.name, skill.description)
            for profiles in worker_profiles.values()
            for skill, _level in profiles
        )

        started = time.perf_counter()
        vectors = self._get_embeddings(db, encoder, all_texts)
        task_ids = [task.id for task in tasks]
        worker_ids = [worker.id for worker in workers]
        matches: list[MatchingPairResult] = []
        eligibility_matrix: list[list[bool]] = []
        compatibility_matrix: list[list[float | None]] = []

        for task in tasks:
            task_row: list[bool] = []
            compatibility_row: list[float | None] = []
            requirements = task_requirements[task.id]
            for worker in workers:
                profile = worker_profiles[worker.id]
                result = self._match_pair(task.id, worker.id, requirements, profile, vectors)
                matches.append(result)
                task_row.append(result.eligible)
                compatibility_row.append(result.cosine_similarity)
            eligibility_matrix.append(task_row)
            compatibility_matrix.append(compatibility_row)

        elapsed = time.perf_counter() - started
        run = MatchingRun(
            project_id=project_id,
            embedding_model=encoder.model_name,
            model_revision=encoder.model_revision,
            encoder_version=encoder.encoder_version,
            embedding_dimension=encoder.dimension,
            execution_time=Decimal(f"{elapsed:.4f}"),
            task_ids=[str(task_id) for task_id in task_ids],
            worker_ids=[str(worker_id) for worker_id in worker_ids],
            eligibility_matrix=eligibility_matrix,
            compatibility_matrix=compatibility_matrix,
            pair_results=[match.model_dump(mode="json") for match in matches],
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return self._to_response(run)

    def get_project_results(self, db: Session, project_id: UUID) -> MatchingRunResponse:
        if db.get(Project, project_id) is None:
            raise NotFoundError("Project", project_id)
        run = db.scalar(
            select(MatchingRun)
            .where(MatchingRun.project_id == project_id)
            .order_by(MatchingRun.created_at.desc(), MatchingRun.id.desc())
            .limit(1)
        )
        if run is None:
            raise NotFoundError("Matching results", project_id)
        return self._to_response(run)

    def get_task_results(self, db: Session, task_id: UUID) -> TaskMatchingResponse:
        task = db.get(Task, task_id)
        if task is None:
            raise NotFoundError("Task", task_id)
        runs = db.scalars(
            select(MatchingRun)
            .where(MatchingRun.project_id == task.project_id)
            .order_by(MatchingRun.created_at.desc(), MatchingRun.id.desc())
        )
        task_key = str(task_id)
        run = next((item for item in runs if task_key in item.task_ids), None)
        if run is None:
            raise NotFoundError("Matching results for task", task_id)

        response = self._to_response(run)
        task_index = response.task_ids.index(task_id)
        task_matches = [match for match in response.matches if match.task_id == task_id]
        return TaskMatchingResponse(
            matching_run_id=response.matching_run_id,
            project_id=response.project_id,
            task_id=task_id,
            created_at=response.created_at,
            embedding_model=response.embedding_model,
            model_revision=response.model_revision,
            encoder_version=response.encoder_version,
            worker_ids=response.worker_ids,
            eligibility_row=response.eligibility_matrix[task_index],
            compatibility_row=response.compatibility_matrix[task_index],
            matches=task_matches,
        )

    def _get_encoder(self) -> SkillEncoder:
        if self._encoder is None:
            with self._encoder_lock:
                if self._encoder is None:
                    self._encoder = self._encoder_factory()
        return self._encoder

    @staticmethod
    def _skill_profiles(
        tasks: Sequence[Task], workers: Sequence[Worker]
    ) -> tuple[
        dict[UUID, list[tuple[Skill, int]]],
        dict[UUID, list[tuple[Skill, int]]],
    ]:
        requirements: dict[UUID, list[tuple[Skill, int]]] = {}
        profiles: dict[UUID, list[tuple[Skill, int]]] = {}
        normalized_names: dict[str, UUID] = {}
        all_skills: list[Skill] = []

        for task in tasks:
            requirements[task.id] = []
            for requirement in task.skill_requirements:
                if requirement.skill is None:
                    raise DomainValidationError(
                        "MATCHING_SKILL_REFERENCE_INVALID",
                        "A task references a missing skill profile.",
                    )
                requirements[task.id].append((requirement.skill, requirement.proficiency_level))
                all_skills.append(requirement.skill)
        for worker in workers:
            profiles[worker.id] = []
            for worker_skill in worker.skills:
                if worker_skill.skill is None:
                    raise DomainValidationError(
                        "MATCHING_SKILL_REFERENCE_INVALID",
                        "A worker references a missing skill profile.",
                    )
                profiles[worker.id].append((worker_skill.skill, worker_skill.proficiency_level))
                all_skills.append(worker_skill.skill)

        for skill in all_skills:
            normalized = normalize_skill_name(skill.name)
            if not normalized:
                raise DomainValidationError(
                    "MATCHING_SKILL_NAME_EMPTY", "Skill names must not be blank."
                )
            previous_id = normalized_names.setdefault(normalized, skill.id)
            if previous_id != skill.id:
                raise DomainValidationError(
                    "NORMALIZED_SKILL_NAME_COLLISION",
                    "Multiple skill records have the same normalized name.",
                    {"normalized_skill": normalized},
                )

        for skill_set in (*requirements.values(), *profiles.values()):
            skill_set.sort(key=lambda item: normalize_skill_name(item[0].name))
        return requirements, profiles

    @staticmethod
    def _ensure_model_consistency(db: Session, encoder: SkillEncoder) -> None:
        previous = db.scalar(
            select(MatchingRun)
            .order_by(MatchingRun.created_at.desc(), MatchingRun.id.desc())
            .limit(1)
        )
        if previous is None:
            return
        current_model = (
            encoder.model_name,
            encoder.model_revision,
            encoder.encoder_version,
            encoder.dimension,
        )
        previous_model = (
            previous.embedding_model,
            previous.model_revision,
            previous.encoder_version,
            previous.embedding_dimension,
        )
        if current_model != previous_model:
            raise ConflictError(
                "The embedding model/version differs from recorded matching runs. "
                "Keep one embedding configuration across experiments."
            )

    @staticmethod
    def _get_embeddings(
        db: Session, encoder: SkillEncoder, texts: set[str]
    ) -> dict[str, np.ndarray]:
        if encoder.dimension != EMBEDDING_DIMENSION:
            raise RuntimeError(
                f"Embedding dimension {encoder.dimension} does not match the stored "
                f"pgvector dimension {EMBEDDING_DIMENSION}."
            )
        if not texts:
            return {}

        text_by_hash = {embedding_text_hash(text): text for text in texts}
        rows = list(
            db.scalars(
                select(SkillEmbeddingCache).where(
                    SkillEmbeddingCache.text_hash.in_(text_by_hash),
                    SkillEmbeddingCache.embedding_model == encoder.model_name,
                    SkillEmbeddingCache.model_revision == encoder.model_revision,
                    SkillEmbeddingCache.encoder_version == encoder.encoder_version,
                )
            )
        )
        cached = {row.text_hash: row for row in rows}
        missing_hashes = [key for key in text_by_hash if key not in cached]
        if missing_hashes:
            new_vectors = MatchingService._encode_missing(
                encoder,
                [text_by_hash[key] for key in missing_hashes],
            )
            new_rows = [
                SkillEmbeddingCache(
                    text_hash=text_hash,
                    normalized_text=text_by_hash[text_hash],
                    embedding_model=encoder.model_name,
                    model_revision=encoder.model_revision,
                    encoder_version=encoder.encoder_version,
                    embedding=vector.tolist(),
                )
                for text_hash, vector in zip(missing_hashes, new_vectors, strict=True)
            ]
            try:
                with db.begin_nested():
                    db.add_all(new_rows)
                    db.flush()
            except IntegrityError:
                logger.info("Concurrent matching request populated an embedding cache row")
            rows = list(
                db.scalars(
                    select(SkillEmbeddingCache).where(
                        SkillEmbeddingCache.text_hash.in_(text_by_hash),
                        SkillEmbeddingCache.embedding_model == encoder.model_name,
                        SkillEmbeddingCache.model_revision == encoder.model_revision,
                        SkillEmbeddingCache.encoder_version == encoder.encoder_version,
                    )
                )
            )
            cached = {row.text_hash: row for row in rows}
            missing_after_race = set(text_by_hash) - set(cached)
            if missing_after_race:
                raise RuntimeError("Embedding cache rows could not be persisted.")

        return {
            text_hash: MatchingService._stored_vector(cached[text_hash].embedding)
            for text_hash in text_by_hash
        }

    @staticmethod
    def _encode_missing(encoder: SkillEncoder, texts: Sequence[str]) -> np.ndarray:
        vectors = np.asarray(encoder.encode(texts), dtype=np.float32)
        expected_shape = (len(texts), EMBEDDING_DIMENSION)
        if vectors.shape != expected_shape:
            raise RuntimeError(
                f"Embedding encoder returned shape {vectors.shape}; expected {expected_shape}."
            )
        if not np.isfinite(vectors).all():
            raise RuntimeError("Embedding encoder returned non-finite vector values.")
        return vectors

    @staticmethod
    def _stored_vector(value: Any) -> np.ndarray:
        vector = np.asarray(value, dtype=np.float32)
        if vector.shape != (EMBEDDING_DIMENSION,) or not np.isfinite(vector).all():
            raise RuntimeError("A persisted embedding has an invalid dimension or value.")
        return vector

    @staticmethod
    def _match_pair(
        task_id: UUID,
        worker_id: UUID,
        requirements: Sequence[tuple[Skill, int]],
        profile: Sequence[tuple[Skill, int]],
        vectors: dict[str, np.ndarray],
    ) -> MatchingPairResult:
        profile_levels = {normalize_skill_name(skill.name): level for skill, level in profile}
        missing = [
            skill.name
            for skill, _required_level in requirements
            if normalize_skill_name(skill.name) not in profile_levels
        ]
        gaps = [
            ProficiencyGap(
                skill_name=skill.name,
                required_level=required_level,
                worker_level=profile_levels[normalize_skill_name(skill.name)],
            )
            for skill, required_level in requirements
            if normalize_skill_name(skill.name) in profile_levels
            and profile_levels[normalize_skill_name(skill.name)] < required_level
        ]
        eligible = not missing and not gaps

        requirement_scores: list[float] = []
        for required_skill, _required_level in requirements:
            requirement_vector = vectors[
                embedding_text_hash(
                    skill_embedding_text(required_skill.name, required_skill.description)
                )
            ]
            candidate_scores = [
                score
                for worker_skill, _worker_level in profile
                if (
                    score := cosine_similarity(
                        requirement_vector,
                        vectors[
                            embedding_text_hash(
                                skill_embedding_text(worker_skill.name, worker_skill.description)
                            )
                        ],
                    )
                )
                is not None
            ]
            if candidate_scores:
                requirement_scores.append(max(candidate_scores))
        score = float(np.mean(requirement_scores)) if requirement_scores else None
        explanation = MatchingService._explain(eligible, requirements, missing, gaps, score)
        return MatchingPairResult(
            task_id=task_id,
            worker_id=worker_id,
            eligible=eligible,
            cosine_similarity=score,
            missing_skills=missing,
            proficiency_gaps=gaps,
            explanation=explanation,
        )

    @staticmethod
    def _explain(
        eligible: bool,
        requirements: Sequence[tuple[Skill, int]],
        missing: list[str],
        gaps: list[ProficiencyGap],
        score: float | None,
    ) -> str:
        if not requirements:
            return (
                "No skill requirements were recorded; strict eligibility is satisfied "
                "and cosine similarity is undefined."
            )
        if eligible:
            qualification = "Eligible: all required skills and proficiency levels are satisfied."
        else:
            reasons: list[str] = []
            if missing:
                reasons.append(f"missing skills: {', '.join(missing)}")
            if gaps:
                reasons.append(
                    "insufficient proficiency: "
                    + ", ".join(
                        f"{gap.skill_name} requires {gap.required_level}, "
                        f"worker has {gap.worker_level}"
                        for gap in gaps
                    )
                )
            qualification = f"Not eligible: {'; '.join(reasons)}."
        if score is None:
            compatibility = "No non-zero vector comparison was available."
        else:
            compatibility = f"Soft cosine compatibility is {score:.4f}."
        return (
            f"{qualification} {compatibility} Cosine similarity is informational only "
            "and does not determine eligibility."
        )

    @staticmethod
    def _to_response(run: MatchingRun) -> MatchingRunResponse:
        return MatchingRunResponse(
            matching_run_id=run.id,
            project_id=run.project_id,
            created_at=run.created_at,
            execution_time_seconds=float(run.execution_time),
            embedding_model=run.embedding_model,
            model_revision=run.model_revision,
            encoder_version=run.encoder_version,
            embedding_dimension=run.embedding_dimension,
            task_ids=run.task_ids,
            worker_ids=run.worker_ids,
            eligibility_matrix=run.eligibility_matrix,
            compatibility_matrix=run.compatibility_matrix,
            matches=[MatchingPairResult.model_validate(item) for item in run.pair_results],
        )


matching_service = MatchingService()
