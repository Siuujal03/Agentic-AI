from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def test_initial_migration_preserves_existing_tables_and_data(tmp_path: Path) -> None:
    database_path = tmp_path / "migration-test.sqlite"
    database_url = f"sqlite:///{database_path.as_posix()}"
    existing_engine = create_engine(database_url)
    with existing_engine.begin() as connection:
        connection.execute(text("CREATE TABLE preexisting_records (value TEXT NOT NULL)"))
        connection.execute(text("INSERT INTO preexisting_records (value) VALUES ('keep-me')"))

    repository_root = Path(__file__).resolve().parents[2]
    config = Config(str(repository_root / "alembic.ini"))
    config.set_main_option("script_location", str(repository_root / "backend" / "alembic"))
    config.attributes["database_url"] = database_url
    command.upgrade(config, "head")
    command.check(config)

    inspector = inspect(existing_engine)
    assert "preexisting_records" in inspector.get_table_names()
    assert {
        "projects",
        "workers",
        "skills",
        "worker_skills",
        "tasks",
        "task_skill_requirements",
        "task_dependencies",
        "worker_availability",
        "schedules",
        "schedule_projects",
        "assignments",
        "schedule_events",
        "agent_executions",
        "experiments",
        "experiment_metrics",
        "experiment_trials",
        "audit_logs",
        "skill_embedding_cache",
        "matching_runs",
        "workflow_runs",
        "workflow_node_logs",
        "experiment_schedule_sources",
    }.issubset(inspector.get_table_names())
    assert {
        "prompt_version",
        "structured_output",
        "validation_result",
    }.issubset({column["name"] for column in inspector.get_columns("agent_executions")})
    assert {
        "objective_formulation",
        "objective_weights",
        "solver_status",
        "solver_name",
        "solver_version",
        "objective_breakdown",
        "validation_result",
        "input_snapshot",
        "solver_configuration",
        "result_payload",
    }.issubset({column["name"] for column in inspector.get_columns("schedules")})
    assert "objective_formulation" in {
        column["name"] for column in inspector.get_columns("experiments")
    }
    assert {
        "experiment_id",
        "instance_id",
        "scenario",
        "baseline",
        "repetition",
        "metrics",
        "result_payload",
    }.issubset({column["name"] for column in inspector.get_columns("experiment_trials")})
    assert {
        "experiment_id",
        "schedule_id",
        "input_snapshot_sha256",
        "result_payload_sha256",
        "schedule_status_at_experiment_start",
        "objective_formulation",
        "objective_weights",
        "solver_configuration",
        "solver_status",
    }.issubset({column["name"] for column in inspector.get_columns("experiment_schedule_sources")})
    schedule_source_fks = inspector.get_foreign_keys("experiment_schedule_sources")
    assert {item["referred_table"] for item in schedule_source_fks} == {
        "experiments",
        "schedules",
    }
    assert {
        "status",
        "current_node",
        "project_id",
        "schedule_id",
        "input_reference",
        "state_json",
        "human_decision",
        "decided_by",
        "decided_at",
    }.issubset({column["name"] for column in inspector.get_columns("workflow_runs")})
    assert {
        "workflow_run_id",
        "sequence",
        "node_name",
        "input_reference",
        "output_reference",
        "status",
    }.issubset({column["name"] for column in inspector.get_columns("workflow_node_logs")})
    with existing_engine.connect() as connection:
        assert connection.scalar(text("SELECT value FROM preexisting_records")) == "keep-me"
    existing_engine.dispose()
