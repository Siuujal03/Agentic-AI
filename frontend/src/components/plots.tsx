import type { Data } from "plotly.js";
import { PlotlyChart } from "./plotly-chart";
import type { MetricSummary, ScheduledAssignment, WorkerWorkload } from "../types";

const colors = ["#3158d4", "#168a83", "#e7a738", "#805ad5", "#d05b6e", "#4299a1", "#718096"];

export function GanttPlot({
  assignments,
  workerNames,
  projectNames,
}: {
  assignments: ScheduledAssignment[];
  workerNames: Map<string, string>;
  projectNames: Map<string, string>;
}) {
  const y = assignments.map((item) => `${item.task_id.slice(0, 8)} · ${projectNames.get(item.project_id) ?? item.project_id.slice(0, 8)}`);
  const workerColors = new Map<string, string>();
  const data: Data[] = assignments.map((item, index) => {
    if (!workerColors.has(item.worker_id)) {
      workerColors.set(item.worker_id, colors[workerColors.size % colors.length]);
    }
    return {
      type: "bar",
      orientation: "h",
      name: workerNames.get(item.worker_id) ?? item.worker_id.slice(0, 8),
      y: [y[index]],
      x: [item.duration_seconds * 1000],
      base: [item.start_time],
      marker: { color: workerColors.get(item.worker_id) },
      customdata: [[
        workerNames.get(item.worker_id) ?? item.worker_id,
        projectNames.get(item.project_id) ?? item.project_id,
        item.start_time,
        item.end_time,
      ]],
      hovertemplate: "<b>%{y}</b><br>Worker: %{customdata[0]}<br>Project: %{customdata[1]}<br>Start: %{customdata[2]}<br>Finish: %{customdata[3]}<extra></extra>",
    };
  });
  return (
    <PlotlyChart
      data={data}
      layout={{
        autosize: true,
        height: Math.max(300, assignments.length * 38 + 100),
        margin: { l: 160, r: 24, t: 12, b: 55 },
        xaxis: { type: "date", title: { text: "Scheduled time" }, gridcolor: "#edf0f5" },
        yaxis: { autorange: "reversed", automargin: true },
        showlegend: true,
        legend: { orientation: "h", y: -0.22 },
        plot_bgcolor: "#ffffff",
        paper_bgcolor: "#ffffff",
        barmode: "overlay",
        font: { family: "Inter, system-ui, sans-serif", size: 11, color: "#536278" },
      }}
      config={{ responsive: true, displaylogo: false }}
      ariaLabel="Schedule Gantt chart"
      height={Math.max(300, assignments.length * 38 + 100)}
    />
  );
}

export function WorkloadPlot({
  workloads,
  workerNames,
}: {
  workloads: WorkerWorkload[];
  workerNames: Map<string, string>;
}) {
  const labels = workloads.map((worker) => workerNames.get(worker.worker_id) ?? worker.worker_id.slice(0, 8));
  const data: Data[] = [
    {
      type: "bar",
      name: "Assigned workload",
      x: labels,
      y: workloads.map((worker) => worker.workload_seconds / 3600),
      marker: { color: "#3158d4" },
      hovertemplate: "%{x}<br>Workload: %{y:.2f} h<extra></extra>",
    },
    {
      type: "bar",
      name: "Capacity",
      x: labels,
      y: workloads.map((worker) => worker.capacity_seconds / 3600),
      marker: { color: "#d9e2f5" },
      hovertemplate: "%{x}<br>Capacity: %{y:.2f} h<extra></extra>",
    },
  ];
  return (
    <PlotlyChart
      data={data}
      layout={{
        autosize: true,
        height: 300,
        margin: { l: 48, r: 16, t: 12, b: 60 },
        barmode: "group",
        xaxis: { automargin: true, tickangle: -20 },
        yaxis: { title: { text: "Hours" }, rangemode: "tozero", gridcolor: "#edf0f5" },
        legend: { orientation: "h", y: 1.15 },
        plot_bgcolor: "#ffffff",
        paper_bgcolor: "#ffffff",
        font: { family: "Inter, system-ui, sans-serif", size: 11, color: "#536278" },
      }}
      config={{ responsive: true, displaylogo: false }}
      ariaLabel="Worker workload distribution chart"
      height={300}
    />
  );
}

export function MetricsPlot({
  summaries,
  metric,
}: {
  summaries: MetricSummary[];
  metric: string;
}) {
  const grouped = summaries.filter((item) => item.metric_name === metric);
  const data: Data[] = [
    {
      type: "bar",
      x: grouped.map((item) => item.baseline.replaceAll("_", " ")),
      y: grouped.map((item) => item.mean),
      error_y: {
        type: "data",
        symmetric: false,
        array: grouped.map((item) =>
          item.confidence_interval && item.mean !== null
            ? Math.max(0, item.confidence_interval[1] - item.mean)
            : 0,
        ),
        arrayminus: grouped.map((item) =>
          item.confidence_interval && item.mean !== null
            ? Math.max(0, item.mean - item.confidence_interval[0])
            : 0,
        ),
        visible: true,
      },
      marker: { color: grouped.map((_, index) => colors[index % colors.length]) },
      customdata: grouped.map((item) => [item.sample_count, item.missing_count, item.undefined_count]),
      hovertemplate: "%{x}<br>Mean: %{y}<br>Samples: %{customdata[0]}<br>Missing: %{customdata[1]}<br>Undefined: %{customdata[2]}<extra></extra>",
    },
  ];
  return (
    <PlotlyChart
      data={data}
      layout={{
        autosize: true,
        height: 330,
        margin: { l: 60, r: 18, t: 20, b: 120 },
        xaxis: { automargin: true, tickangle: -28 },
        yaxis: { title: { text: grouped[0]?.unit ?? "Value" }, gridcolor: "#edf0f5" },
        plot_bgcolor: "#ffffff",
        paper_bgcolor: "#ffffff",
        font: { family: "Inter, system-ui, sans-serif", size: 10, color: "#536278" },
      }}
      config={{ responsive: true, displaylogo: false }}
      ariaLabel={`Experiment metric chart for ${metric}`}
      height={330}
    />
  );
}
