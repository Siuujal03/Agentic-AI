import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { Plus, Save, UserRound } from "lucide-react";
import { api } from "../api";
import { Button, EmptyState, ErrorState, Field, FormMessage, formatDate, formatHours, LoadingState, PageHeader, Panel, StatusBadge, TableEmpty } from "../components/ui";
import { useResource } from "../hooks/useResource";
import type { Availability, Skill, WorkerInput } from "../types";

export function WorkforcePage() {
  const load = useCallback(async () => {
    const [workers, skills] = await Promise.all([api.workforce.workers(), api.workforce.skills()]);
    return { workers: workers.items, skills: skills.items };
  }, []);
  const { data, loading, error, reload } = useResource(load);
  const [creating, setCreating] = useState(false);
  const [message, setMessage] = useState("");
  const [formError, setFormError] = useState<Error | null>(null);

  const createWorker = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setFormError(null);
    setMessage("");
    try {
      const input: WorkerInput = {
        name: String(form.get("name") ?? "").trim(),
        role: String(form.get("role") ?? "").trim() || null,
        capacity: Number(form.get("capacity")),
        availability_status: String(form.get("availability_status")) as WorkerInput["availability_status"],
      };
      await api.workforce.createWorker(input);
      setCreating(false);
      setMessage("Worker profile created.");
      reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to create worker."));
    }
  };

  const createSkill = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setFormError(null);
    try {
      await api.workforce.createSkill({
        name: String(form.get("skill_name") ?? "").trim(),
        description: String(form.get("skill_description") ?? "").trim() || null,
      });
      setMessage("Skill added to the registry.");
      (event.currentTarget as HTMLFormElement).reset();
      reload();
    } catch (cause) {
      setFormError(cause instanceof Error ? cause : new Error("Unable to create skill."));
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Shared workforce"
        title="Workforce"
        description="Review worker capacity, availability, profiles, and normalized skill definitions."
        actions={<Button onClick={() => setCreating((value) => !value)}><Plus className="h-4 w-4" />Add worker</Button>}
      />
      {loading && <LoadingState label="Loading workers and skills…" />}
      {error && <ErrorState error={error} retry={reload} />}
      {formError && <ErrorState error={formError} />}
      <FormMessage>{message}</FormMessage>
      {data && (
        <div className="space-y-5">
          {creating && (
            <Panel title="Create worker profile">
              <form className="grid gap-3 md:grid-cols-4" onSubmit={createWorker}>
                <Field label="Name"><input className="input" name="name" required maxLength={200} /></Field>
                <Field label="Role"><input className="input" name="role" maxLength={120} /></Field>
                <Field label="Capacity (hours)"><input className="input" name="capacity" type="number" min="0" step="0.01" required /></Field>
                <Field label="Availability status">
                  <select className="select" name="availability_status">
                    <option value="available">Available</option><option value="busy">Busy</option><option value="unavailable">Unavailable</option>
                  </select>
                </Field>
                <div className="md:col-span-4"><Button type="submit">Create profile</Button></div>
              </form>
            </Panel>
          )}
          <div className="grid gap-5 xl:grid-cols-[1.4fr_0.6fr]">
            <Panel title="Worker profiles" description={`${data.workers.length} workers available to the scheduling portfolio.`}>
              {data.workers.length ? (
                <div className="data-table-wrap">
                  <table className="data-table">
                    <thead><tr><th>Worker</th><th>Role</th><th>Capacity</th><th>Status</th><th>Profile</th></tr></thead>
                    <tbody>
                      {data.workers.map((worker) => (
                        <tr key={worker.id}>
                          <td><p className="font-semibold text-ink">{worker.name}</p><p className="mt-1 font-mono text-[9px] text-muted">{worker.id}</p></td>
                          <td>{worker.role ?? "—"}</td>
                          <td>{worker.capacity} h</td>
                          <td><StatusBadge value={worker.availability_status} /></td>
                          <td><Link className="text-xs font-semibold text-brand hover:underline" to={`/workforce/${worker.id}`}>Open profile</Link></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No worker profiles" description="Add workers before attempting skill matching or scheduling." />}
            </Panel>
            <Panel title="Skill registry" description="Skill proficiency is separate from semantic compatibility.">
              <form className="space-y-3 border-b border-line pb-4" onSubmit={createSkill}>
                <Field label="Skill name"><input className="input" name="skill_name" required maxLength={120} placeholder="e.g. Data engineering" /></Field>
                <Field label="Description"><textarea className="textarea min-h-[65px]" name="skill_description" /></Field>
                <Button type="submit"><Plus className="h-4 w-4" />Add skill</Button>
              </form>
              <div className="mt-4 flex flex-wrap gap-2">
                {data.skills.map((skill) => <span key={skill.id} className="rounded-full bg-slate-100 px-3 py-1.5 text-[11px] text-slate-700" title={skill.description ?? undefined}>{skill.name}</span>)}
                {!data.skills.length && <span className="text-xs text-muted">No skill definitions registered.</span>}
              </div>
            </Panel>
          </div>
        </div>
      )}
    </>
  );
}

export function WorkerDetailPage() {
  const { workerId = "" } = useParams();
  const load = useCallback(async () => {
    const [worker, skills, workerSkills, availabilityPage, schedulesPage] = await Promise.all([
      api.workforce.getWorker(workerId),
      api.workforce.skills(),
      api.workforce.workerSkills(workerId),
      api.workforce.availability(workerId),
      api.scheduling.list(),
    ]);
    const schedule = schedulesPage.items[0] ? await api.scheduling.get(schedulesPage.items[0].id) : null;
    return { worker, skills: skills.items, workerSkills, availability: availabilityPage.items, schedule };
  }, [workerId]);
  const { data, loading, error, reload } = useResource(load);
  const [skillLevels, setSkillLevels] = useState<Record<string, number>>({});
  const [availabilityMessage, setAvailabilityMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState<Error | null>(null);

  useEffect(() => {
    if (!data) return;
    setSkillLevels(Object.fromEntries(data.workerSkills.map((item) => [item.skill_id, item.proficiency_level])));
  }, [data]);

  const workload = data?.schedule?.worker_workloads.find((item) => item.worker_id === workerId);

  const saveSkills = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!data) return;
    setErrorMessage(null);
    setAvailabilityMessage("");
    try {
      const skills: Array<{ skill_id: string; proficiency_level: number }> = Object.entries(skillLevels)
        .filter(([, level]) => level > 0)
        .map(([skill_id, proficiency_level]) => ({ skill_id, proficiency_level }));
      await api.workforce.replaceWorkerSkills(workerId, skills);
      setAvailabilityMessage("Worker skill profile saved.");
      reload();
    } catch (cause) {
      setErrorMessage(cause instanceof Error ? cause : new Error("Unable to save skill profile."));
    }
  };

  const addAvailability = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setErrorMessage(null);
    try {
      const toIso = (value: FormDataEntryValue | null) => new Date(String(value)).toISOString().replace(/\.\d{3}Z$/, "Z");
      await api.workforce.addAvailability(workerId, {
        start_time: toIso(form.get("start_time")),
        end_time: toIso(form.get("end_time")),
        availability_type: String(form.get("availability_type")),
      });
      setAvailabilityMessage("Availability interval added.");
      (event.currentTarget as HTMLFormElement).reset();
      reload();
    } catch (cause) {
      setErrorMessage(cause instanceof Error ? cause : new Error("Unable to add availability."));
    }
  };

  const saveWorker = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!data) return;
    const form = new FormData(event.currentTarget);
    setErrorMessage(null);
    try {
      await api.workforce.updateWorker(workerId, {
        name: String(form.get("name") ?? "").trim(),
        role: String(form.get("role") ?? "").trim() || null,
        capacity: Number(form.get("capacity")),
        availability_status: String(form.get("availability_status")) as WorkerInput["availability_status"],
      });
      setAvailabilityMessage("Worker profile updated.");
      reload();
    } catch (cause) {
      setErrorMessage(cause instanceof Error ? cause : new Error("Unable to update worker profile."));
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Worker profile"
        title={data?.worker.name ?? "Worker"}
        description={data?.worker.role ?? "Worker skills, availability intervals, and latest schedule workload."}
        actions={<Link className="button button-secondary" to="/workforce">All workers</Link>}
      />
      {loading && <LoadingState />}
      {error && <ErrorState error={error} retry={reload} />}
      {errorMessage && <ErrorState error={errorMessage} />}
      <FormMessage>{availabilityMessage}</FormMessage>
      {data && (
        <div className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <div className="metric-card"><p className="text-xs text-muted">Availability</p><div className="mt-3"><StatusBadge value={data.worker.availability_status} /></div></div>
            <div className="metric-card"><p className="text-xs text-muted">Capacity</p><p className="mt-3 text-xl font-semibold">{data.worker.capacity} h</p></div>
            <div className="metric-card"><p className="text-xs text-muted">Latest assigned workload</p><p className="mt-3 text-xl font-semibold">{formatHours(workload?.workload_seconds)}</p></div>
            <div className="metric-card"><p className="text-xs text-muted">Skill count</p><p className="mt-3 text-xl font-semibold">{data.workerSkills.length}</p></div>
          </div>
          <div className="grid gap-5 xl:grid-cols-2">
            <Panel title="Worker profile" description="Capacity and availability are directly enforced by scheduling constraints.">
              <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveWorker}>
                <Field label="Name"><input className="input" name="name" required defaultValue={data.worker.name} /></Field>
                <Field label="Role"><input className="input" name="role" defaultValue={data.worker.role ?? ""} /></Field>
                <Field label="Capacity (hours)"><input className="input" name="capacity" type="number" min="0" step="0.01" required defaultValue={data.worker.capacity} /></Field>
                <Field label="Availability status">
                  <select className="select" name="availability_status" defaultValue={data.worker.availability_status}>
                    <option value="available">Available</option><option value="busy">Busy</option><option value="unavailable">Unavailable</option>
                  </select>
                </Field>
                <div className="sm:col-span-2"><Button type="submit"><Save className="h-4 w-4" />Save worker profile</Button></div>
              </form>
            </Panel>
            <Panel title="Skill profile" description="Proficiency 1–5 is a hard eligibility input.">
              <form onSubmit={saveSkills}>
                <div className="space-y-2">
                  {data.skills.map((skill: Skill) => (
                    <div key={skill.id} className="flex items-center justify-between gap-3 rounded-lg border border-line p-3">
                      <div><p className="text-xs font-semibold text-ink">{skill.name}</p><p className="mt-1 text-[10px] text-muted">{skill.description ?? "No description"}</p></div>
                      <select
                        className="select max-w-[135px]"
                        aria-label={`${skill.name} proficiency`}
                        value={skillLevels[skill.id] ?? 0}
                        onChange={(event) => setSkillLevels((levels) => ({ ...levels, [skill.id]: Number(event.target.value) }))}
                      >
                        <option value={0}>Not assigned</option>
                        {[1, 2, 3, 4, 5].map((level) => <option key={level} value={level}>{level} · {["", "Basic", "Working", "Proficient", "Advanced", "Expert"][level]}</option>)}
                      </select>
                    </div>
                  ))}
                  {!data.skills.length && <EmptyState title="No skill definitions" description="Add skills in the workforce registry before assigning a profile." />}
                </div>
                <Button className="mt-4" type="submit"><Save className="h-4 w-4" />Save skill profile</Button>
              </form>
            </Panel>
            <Panel title="Availability calendar" description="Intervals are consumed by the optimizer as hard scheduling bounds." action={<StatusBadge value={data.worker.availability_status} />}>
              <form className="grid gap-3 sm:grid-cols-2" onSubmit={addAvailability}>
                <Field label="Start"><input className="input" type="datetime-local" name="start_time" step="1" required /></Field>
                <Field label="End"><input className="input" type="datetime-local" name="end_time" step="1" required /></Field>
                <Field label="Interval type">
                  <select className="select" name="availability_type">
                    <option value="available">Available</option><option value="unavailable">Unavailable</option><option value="leave">Leave</option><option value="other">Other</option>
                  </select>
                </Field>
                <div className="flex items-end"><Button type="submit"><Plus className="h-4 w-4" />Add interval</Button></div>
              </form>
              <div className="mt-4 data-table-wrap">
                <table className="data-table">
                  <thead><tr><th>Start</th><th>End</th><th>Type</th></tr></thead>
                  <tbody>
                    {data.availability.map((item: Availability) => <tr key={item.id}><td>{formatDate(item.start_time)}</td><td>{formatDate(item.end_time)}</td><td><StatusBadge value={item.availability_type} /></td></tr>)}
                    {!data.availability.length && <TableEmpty colSpan={3} text="No availability intervals have been recorded." />}
                  </tbody>
                </table>
              </div>
            </Panel>
          </div>
          <Panel title="Current portfolio assignment" description="Workload below is read from the latest schedule response, not recomputed in the browser.">
            {workload ? (
              <div className="flex items-center gap-3 text-sm"><UserRound className="h-4 w-4 text-brand" />{formatHours(workload.workload_seconds)} of {formatHours(workload.capacity_seconds)} assigned in the latest schedule.</div>
            ) : <EmptyState title="No workload in latest schedule" description="This worker does not appear in the latest schedule result." />}
          </Panel>
        </div>
      )}
    </>
  );
}
