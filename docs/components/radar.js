// Per-framework radar plots mirroring results/radar_profile.py from the SAPS paper.
import {GPU_FRAMEWORKS, deviceClasses, frameworkColors, orderFrameworks} from "./palette.js";

export const MAX_SLOWDOWN = 1000;
const RINGS = [1, 2 / 3, 1 / 3, 0]; // 1x/100%, 10x/67%, 100x/33%, 1000x/0%
const POLAR_MIN = -0.2;
const POLAR_MAX = 1.0;

export const CHARACTER_GROUPS = [
  ["suite-iterative-fixed", "Iterative,\nFixed Sparsity"],
  ["suite-iterative-dynamic", "Iterative,\nDynamic\nSparsity"],
  ["suite-semiring-fixpoints", "Semiring\nFixpoints"],
  ["suite-boolean-tensor-networks", "Boolean Tensor\nNetworks"],
  ["suite-numeric-tensor-networks", "Numeric\nTensor\nNetworks"],
  ["suite-feed-forward", "Feed-Forward\nPipelines"]
];

export const APPLICATION_GROUPS = [
  ["suite-graphs", "Iterative Graph\nAlgorithms"],
  ["suite-counting", "Counting\nand Search"],
  ["suite-solvers", "Solvers"],
  ["suite-timestepping", "Timestepping"],
  ["suite-data-analytics", "Data\nAnalytics"],
  ["suite-image-processing", "Image\nProcessing"],
  ["suite-machine-learning", "Machine\nLearning"],
  ["suite-quantum", "Quantum"],
  ["suite-microkernel", "Microkernels"]
];

export const FEATURE_GROUPS = [
  ["feature-dense", "Dense"],
  ["feature-hypersparse", "Hypersparse"],
  ["feature-dynamic-sparsity", "Dynamic Sparsity"],
  ["feature-nonzero-fill", "Nonzero Fill"],
  ["feature-large-query", "Large Query"],
  ["feature-high-dimensional", "High-Dimensional"],
  ["feature-tensor", "Tensor"],
  ["feature-linalg-ops", "Linalg Ops"],
  ["feature-index-ops", "Index Ops"],
  ["feature-shape-ops", "Shape Ops"],
  ["feature-fancy-ops", "Fancy Ops"],
  ["feature-transcendental-ops", "Transcendental Ops"]
];

export const PANEL_SPECS = [
  {id: "character", title: "Computational character", groups: CHARACTER_GROUPS, multi: false},
  {id: "application", title: "Application", groups: APPLICATION_GROUPS, multi: false},
  {id: "feature", title: "Trace feature", groups: FEATURE_GROUPS, multi: true}
];

function keyOf(row) {
  return JSON.stringify([row.benchmark, row.generator, row.dataset]);
}

function problemGroups(tagSet, groups, multi) {
  if (multi) {
    return groups.filter(([tag]) => tagSet.has(tag)).map(([, label]) => label);
  }
  const match = groups.find(([tag]) => tagSet.has(tag));
  return match ? [match[1]] : [];
}

/**
 * Compute per-framework penalized speed and relative completion scores for each
 * radar panel (computational character, application, trace feature), optionally
 * restricted to the problems selected by `okMask`.
 */
