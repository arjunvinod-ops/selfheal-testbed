"""Statistics for Section 4.4: MTTR, accuracy, false positives, reuse, cost, and paired tests."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

from .models import CATEGORIES


def load_episodes(path: Path) -> list[dict]:
    path = Path(path)
    if path.is_dir():
        path = path / "episodes.jsonl"
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def mttr_seconds(ep: dict, review_min: float, fix_min: float) -> float:
    total = ep["detect_s"] + ep["diagnose_s"] + ep["validate_s"]
    if ep["requires_manual_review"]:
        total += review_min * 60
    if not ep["resolved"]:
        total += fix_min * 60  # escalated: an engineer finishes the job by hand
    return total


def macro_prf(y_true: list[str], y_pred: list[str]) -> tuple[float, float, float]:
    ps, rs, fs = [], [], []
    for c in CATEGORIES:
        if c not in y_true:
            continue
        tp = sum(t == c and p == c for t, p in zip(y_true, y_pred))
        fp = sum(t != c and p == c for t, p in zip(y_true, y_pred))
        fn = sum(t == c and p != c for t, p in zip(y_true, y_pred))
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        ps.append(p)
        rs.append(r)
        fs.append(2 * p * r / (p + r) if p + r else 0.0)
    return float(np.mean(ps)), float(np.mean(rs)), float(np.mean(fs))


def _bootstrap_median_diff(diffs: np.ndarray, n: int = 5000, seed: int = 0) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    samples = rng.choice(diffs, size=(n, len(diffs)), replace=True)
    meds = np.median(samples, axis=1)
    return float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))


def _wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    ci = stats.binomtest(k, n).proportion_ci(confidence_level=0.95, method="wilson")
    return ci.low, ci.high


def paired_comparison(by_arm: dict, a: str, b: str, review_min: float, fix_min: float) -> list[str]:
    ka = {(e["fault_id"], e["rep"]): e for e in by_arm.get(a, [])}
    kb = {(e["fault_id"], e["rep"]): e for e in by_arm.get(b, [])}
    keys = sorted(set(ka) & set(kb))
    if not keys:
        return [f"No paired episodes for {a} vs {b}."]
    ma = np.array([mttr_seconds(ka[k], review_min, fix_min) for k in keys])
    mb = np.array([mttr_seconds(kb[k], review_min, fix_min) for k in keys])
    diffs = ma - mb
    lines = [f"### {a} vs {b} (n = {len(keys)} paired episodes)", ""]

    if np.any(diffs != 0):
        w = stats.wilcoxon(ma, mb, zero_method="wilcox", alternative="two-sided")
        nz = diffs[diffs != 0]
        ranks = stats.rankdata(np.abs(nz))
        r_rb = (ranks[nz > 0].sum() - ranks[nz < 0].sum()) / ranks.sum()
        lo, hi = _bootstrap_median_diff(diffs)
        lines.append(f"- MTTR median {np.median(ma)/60:.1f} vs {np.median(mb)/60:.1f} min; "
                     f"median paired difference {np.median(diffs)/60:+.1f} min "
                     f"(95% bootstrap CI {lo/60:+.1f} to {hi/60:+.1f})")
        lines.append(f"- Wilcoxon signed-rank: W = {w.statistic:.1f}, p = {w.pvalue:.4g}, "
                     f"rank-biserial r = {r_rb:+.3f} (negative = {a} faster)")
    else:
        lines.append("- MTTR identical across all pairs; Wilcoxon not applicable.")

    ca = np.array([ka[k]["correct"] for k in keys])
    cb = np.array([kb[k]["correct"] for k in keys])
    b01 = int(np.sum(ca & ~cb))
    b10 = int(np.sum(~ca & cb))
    if b01 + b10:
        p = stats.binomtest(b01, b01 + b10, 0.5).pvalue
        odds = (b01 + 0.5) / (b10 + 0.5)
        lines.append(f"- Correct remediation: {ca.mean():.1%} vs {cb.mean():.1%}; discordant pairs "
                     f"{a}-only={b01}, {b}-only={b10}; exact McNemar p = {p:.4g}, odds ratio = {odds:.2f}")
    else:
        lines.append(f"- Correct remediation: {ca.mean():.1%} vs {cb.mean():.1%}; no discordant pairs (McNemar n/a)")

    fa = sum(ka[k]["false_positive"] for k in keys)
    fb = sum(kb[k]["false_positive"] for k in keys)
    ra = sum(ka[k]["resolved"] for k in keys)
    rb = sum(kb[k]["resolved"] for k in keys)
    lines.append(f"- False-positive rate (of gate-passed): {fa}/{ra} vs {fb}/{rb}")
    lines.append("")
    return lines


def report(path: Path, review_min: float, fix_min: float) -> str:
    episodes = load_episodes(path)
    by_arm: dict[str, list[dict]] = defaultdict(list)
    for e in episodes:
        by_arm[e["arm"]].append(e)

    lines = ["# Experiment report", "",
             f"Source: `{path}`  ",
             f"Assumptions: manual review = {review_min} min (baseline), manual fix after escalation = {fix_min} min", "",
             "## Per-arm summary", "",
             "| arm | n | correct (95% CI) | gate-passed | false-pos | escalated | reuse | median MTTR (min) | "
             "macro P / R / F1 (category) | mean tokens | mean LLM s |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm, eps in sorted(by_arm.items()):
        n = len(eps)
        correct = sum(e["correct"] for e in eps)
        resolved = sum(e["resolved"] for e in eps)
        fp = sum(e["false_positive"] for e in eps)
        lo, hi = _wilson(correct, n)
        reuse = sum(e["reused"] for e in eps)
        mttr = np.median([mttr_seconds(e, review_min, fix_min) for e in eps]) / 60
        p, r, f = macro_prf([e["fault_class"] for e in eps], [e["category_pred"] or "" for e in eps])
        tokens = np.mean([e["tokens_in"] + e["tokens_out"] for e in eps])
        llm_s = np.mean([e["diagnose_s"] for e in eps])
        lines.append(
            f"| {arm} | {n} | {correct/n:.1%} ({lo:.0%}-{hi:.0%}) | {resolved/n:.1%} | "
            f"{(fp/resolved if resolved else 0):.1%} | {sum(e['escalated'] for e in eps)/n:.1%} | "
            f"{reuse/n:.1%} | {mttr:.1f} | {p:.2f} / {r:.2f} / {f:.2f} | {tokens:.0f} | {llm_s:.1f} |"
        )

    lines += ["", "## MTTR breakdown (median seconds)", "",
              "| arm | detect | diagnose | validate | attempts (mean) |", "|---|---|---|---|---|"]
    for arm, eps in sorted(by_arm.items()):
        lines.append(f"| {arm} | {np.median([e['detect_s'] for e in eps]):.0f} | "
                     f"{np.median([e['diagnose_s'] for e in eps]):.1f} | "
                     f"{np.median([e['validate_s'] for e in eps]):.0f} | "
                     f"{np.mean([e['attempts'] for e in eps]):.2f} |")

    lines += ["", "## Correct remediation by fault class", "",
              "| class | " + " | ".join(sorted(by_arm)) + " |", "|---|" + "---|" * len(by_arm)]
    for cls in CATEGORIES:
        cells = []
        for arm in sorted(by_arm):
            eps = [e for e in by_arm[arm] if e["fault_class"] == cls]
            cells.append(f"{sum(e['correct'] for e in eps)}/{len(eps)}" if eps else "-")
        lines.append(f"| {cls} | " + " | ".join(cells) + " |")

    lines += ["", "## Hypothesis tests", ""]
    if "proposed" in by_arm and "baseline" in by_arm:
        lines += ["H1 (MTTR) and H2 (accuracy):", ""]
        lines += paired_comparison(by_arm, "proposed", "baseline", review_min, fix_min)
    if "proposed" in by_arm and "proposed_single" in by_arm:
        lines += ["H3 (false positives, multi-signal vs single-signal gate):", ""]
        lines += paired_comparison(by_arm, "proposed", "proposed_single", review_min, fix_min)

    lines += ["## Experience reuse over replications (proposed)", "",
              "| rep | reuse rate | correct |", "|---|---|---|"]
    reps = defaultdict(list)
    for e in by_arm.get("proposed", []):
        reps[e["rep"]].append(e)
    for rep in sorted(reps):
        eps = reps[rep]
        lines.append(f"| {rep} | {sum(e['reused'] for e in eps)/len(eps):.0%} | "
                     f"{sum(e['correct'] for e in eps)/len(eps):.0%} |")
    return "\n".join(lines) + "\n"
