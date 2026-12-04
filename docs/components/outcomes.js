// Stacked outcome / failure analysis matching results/error_analysis.py from the SAPS paper.
import {
  NOT_FAILURES,
  OUTCOME_COLORS,
  OUTCOME_ORDER,
  orderFrameworks,
  outcomeLabel
} from "./palette.js";

/**
 * Aggregate per-framework outcome shares over the problems selected by `okMask`.
 * When `includeSuccess` is false, non-failure segments ("ok", "skipped") are
 * omitted while denominators remain total results per framework, matching
 * `failures_by_framework_stacked.pdf`.
 */
export function summarizeOutcomes(
  outcomes,
  frameworkNames,
  okMask = null,
  {includeSuccess = true} = {}
) {
  const allowedFrameworks = Array.isArray(frameworkNames) ? new Set(frameworkNames) : null;
  const countsByFramework = new Map();
  const totalsByFramework = new Map();
  const observedOutcomes = new Set();

  for (const row of outcomes) {
    const problem = Number(row.problem);
    if (okMask && !okMask[problem]) continue;
    const fw = row.framework;
    if (allowedFrameworks && !allowedFrameworks.has(fw)) continue;
    const cls = row.outcome;
    if (!countsByFramework.has(fw)) {
      countsByFramework.set(fw, new Map());
      totalsByFramework.set(fw, 0);
    }
    const counts = countsByFramework.get(fw);
    counts.set(cls, (counts.get(cls) ?? 0) + 1);
    totalsByFramework.set(fw, totalsByFramework.get(fw) + 1);
    observedOutcomes.add(cls);
  }

  const frameworks = orderFrameworks(
    allowedFrameworks !== null ? frameworkNames : [...countsByFramework.keys()]
  );

  const present = [...observedOutcomes].filter(
    (name) => includeSuccess || !NOT_FAILURES.has(name)
  );
  const outcomeList = [
    ...OUTCOME_ORDER.filter((name) => present.includes(name)),
    ...present.filter((name) => !OUTCOME_ORDER.includes(name)).sort()
  ];

  const segments = [];
  for (const fw of frameworks) {
    const counts = countsByFramework.get(fw) ?? new Map();
    const total = totalsByFramework.get(fw) ?? 0;
    let y0 = 0;
    for (const outcome of outcomeList) {
      const count = counts.get(outcome) ?? 0;
      const fraction = total > 0 ? count / total : 0;
      const y1 = y0 + fraction;
      if (count > 0) {
        segments.push({
          framework: fw,
          outcome,
          label: outcomeLabel(outcome),
          count,
          total,
          fraction,
          pct: 100 * fraction,
          y0,
          y1,
          color: OUTCOME_COLORS[outcome] ?? "#B0B0B0",
          opacity: outcome === "ok" ? 1.0 : 0.48
        });
      }
      y0 = y1;
    }
  }

  return {
    frameworks,
    outcomes: outcomeList.map((outcome) => ({
      outcome,
      label: outcomeLabel(outcome),
      color: OUTCOME_COLORS[outcome] ?? "#B0B0B0",
      opacity: outcome === "ok" ? 1.0 : 0.48
    })),
    segments,
    totalMeasurements: [...totalsByFramework.values()].reduce((a, b) => a + b, 0)
  };
}

/**
 * Render an inline legend matching the exact outcome order and opacity used
 * in the stacked bar chart.
 */
export function renderOutcomeLegend(outcomes) {
  const legend = document.createElement("div");
  legend.className = "saps-outcome-legend";
  for (const item of outcomes) {
    const entry = document.createElement("span");
    entry.className = "saps-outcome-legend__item";
    const swatch = document.createElement("span");
    swatch.className = "saps-outcome-legend__swatch";
    swatch.style.backgroundColor = item.color;
    swatch.style.opacity = String(item.opacity);
    entry.append(swatch, document.createTextNode(item.label));
    legend.append(entry);
  }
  return legend;
}