export function computeRadarPanels(
  results,
  benchmarks,
  frameworkNames,
  {failureTime = 180, maxSlowdown = MAX_SLOWDOWN, okMask = null} = {}
) {
  const frameworks = orderFrameworks(frameworkNames ?? results.map((row) => row.framework));
  const problems = benchmarks.map((row) => ({
    key: keyOf(row),
    tags: new Set(
      Object.keys(row).filter(
        (col) => !["benchmark", "generator", "dataset"].includes(col) && (row[col] === true || row[col] === "true")
      )
    )
  }));
  const indices = new Map(problems.map((problem, i) => [problem.key, i]));

  // Best (minimum) valid positive runtime per (problem, framework), matching radar_profile.py.
  const timesByProblem = problems.map(() => new Map());
  for (const row of results) {
    if (row.metric !== "time") continue;
    const i = indices.get(keyOf(row));
    if (i === undefined) continue;
    const value = typeof row.value === "number" || typeof row.value === "string" ? Number(row.value) : NaN;
    if (!Number.isFinite(value) || value <= 0) continue;
    const map = timesByProblem[i];
    const prev = map.get(row.framework);
    map.set(row.framework, prev === undefined ? value : Math.min(prev, value));
  }

  return PANEL_SPECS.map((spec) => {
    const nProblems = new Map();
    const nScored = new Map();
    const solved = new Map();
    const penalizedLogSum = new Map();
    const speedLogSum = new Map();

    const ensureGroup = (label) => {
      if (!nProblems.has(label)) {
        nProblems.set(label, 0);
        nScored.set(label, 0);
        solved.set(label, Object.fromEntries(frameworks.map((fw) => [fw, 0])));
        penalizedLogSum.set(label, Object.fromEntries(frameworks.map((fw) => [fw, 0])));
        speedLogSum.set(label, Object.fromEntries(frameworks.map((fw) => [fw, 0])));
      }
    };

    problems.forEach((problem, i) => {
      if (okMask && !okMask[i]) return;
      const labels = problemGroups(problem.tags, spec.groups, spec.multi);
      if (labels.length === 0) return;
      const times = timesByProblem[i];
      const best = times.size > 0 ? Math.min(...times.values()) : null;

      for (const label of labels) {
        ensureGroup(label);
        nProblems.set(label, nProblems.get(label) + 1);
        if (best === null) continue;
        nScored.set(label, nScored.get(label) + 1);
        const solvedMap = solved.get(label);
        const penMap = penalizedLogSum.get(label);
        const spdMap = speedLogSum.get(label);
        for (const [fw, value] of times) {
          if (solvedMap[fw] === undefined) continue;
          solvedMap[fw] += 1;
          spdMap[fw] += Math.log(value / best);
        }
        for (const fw of frameworks) {
          const t = times.get(fw) ?? failureTime;
          const slowdown = Math.min(t / best, maxSlowdown);
          penMap[fw] += Math.log(slowdown);
        }
      }
    });

    const axes = spec.groups
      .map(([, label]) => label)
      .filter((label) => (nProblems.get(label) ?? 0) > 0)
      .map((label) => ({
        label,
        shortLabel: label.replaceAll("\n", " "),
        n: nProblems.get(label),
        nScored: nScored.get(label)
      }));

    const scores = Object.fromEntries(frameworks.map((fw) => [fw, {}]));
    for (const axis of axes) {
      const label = axis.label;
      const total = axis.n;
      const scored = axis.nScored;
      let bestCompletion = 0;
      for (const fw of frameworks) {
        const rawComp = total > 0 ? solved.get(label)[fw] / total : 0;
        if (rawComp > bestCompletion) bestCompletion = rawComp;
      }
      for (const fw of frameworks) {
        const count = solved.get(label)[fw];
        const rawCompletion = total > 0 ? count / total : 0;
        const completion = bestCompletion > 0 ? rawCompletion / bestCompletion : 0;
        const penalizedSlowdown =
          scored > 0 ? Math.exp(penalizedLogSum.get(label)[fw] / scored) : maxSlowdown;
        const penalizedSpeed = 1 / penalizedSlowdown;
        const unpenalizedSlowdown =
          count > 0 ? Math.exp(speedLogSum.get(label)[fw] / count) : null;
        scores[fw][label] = {
          solved: count,
          total,
          rawCompletion,
          completion,
          penalizedSlowdown,
          penalizedSpeed,
          unpenalizedSlowdown
        };
      }
    }

    return {
      id: spec.id,
      title: spec.title,
      axes,
      frameworks,
      scores
    };
  }).filter((panel) => panel.axes.length >= 3);
}

export function radialScale(value, maxRadius) {
  const clamped = Math.max(POLAR_MIN, Math.min(POLAR_MAX, value));
  return ((clamped - POLAR_MIN) / (POLAR_MAX - POLAR_MIN)) * maxRadius;
}

export function penalizedRadiusValue(penalizedSpeed, maxSlowdown = MAX_SLOWDOWN) {
  const decades = Math.log10(maxSlowdown);
  return 1 + Math.log10(Math.max(penalizedSpeed, 1 / maxSlowdown)) / decades;
}

