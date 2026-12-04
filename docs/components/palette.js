// Shared framework ordering, device classes, and colorblind-safe palettes
// matching the SAPS paper (performance_profile.py and error_analysis.py).

export const FRAMEWORK_ORDER = [
  "numpy",
  "scipy",
  "sparse",
  "pytorch",
  "pytorch-gpu",
  "smart",
  "cupy",
  "finch",
  "galley",
  "graphblas",
  "scorch"
];

export const GPU_FRAMEWORKS = new Set(["cupy", "pytorch-gpu"]);

// Paul Tol's colorblind-safe "muted" palette, plus black and grey.
export const FRAMEWORK_COLORS = {
  numpy: "#88CCEE",
  scipy: "#DDCC77",
  sparse: "#117733",
  pytorch: "#CC6677",
  "pytorch-gpu": "#332288",
  smart: "#AA4499",
  cupy: "#882255",
  finch: "#44AA99",
  galley: "#999933",
  graphblas: "#000000",
  scorch: "#BBBBBB"
};

const FALLBACK_COLORS = ["#777777", "#555555", "#333333"];

export function orderFrameworks(names) {
  const unique = [...new Set(names)];
  const ordered = FRAMEWORK_ORDER.filter((name) => unique.includes(name));
  const extra = unique.filter((name) => !FRAMEWORK_ORDER.includes(name)).sort();
  return [...ordered, ...extra];
}

export function frameworkColors(names) {
  let fallbackIndex = 0;
  return Object.fromEntries(
    names.map((name) => [
      name,
      FRAMEWORK_COLORS[name] ?? FALLBACK_COLORS[fallbackIndex++] ?? "#000000"
    ])
  );
}

export function deviceClasses(names) {
  const ordered = orderFrameworks(names);
  const sections = [
    {device: "CPU", frameworks: ordered.filter((name) => !GPU_FRAMEWORKS.has(name))},
    {device: "GPU", frameworks: ordered.filter((name) => GPU_FRAMEWORKS.has(name))}
  ];
  return sections.filter((section) => section.frameworks.length > 0);
}

// Stack order for outcome / failure analysis (error_analysis.py).
export const OUTCOME_ORDER = [
  "ok",
  "not_implemented",
  "attribute_error",
  "type_error",
  "value_error",
  "runtime_error",
  "assertion",
  "import_error",
  "killed_sigkill",
  "killed_sigterm",
  "oom",
  "timeout",
  "skipped",
  "nonfinite",
  "empty_stderr",
  "log_only_then_fail",
  "other"
];

// Okabe-Ito colorblind-safe palette, extended with Paul Tol's muted colors.
export const OUTCOME_COLORS = {
  ok: "#009E73",
  not_implemented: "#D55E00",
  attribute_error: "#CC79A7",
  type_error: "#E69F00",
  value_error: "#882255",
  runtime_error: "#332288",
  killed_sigkill: "#CC6677",
  killed_sigterm: "#AA4499",
  oom: "#F0E442",
  timeout: "#0072B2",
  assertion: "#000000",
  import_error: "#88CCEE",
  skipped: "#DDDDDD",
  nonfinite: "#777777",
  empty_stderr: "#DDCC77",
  log_only_then_fail: "#56B4E9",
  other: "#BBBBBB"
};

export const NOT_FAILURES = new Set(["ok", "skipped"]);

export function outcomeLabel(name) {
  return name === "ok" ? "success" : name.replaceAll("_", " ");
}
