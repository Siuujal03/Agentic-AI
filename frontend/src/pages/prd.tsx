import { useState, type FormEvent } from "react";
import { Check, CircleHelp, FileUp, LoaderCircle, Plus, Send, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import { api, rememberWorkflow } from "../api";
import { Button, ErrorState, Field, FormMessage, InlineNotice, PageHeader, Panel, StatusBadge } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { ParsedSkill, ParsedTask, ParsedTaskGraph, WorkflowRun } from "../types";

function evidenceFor(origin: "explicit" | "inferred" | "unknown", value: string): string | null {
  return origin === "unknown" ? null : value;
}

function editableOrigin(value: unknown): "explicit" | "inferred" | "unknown" {
  return value === null || value === undefined || value === "" ? "unknown" : "explicit";
}

function clearComputedStatus(graph: ParsedTaskGraph): ParsedTaskGraph {
  return { ...graph, status: "needs_clarification", is_schedulable: false };
}

function datetimeLocalToUtc(value: string): string | null {
  return value ? new Date(value).toISOString().replace(/\.\d{3}Z$/, "Z") : null;
}

function utcToDatetimeLocal(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
}

export function PrdPage() {
  const projects = useResource(api.projects.list);
  const [targetProjectId, setTargetProjectId] = useState("");
  const [projectDescription, setProjectDescription] = useState("");
  const [prdText, setPrdText] = useState("");
  const [file, setFile] = useState<File | undefined>();
  const [graph, setGraph] = useState<ParsedTaskGraph | null>(null);
  const [validatedGraph, setValidatedGraph] = useState<ParsedTaskGraph | null>(null);
  const [workflow, setWorkflow] = useState<WorkflowRun | null>(null);
  const [working, setWorking] = useState<"parse" | "validate" | "workflow" | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [message, setMessage] = useState("");

  const changed = (next: ParsedTaskGraph) => {
    setGraph(clearComputedStatus(next));
    setValidatedGraph(null);
    setWorkflow(null);
    setMessage("");
  };

  const parse = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setWorking("parse");
    setError(null);
    setMessage("");
    setGraph(null);
    setValidatedGraph(null);
    setWorkflow(null);
    try {
      const result = await api.prd.parse(projectDescription, prdText, file);
      setGraph(result);
      setMessage("PRD parsed. Review and confirm all inferred or missing values before continuing.");
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("PRD parsing failed."));
    } finally {
      setWorking(null);
    }
  };

  const validate = async () => {
    if (!graph) return;
    setWorking("validate");
    setError(null);
    setMessage("");
    try {
      const result = await api.prd.validate(graph);
      setGraph(result);
      setValidatedGraph(result);
      setMessage(
        result.status === "complete"
          ? "Backend graph validation passed. The task identifiers, dependencies, and required fields are ready for workflow submission."
          : "The backend validated the DAG, but schedule-relevant information still needs clarification.",
      );
    } catch (cause) {
      setValidatedGraph(null);
      setError(cause instanceof Error ? cause : new Error("Graph validation failed."));
    } finally {
      setWorking(null);
    }
  };

  const startWorkflow = async () => {
    if (!validatedGraph || validatedGraph.status !== "complete") return;
    setWorking("workflow");
    setError(null);
    try {
      const now = new Date();
      now.setMilliseconds(0);
      const result = await api.workflows.start({
        project_description: projectDescription.trim(),
        prd_text: prdText.trim() || null,
        planning_start: now.toISOString(),
        objective_weights: { alpha: 0.25, beta: 0.25, gamma: 0.25, delta: 0.25 },
        time_limit_seconds: 60,
        target_project_id: targetProjectId || null,
        corrected_task_graph: validatedGraph,
      });
      rememberWorkflow(result.id);
      setWorkflow(result);
      setMessage(
        result.status === "awaiting_approval"
          ? "The human-corrected graph was submitted. The workflow produced a proposal and is waiting for human approval."
          : `Workflow started with status: ${result.status.replaceAll("_", " ")}.`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error("Unable to start the approval workflow."));
    } finally {
      setWorking(null);
    }
  };

  const updateProject = (patch: Partial<ParsedTaskGraph["project"]>) => {
    if (!graph) return;
    const project = { ...graph.project, ...patch };
    if ("name" in patch) project.name = patch.name ?? null;
    if ("description" in patch) project.description = patch.description ?? null;
    if ("deadline" in patch) {
      const origin = editableOrigin(patch.deadline);
      project.deadline_origin = origin;
      project.deadline_evidence = evidenceFor(origin, "Confirmed by human review.");
    }
    if ("priority" in patch) {
      const origin = editableOrigin(patch.priority);
      project.priority_origin = origin;
      project.priority_evidence = evidenceFor(origin, "Confirmed by human review.");
    }
    changed({ ...graph, project });
  };

  const updateTask = (index: number, patch: Partial<ParsedTask>) => {
    if (!graph) return;
    const tasks = graph.tasks.map((task, taskIndex) => {
      if (taskIndex !== index) return task;
      const updated = { ...task, ...patch };
      if ("estimated_duration" in patch) {
        const origin = editableOrigin(patch.estimated_duration);
        updated.duration_origin = origin;
        updated.duration_evidence = evidenceFor(origin, "Confirmed by human review.");
      }
      if ("priority" in patch) {
        const origin = editableOrigin(patch.priority);
        updated.priority_origin = origin;
        updated.priority_evidence = evidenceFor(origin, "Confirmed by human review.");
      }
      if ("release_time" in patch) {
        const origin = editableOrigin(patch.release_time);
        updated.release_time_origin = origin;
        updated.release_time_evidence = evidenceFor(origin, "Confirmed by human review.");
      }
      return updated;
    });
    changed({ ...graph, tasks });
  };

  const updateSkills = (taskIndex: number, skills: ParsedSkill[]) => {
    const task = graph?.tasks[taskIndex];
    if (!graph || !task) return;
    updateTask(taskIndex, {
      required_skills: skills,
      skills_origin: "explicit",
      skills_evidence: "Human confirmed the required skill list.",
    });
  };

  const updateDependencies = (index: number, text: string) => {
    const task = graph?.tasks[index];
    if (!task) return;
    const dependencies = text.split(",").map((value) => value.trim()).filter(Boolean);
    const origin = text.trim() ? "explicit" : "unknown";
    updateTask(index, {
      dependencies: text.trim() ? dependencies : null,
      dependencies_origin: origin,
      dependencies_evidence: evidenceFor(origin, "Confirmed by human review."),
    });
  };

  return (
    <>
      <PageHeader
        eyebrow="Requirements intake"
        title="PRD upload and parsing"
        description="Extract a task graph, review its evidence and missing information, correct values, validate the DAG on the backend, then submit that exact graph for scheduling and approval."
      />
      <div className="space-y-5">
        <Panel title="Source material" description="PDF extraction and parsing run through the configured backend provider.">
          <form onSubmit={parse} className="grid gap-4 md:grid-cols-2">
            <Field label="Attach to an existing project (optional)" className="md:col-span-2">
              <select
                className="input"
                value={targetProjectId}
                onChange={(event) => setTargetProjectId(event.target.value)}
                disabled={projects.loading || !projects.data}
              >
                <option value="">Create a project from the confirmed PRD graph</option>
                {(projects.data?.items ?? [])
                  .filter((project) => project.status === "planned" || project.status === "active")
                  .map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name} · {project.status}
                    </option>
                  ))}
              </select>
              {projects.error && <ErrorState error={projects.error} retry={projects.reload} />}
              {targetProjectId && (
                <span className="mt-1 block text-[10px] text-muted">
                  The project must not already contain tasks. Existing project details are preserved.
                </span>
              )}
            </Field>
            <Field label="Project description" className="md:col-span-2">
              <textarea
                className="textarea"
                required
                maxLength={100000}
                value={projectDescription}
                onChange={(event) => setProjectDescription(event.target.value)}
                placeholder="Describe the intended project outcome and constraints."
              />
            </Field>
            <Field label="PRD text (optional)">
              <textarea
                className="textarea"
                maxLength={100000}
                value={prdText}
                onChange={(event) => setPrdText(event.target.value)}
                placeholder="Paste requirements, acceptance criteria, or other relevant context."
              />
            </Field>
            <Field label="Upload document (optional)" hint="PDF and text documents are extracted locally by the backend.">
              <label className="flex min-h-[100px] cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4 text-center text-xs text-muted hover:bg-slate-100">
                <FileUp className="mb-2 h-5 w-5 text-brand" />
                <span>{file?.name ?? "Choose a PDF or text file"}</span>
                <input
                  className="sr-only"
                  type="file"
                  accept=".pdf,.txt,text/plain,application/pdf"
                  onChange={(event) => setFile(event.currentTarget.files?.[0])}
                />
              </label>
            </Field>
            <div className="md:col-span-2">
              <Button type="submit" disabled={working !== null || !projectDescription.trim()}>
                {working === "parse" ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <FileUp className="h-4 w-4" />}
                {working === "parse" ? "Parsing…" : "Parse requirements"}
              </Button>
            </div>
          </form>
        </Panel>

        {error && <ErrorState error={error} />}
        <FormMessage>{message}</FormMessage>

        {graph && (
          <>
            <Panel
              title="Project details"
              description="Values with provenance are editable. Human changes are sent to the backend for authoritative revalidation."
              action={<StatusBadge value={validatedGraph?.status ?? graph.status} />}
            >
              <div className="grid gap-4 md:grid-cols-2">
                <Field label="Project name">
                  <input className="input" value={graph.project.name ?? ""} onChange={(event) => updateProject({ name: event.target.value })} />
                </Field>
                <Field label="Priority">
                  <input className="input" type="number" min="0" step="1" value={graph.project.priority ?? ""} onChange={(event) => updateProject({ priority: event.target.value === "" ? null : Number(event.target.value) })} />
                </Field>
                <Field label="Deadline">
                  <input className="input" type="date" value={graph.project.deadline ?? ""} onChange={(event) => updateProject({ deadline: event.target.value || null })} />
                </Field>
                <Field label="Project description" className="md:col-span-2">
                  <textarea className="textarea" value={graph.project.description ?? ""} onChange={(event) => updateProject({ description: event.target.value || null })} />
                </Field>
              </div>
            </Panel>

            {graph.clarification_questions.length > 0 && (
              <Panel title="Missing information" description="The parser does not silently invent scheduling inputs. Resolve these points before the workflow can schedule.">
                <ul className="space-y-2">
                  {graph.clarification_questions.map((question) => (
                    <li key={question} className="flex items-start gap-2 text-xs text-amber">
                      <CircleHelp className="mt-0.5 h-4 w-4 shrink-0" />{question}
                    </li>
                  ))}
                </ul>
              </Panel>
            )}

            <Panel title="Extracted task graph" description="Dependencies refer to predecessor task IDs. Duration is in hours; proficiency level is 1–5.">
              <div className="space-y-4">
                {graph.tasks.map((task, index) => (
                  <article key={task.task_id} className="rounded-xl border border-line p-4">
                    <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="font-mono text-[10px] text-muted">{task.task_id}</p>
                        <h3 className="mt-1 text-sm font-semibold text-ink">{task.title || "Untitled task"}</h3>
                      </div>
                      {task.assumptions.length > 0 && <StatusBadge value="assumptions present" />}
                    </div>
                    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                      <Field label="Title">
                        <input className="input" value={task.title} onChange={(event) => updateTask(index, { title: event.target.value })} />
                      </Field>
                      <Field label="Estimated duration (hours)" hint={`${task.duration_origin} · ${task.duration_evidence ?? "No source evidence"}`}>
                        <input className="input" type="number" min="0.01" step="0.01" value={task.estimated_duration ?? ""} onChange={(event) => updateTask(index, { estimated_duration: event.target.value === "" ? null : Number(event.target.value) })} />
                      </Field>
                      <Field label="Priority">
                        <input className="input" type="number" min="0" step="1" value={task.priority ?? ""} onChange={(event) => updateTask(index, { priority: event.target.value === "" ? null : Number(event.target.value) })} />
                      </Field>
                      <Field label="Predecessor task IDs" hint="Comma-separated IDs; backend checks references and cycles.">
                        <input className="input" value={(task.dependencies ?? []).join(", ")} onChange={(event) => updateDependencies(index, event.target.value)} />
                      </Field>
                      <Field label="Release time" hint={`${task.release_time_origin} · ${task.release_time_evidence ?? "No release time stated"}`}>
                        <input
                          className="input"
                          type="datetime-local"
                          step="1"
                          value={utcToDatetimeLocal(task.release_time)}
                          onChange={(event) => updateTask(index, { release_time: datetimeLocalToUtc(event.target.value) })}
                        />
                      </Field>
                      <Field label="Task description" className="md:col-span-2 xl:col-span-4">
                        <textarea className="textarea min-h-[64px]" value={task.description ?? ""} onChange={(event) => updateTask(index, { description: event.target.value || null })} />
                      </Field>
                    </div>
                    <button
                      type="button"
                      className="mt-2 text-xs font-semibold text-brand hover:underline"
                      onClick={() => updateTask(index, {
                        dependencies: [],
                        dependencies_origin: "explicit",
                        dependencies_evidence: "Human confirmed this task has no predecessors.",
                      })}
                    >
                      Confirm no predecessors
                    </button>
                    <div className="mt-4">
                      <div className="mb-2 flex items-center justify-between">
                        <p className="text-xs font-semibold text-ink">Required skills</p>
                        <Button
                          variant="secondary"
                          type="button"
                          onClick={() => updateSkills(index, [...(task.required_skills ?? []), { name: "", proficiency_level: null, level_origin: "unknown", evidence: null }])}
                        >
                          <Plus className="h-3.5 w-3.5" />Add skill
                        </Button>
                      </div>
                      {task.required_skills === null && (
                        <InlineNotice tone="warning">Skills were not specified. Add a skill or explicitly confirm that no specific skill is required.</InlineNotice>
                      )}
                      <div className="space-y-2">
                        {(task.required_skills ?? []).map((skill, skillIndex) => (
                          <div key={`${index}-${skillIndex}`} className="grid gap-2 sm:grid-cols-[1fr_150px_auto]">
                            <input
                              className="input"
                              aria-label={`Task ${task.task_id} skill ${skillIndex + 1}`}
                              value={skill.name}
                              placeholder="Skill name"
                              onChange={(event) => {
                                const skills = [...(task.required_skills ?? [])];
                                skills[skillIndex] = { ...skill, name: event.target.value, level_origin: skill.proficiency_level === null ? "unknown" : "explicit", evidence: skill.proficiency_level === null ? null : "Confirmed by human review." };
                                updateSkills(index, skills);
                              }}
                            />
                            <select
                              className="select"
                              aria-label={`Task ${task.task_id} proficiency ${skillIndex + 1}`}
                              value={skill.proficiency_level ?? ""}
                              onChange={(event) => {
                                const level = event.target.value ? Number(event.target.value) : null;
                                const skills = [...(task.required_skills ?? [])];
                                skills[skillIndex] = { ...skill, proficiency_level: level, level_origin: level === null ? "unknown" : "explicit", evidence: level === null ? null : "Confirmed by human review." };
                                updateSkills(index, skills);
                              }}
                            >
                              <option value="">Level needed</option>
                              {[1, 2, 3, 4, 5].map((level) => <option key={level} value={level}>{level} · {["", "Basic", "Working", "Proficient", "Advanced", "Expert"][level]}</option>)}
                            </select>
                            <Button variant="ghost" type="button" aria-label="Remove skill" onClick={() => updateSkills(index, (task.required_skills ?? []).filter((_, itemIndex) => itemIndex !== skillIndex))}><Trash2 className="h-4 w-4" /></Button>
                          </div>
                        ))}
                      </div>
                      {task.required_skills?.length === 0 && (
                        <button
                          type="button"
                          className="mt-2 text-xs font-semibold text-brand hover:underline"
                          onClick={() => updateTask(index, { skills_origin: "explicit", skills_evidence: "Human confirmed no specific skill requirements." })}
                        >
                          Confirm no specific skills are required
                        </button>
                      )}
                    </div>
                    {task.missing_information.length > 0 && (
                      <div className="mt-3 rounded-lg bg-amber-50 p-3 text-xs text-amber">
                        {task.missing_information.join(" · ")}
                      </div>
                    )}
                  </article>
                ))}
              </div>
            </Panel>

            <div className="flex flex-wrap items-center gap-2">
              <Button onClick={() => void validate()} disabled={working !== null}>
                {working === "validate" ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                Validate corrected graph
              </Button>
              <Button
                variant="secondary"
                onClick={() => void startWorkflow()}
                disabled={!validatedGraph || validatedGraph.status !== "complete" || working !== null}
              >
                {working === "workflow" ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                Confirm graph and start approval workflow
              </Button>
              {workflow && (
                <Link to={`/approvals?run=${workflow.id}`} className="button button-secondary">
                  Workflow {workflow.id.slice(0, 8)} · {workflow.status.replaceAll("_", " ")}
                </Link>
              )}
            </div>
            {validatedGraph?.status === "complete" && (
              <InlineNotice tone="success">
                Server-side validation passed. The workflow will use this corrected graph (no second LLM parse), then match, solve, independently validate, and pause for human approval.
              </InlineNotice>
            )}
          </>
        )}
      </div>
    </>
  );
}