function svgEl(tag, attrs = {}, textContent = null) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (textContent !== null) el.textContent = textContent;
  return el;
}

function axisAngles(n) {
  return Array.from({length: n}, (_, i) => (2 * Math.PI * i) / n);
}

function polarToXY(cx, cy, radius, angle) {
  // angle = 0 at top (12 o'clock), growing clockwise.
  return [cx + radius * Math.sin(angle), cy - radius * Math.cos(angle)];
}

function formatSlowdown(x) {
  if (!Number.isFinite(x)) return "—";
  if (x >= 100) return `${Math.round(x)}×`;
  if (x >= 10) return `${x.toFixed(1)}×`;
  return `${x.toFixed(2)}×`;
}

function formatPct(x) {
  return `${(100 * x).toFixed(1)}%`;
}

function createLegendRadar(panel, metric, {size, padX, padTop, padBottom}) {
  const width = size + padX * 2;
  const height = size + padTop + padBottom;
  const cx = width / 2;
  const cy = padTop + size / 2;
  const R = size / 2;
  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "saps-radar-legend-svg",
    role: "img",
    "aria-label": `${panel.title} radar reference (${metric === "penalized_speed" ? "penalized speed" : "completion"})`
  });

  const angles = axisAngles(panel.axes.length);

  // Spokes
  for (const angle of angles) {
    const [x2, y2] = polarToXY(cx, cy, R, angle);
    svg.append(svgEl("line", {x1: cx, y1: cy, x2, y2, stroke: "#c5c5d2", "stroke-width": 0.9}));
  }

  // Concentric rings + labels for the selected metric only
  RINGS.forEach((ring, k) => {
    const r = radialScale(ring, R);
    svg.append(
      svgEl("circle", {
        cx,
        cy,
        r,
        fill: "none",
        stroke: k === 0 ? "#666" : "#c5c5d2",
        "stroke-width": k === 0 ? 1.15 : 0.85
      })
    );
    const labelText = metric === "penalized_speed" ? `${10 ** k}×` : `${Math.round(ring * 100)}%`;
    const y = cy - r - 2;
    svg.append(
      svgEl(
        "text",
        {
          x: cx + 4,
          y,
          "text-anchor": "start",
          "font-size": 10,
          "font-weight": k === 0 ? 600 : 500,
          fill: "#444",
          stroke: "#ffffff",
          "stroke-width": 3,
          "paint-order": "stroke"
        },
        labelText
      )
    );
  });

  // Axis labels with multi-line support and radial anchor placement
  const labelRadius = R + 10;
  const fontSize = panel.axes.length <= 8 ? 11.5 : 10;
  const lineHeight = fontSize * 1.18;

  panel.axes.forEach((axis, i) => {
    const angle = angles[i];
    const sinA = Math.sin(angle);
    const cosA = Math.cos(angle);
    // Give the 12-o'clock spoke extra vertical clearance above the outer ring label.
    const rLabel = i === 0 ? labelRadius + 14 : labelRadius;
    const [lx, ly] = polarToXY(cx, cy, rLabel, angle);
    const anchor = sinA > 0.12 ? "start" : sinA < -0.12 ? "end" : "middle";
    const lines = [...axis.label.split("\n"), `(n=${axis.n})`];
    const blockHeight = (lines.length - 1) * lineHeight;
    let startY = ly;
    if (cosA > 0.12) {
      startY = ly - blockHeight;
    } else if (cosA < -0.12) {
      startY = ly + fontSize * 0.85;
    } else {
      startY = ly - blockHeight / 2 + fontSize * 0.3;
    }
    const text = svgEl("text", {
      x: lx,
      y: startY,
      "text-anchor": anchor,
      "font-size": fontSize,
      fill: "#222"
    });
    lines.forEach((line, li) => {
      const tspan = svgEl(
        "tspan",
        {
          x: lx,
          dy: li === 0 ? 0 : lineHeight,
          fill: li === lines.length - 1 ? "#666" : "#222"
        },
        line
      );
      text.append(tspan);
    });
    svg.append(text);
  });

  return svg;
}

