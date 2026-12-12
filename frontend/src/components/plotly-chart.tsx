import { useEffect, useRef, useState } from "react";
import type { Config, Data, Layout } from "plotly.js";

export function PlotlyChart({
  data,
  layout,
  config,
  ariaLabel,
  height,
}: {
  data: Data[];
  layout: Partial<Layout>;
  config?: Partial<Config>;
  ariaLabel: string;
  height: number;
}) {
  const container = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    let active = true;
    let purge: (() => void) | undefined;
    setError(null);
    void import("plotly.js-basic-dist-min")
      .then(({ default: Plotly }) => {
        if (!active) return;
        purge = () => Plotly.purge(element);
        return Plotly.newPlot(element, data, layout, config);
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : "Plotly could not render this chart.");
        }
      });
    return () => {
      active = false;
      purge?.();
    };
  }, [config, data, layout]);

  return (
    <div className="min-w-0">
      {error && <p className="mb-2 text-xs text-rose" role="alert">{error}</p>}
      <div
        ref={container}
        role="img"
        aria-label={ariaLabel}
        style={{ minHeight: height, width: "100%" }}
      />
    </div>
  );
}