function createSmallRadar(panel, framework, metric, color, {size, onHover, onLeave}) {
  const pad = 6;
  const total = size + pad * 2;
  const cx = total / 2;
  const cy = total / 2;
  const R = size / 2;
  const angles = axisAngles(panel.axes.length);
  const svg = svgEl("svg", {
    viewBox: `0 0 ${total} ${total}`,
    class: "saps-radar-cell-svg",
    role: "img",
    "aria-label": `${framework} ${metric === "penalized_speed" ? "penalized speed" : "completion"} (${panel.title})`
  });

  // Spokes
  for (const angle of angles) {
    const [x2, y2] = polarToXY(cx, cy, R, angle);
    svg.append(svgEl("line", {x1: cx, y1: cy, x2, y2, stroke: "#d0d0dc", "stroke-width": 0.8}));
  }

  // Rings
  RINGS.forEach((ring, k) => {
    svg.append(
      svgEl("circle", {
        cx,
        cy,
        r: radialScale(ring, R),
        fill: "none",
        stroke: k === 0 ? "#808090" : "#d0d0dc",
        "stroke-width": k === 0 ? 1.05 : 0.8
      })
    );
  });

  // Data polygon
  const pts = panel.axes.map((axis, i) => {
    const stat = panel.scores[framework][axis.label];
    const radial =
      metric === "penalized_speed"
        ? penalizedRadiusValue(stat.penalizedSpeed)
        : stat.completion;
    const r = radialScale(radial, R);
    return polarToXY(cx, cy, r, angles[i]);
  });

  const pointsAttr = pts.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  svg.append(
    svgEl("polygon", {
      points: pointsAttr,
      fill: color,
      "fill-opacity": 0.3,
      stroke: color,
      "stroke-width": 1.8,
      "stroke-linejoin": "round"
    })
  );

  // Interactive hover sectors (one invisible wedge per spoke + highlight dot)
  const dot = svgEl("circle", {
    cx: 0,
    cy: 0,
    r: 3.8,
    fill: color,
    stroke: "#fff",
    "stroke-width": 1.4,
    visibility: "hidden"
  });

  const step = (2 * Math.PI) / panel.axes.length;
  panel.axes.forEach((axis, i) => {
    const a0 = angles[i] - step / 2;
    const a1 = angles[i] + step / 2;
    const [x1, y1] = polarToXY(cx, cy, R + pad, a0);
    const [x2, y2] = polarToXY(cx, cy, R + pad, a1);
    const largeArc = step > Math.PI ? 1 : 0;
    const d = `M ${cx} ${cy} L ${x1.toFixed(2)} ${y1.toFixed(2)} A ${R + pad} ${R + pad} 0 ${largeArc} 1 ${x2.toFixed(2)} ${y2.toFixed(2)} Z`;
    const wedge = svgEl("path", {d, fill: "transparent", style: "cursor: pointer"});
    const [px, py] = pts[i];
    wedge.addEventListener("pointerenter", (event) => {
      dot.setAttribute("cx", px.toFixed(2));
      dot.setAttribute("cy", py.toFixed(2));
      dot.setAttribute("visibility", "visible");
      onHover(event, {panel, framework, metric, axis, stat: panel.scores[framework][axis.label]});
    });
    wedge.addEventListener("pointermove", (event) => {
      onHover(event, {panel, framework, metric, axis, stat: panel.scores[framework][axis.label]});
    });
    wedge.addEventListener("pointerleave", () => {
      dot.setAttribute("visibility", "hidden");
      onLeave();
    });
    svg.append(wedge);
  });
  svg.append(dot);

  return svg;
}

/**
 * Render a single-grouping, single-metric radar grid laid out horizontally:
 * the large reference wheel occupies the top-left (spanning 2 cols × 2 rows on
 * desktop) while individual framework radars flow horizontally beside and below
 * it with labels underneath each radar.
 */
export function renderRadarGrid(
  panels,
  {selectedPanel = "character", metric = "penalized_speed", visibleFrameworks = null} = {}
) {
  const panel = panels.find((p) => p.id === selectedPanel);
  const root = document.createElement("div");
  root.className = "saps-radar-wrap";

  if (!panel) {
    const msg = document.createElement("p");
    msg.setAttribute("role", "status");
    msg.textContent = "Fewer than 3 non-empty groups match the current tags for this radar grouping.";
    root.append(msg);
    return root;
  }

  const allowed = visibleFrameworks ? new Set(visibleFrameworks) : null;
  const activeFrameworks = panel.frameworks.filter((fw) => !allowed || allowed.has(fw));
  if (activeFrameworks.length === 0) {
    const msg = document.createElement("p");
    msg.setAttribute("role", "status");
    msg.textContent = "No frameworks selected.";
    root.append(msg);
    return root;
  }

  // Keep CPU frameworks first, GPU frameworks last (with consistent colors from full suite).
  const colors = frameworkColors(panel.frameworks);
  const orderedDisplay = deviceClasses(activeFrameworks).flatMap((section) => section.frameworks);

  // Floating tooltip
  const tooltip = document.createElement("div");
  tooltip.className = "saps-radar-tooltip";
  tooltip.hidden = true;
  root.append(tooltip);

  const showTooltip = (event, {framework, axis, stat}) => {
    const rect = root.getBoundingClientRect();
    tooltip.innerHTML = "";
    const title = document.createElement("div");
    title.className = "saps-radar-tooltip__title";
    title.textContent = `${framework} · ${axis.shortLabel} (n=${axis.n})`;
    const line1 = document.createElement("div");
    line1.textContent = `Penalized speed: ${formatSlowdown(stat.penalizedSlowdown)} vs best`;
    const line2 = document.createElement("div");
    line2.textContent = `Relative completion: ${formatPct(stat.completion)} (${stat.solved.toLocaleString()} / ${stat.total.toLocaleString()} = ${formatPct(stat.rawCompletion)})`;
    const line3 = document.createElement("div");
    line3.className = "saps-radar-tooltip__sub";
    line3.textContent =
      stat.unpenalizedSlowdown !== null
        ? `Solved-only geomean slowdown: ${formatSlowdown(stat.unpenalizedSlowdown)}`
        : "No problems solved in this group";
    tooltip.append(title, line1, line2, line3);
    tooltip.hidden = false;

    const x = event.clientX - rect.left + 12;
    const y = event.clientY - rect.top - 10;
    const maxLeft = Math.max(8, rect.width - tooltip.offsetWidth - 8);
    tooltip.style.left = `${Math.max(8, Math.min(x, maxLeft))}px`;
    tooltip.style.top = `${Math.max(8, y - tooltip.offsetHeight)}px`;
  };

  const hideTooltip = () => {
    tooltip.hidden = true;
  };

  const grid = document.createElement("div");
  grid.className = "saps-radar-cards";

  // Top-left reference radar (spans 2 cols × 2 rows on desktop)
  const refCard = document.createElement("div");
  refCard.className = "saps-radar-ref-card";
  const refTitle = document.createElement("div");
  refTitle.className = "saps-radar-panel-title";
  const metricLabel = metric === "penalized_speed" ? "Penalized speed" : "Completion";
  refTitle.textContent = `${panel.title} · ${metricLabel}`;
  const isDenseAxes = panel.axes.length > 8;
  refCard.append(
    refTitle,
    createLegendRadar(panel, metric, {
      size: isDenseAxes ? 164 : 186,
      padX: isDenseAxes ? 116 : 112,
      padTop: isDenseAxes ? 62 : 70,
      padBottom: isDenseAxes ? 52 : 56
    })
  );
  grid.append(refCard);

  // Framework radar cards flowing horizontally
  for (const fw of orderedDisplay) {
    const card = document.createElement("div");
    card.className = "saps-radar-fw-card";
    const svg = createSmallRadar(panel, fw, metric, colors[fw], {
      size: 164,
      onHover: showTooltip,
      onLeave: hideTooltip
    });
    const caption = document.createElement("div");
    caption.className = "saps-radar-fw-caption";
    const swatch = document.createElement("span");
    swatch.className = "saps-radar-swatch";
    swatch.style.backgroundColor = colors[fw];
    caption.append(swatch, document.createTextNode(fw));
    if (GPU_FRAMEWORKS.has(fw)) {
      const badge = document.createElement("span");
      badge.className = "saps-radar-gpu-badge";
      badge.textContent = "GPU";
      caption.append(badge);
    }
    card.append(svg, caption);
    grid.append(card);
  }

  root.append(grid);
  return root;
}
