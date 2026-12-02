"""
Monte Carlo Schedule Risk Analysis (SRA) with Multi-Skilled Resources (Experiment 8 extension).

Adapts ProPy's Experiment 8 (Song, Martens & Vanhoucke, 2022) to the multi-skilled
Serial SGS (`multiskill_sgs.py`), comparing Strategy A (single-skilled) and
Strategy B (multi-skilled) across 1,000 Monte Carlo iterations.

Outputs:
  - sra_summary.csv:          instance-level makespan & robustness comparison (A vs. B)
  - sra_activity_metrics.csv: activity-level resource-based sensitivity metrics
                              (RCI, RSI, RSSI, CRI(t)) under both strategies.
"""

import csv
import math
import os
import random
import statistics
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from Python_Modules.my_RCP_Scheduler import create_priority_list
from msrcp_parser import read_msrcp_file
from multiskill_sgs import (
    STRATEGY_A,
    STRATEGY_B,
    get_durations,
    serial_sgs_multiskill,
    to_propy_format,
)


# ---------------------------------------------------------------------------
# 1. Baseline CPM & Uncertainty Classification (One-Pager Section 5)
# ---------------------------------------------------------------------------
def compute_baseline_cpm(activity_set, activity_dependencies):
    """Forward and backward pass on deterministic durations to obtain Total Float."""
    acts = list(activity_set.keys())
    dur = {a: activity_set[a][0] for a in acts}

    # Topological order via Kahn's algorithm
    in_deg = {a: len(activity_dependencies[a][0]) for a in acts}
    queue = [a for a in acts if in_deg[a] == 0]
    topo = []
    while queue:
        u = queue.pop(0)
        topo.append(u)
        for v in activity_dependencies[u][1]:
            in_deg[v] -= 1
            if in_deg[v] == 0:
                queue.append(v)

    es, ef = {}, {}
    for a in topo:
        preds = activity_dependencies[a][0]
        es[a] = max((ef[p] for p in preds), default=0)
        ef[a] = es[a] + dur[a]

    project_end = max(ef.values())
    ls, lf = {}, {}
    for a in reversed(topo):
        succs = activity_dependencies[a][1]
        lf[a] = min((ls[s] for s in succs), default=project_end)
        ls[a] = lf[a] - dur[a]

    return {a: ls[a] - es[a] for a in acts}


def classify_activities(project):
    """Maps every real activity to Uncertainty Class 1, 2, or 3 per the one-pager.

    Class 1 (Low):    |S_i| == 1 and low resource loading -> Triang(0.90*d, d, 1.15*d)
    Class 2 (Medium): |S_i| in {2, 3} or intermediate float -> Triang(0.85*d, d, 1.35*d)
    Class 3 (High):   scarce skill (high RC) or zero float  -> Triang(0.80*d, d, 1.75*d)
    """
    activity_set = project['activity_set']
    deps = project['activity_dependencies']
    reqs = project['resource_requirements']
    ms_data = project['ms_data']
    pool = ms_data['max_skill_pool']

    total_float = compute_baseline_cpm(activity_set, deps)
    max_float = max(total_float.values()) or 1

    classes = {}
    for act, (dur, _) in activity_set.items():
        if dur == 0:
            classes[act] = 0  # Dummy start/end
            continue

        req = reqs[act]
        num_skills_used = sum(1 for r in req if r > 0)
        # Resource Constrainedness (RC): max ratio of required workers to total pool per skill
        max_rc = max(
            (req[s] / pool[s] if pool[s] > 0 else 1.0)
            for s in range(len(req)) if req[s] > 0
        ) if num_skills_used > 0 else 0.0

        # Class 3: Critical chain (0 float) or scarce skill bottleneck (RC >= 0.50 or >3 skills)
        if total_float[act] == 0 or max_rc >= 0.50 or num_skills_used > 3:
            classes[act] = 3
        # Class 2: Multi-skill (2-3 skills) or intermediate float (< 50% of max network float)
        elif num_skills_used in (2, 3) or total_float[act] < 0.5 * max_float:
            classes[act] = 2
        # Class 1: Single-skill with low resource loading and ample slack
        else:
            classes[act] = 1

    return classes, total_float


def sample_durations(project, activity_classes, rng):
    """Samples continuous durations from the class triangular distributions."""
    params = {
        1: (0.90, 1.00, 1.15),
        2: (0.85, 1.00, 1.35),
        3: (0.80, 1.00, 1.75),
    }
    sampled = {}
    for act, (d, _) in project['activity_set'].items():
        cls = activity_classes[act]
        if cls == 0 or d == 0:
            sampled[act] = 0.0
        else:
            low_m, mode_m, high_m = params[cls]
            sampled[act] = rng.triangular(low_m * d, high_m * d, mode_m * d)
    return sampled


# ---------------------------------------------------------------------------
# 2. Resource-Constrained Critical Path Backtracking (Experiment 8 RCI)
# ---------------------------------------------------------------------------
def find_resource_critical_activities(project, res):
    """Identifies activities on the realized resource-constrained critical path.

    An activity i is critical in iteration k if it finishes at C_max, or if its
    finish time directly constrains the start time of a critical activity j
    (either via a precedence link or via a shared worker handoff).
    """
    start = res['start']
    finish = res['finish']
    assignment = res['assignment']
    c_max = res['makespan']
    deps = project['activity_dependencies']

    # Build worker handoff links: if worker w finishes act u at t and starts act v at t
    worker_tasks = {}
    for act, assigned in assignment.items():
        if finish[act] > start[act]:
            for w, _, _ in assigned:
                worker_tasks.setdefault(w, []).append((start[act], finish[act], act))

    tight_successors = {a: set() for a in start}
    for a, (_, succs) in deps.items():
        for s in succs:
            if finish[a] == start[s]:
                tight_successors[a].add(s)

    for w, intervals in worker_tasks.items():
        intervals.sort()
        for (_, fin_u, act_u), (sta_v, _, act_v) in zip(intervals, intervals[1:]):
            if fin_u == sta_v:
                tight_successors[act_u].add(act_v)

    critical = {a for a, fin in finish.items() if fin == c_max}
    stack = list(critical)
    while stack:
        curr = stack.pop()
        for prev_act, succ_set in tight_successors.items():
            if curr in succ_set and prev_act not in critical:
                critical.add(prev_act)
                stack.append(prev_act)

    return critical


# ---------------------------------------------------------------------------
# 3. Sensitivity Metrics Calculation (Experiment 8 & One-Pager Section 5)
# ---------------------------------------------------------------------------
def pearson_and_cov(xs, ys):
    """Returns (covariance, var_x, var_y, pearson_r) using sample variance."""
    n = len(xs)
    if n < 2:
        return 0.0, 0.0, 0.0, 0.0
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / (n - 1)
    var_x = sum((x - mean_x) ** 2 for x in xs) / (n - 1)
    var_y = sum((y - mean_y) ** 2 for y in ys) / (n - 1)
    denom = math.sqrt(var_x * var_y)
    r = cov / denom if denom > 0 else 0.0
    return cov, var_x, var_y, r


def compute_sra_metrics(project, runs_data):
    """Computes RCI, RSI, RSSI (Vanhoucke 2024 / Song et al. 2022) and CRI(t)."""
    acts = sorted(project['activity_set'].keys())
    k_runs = len(runs_data)
    cmax_series = [r['makespan'] for r in runs_data]

    metrics = {}
    for act in acts:
        d_series = [r['durations'][act] for r in runs_data]
        crit_count = sum(1 for r in runs_data if act in r['critical_set'])

        rci = crit_count / k_runs if k_runs > 0 else 0.0
        cov, var_d, var_c, crit_t = pearson_and_cov(d_series, cmax_series)

        # Resource Significance Index: Cov(d_i, C_max) / Var(C_max)
        rsi = cov / var_c if var_c > 0 else 0.0

        # Resource Schedule Sensitivity Index:
        # Experiment 8 definition: RCI * (std(d_i) / std(C_max))
        std_d = math.sqrt(var_d)
        std_c = math.sqrt(var_c)
        rssi_exp8 = rci * (std_d / std_c) if std_c > 0 else 0.0

        metrics[act] = {
            'RCI': round(rci, 4),
            'RSI': round(rsi, 4),
            'RSSI': round(rssi_exp8, 4),   # Vanhoucke Exp 8 formula
            'CRI_t': round(crit_t, 4),     # Pearson correlation (one-pager SSI formula)
        }
    return metrics


# ---------------------------------------------------------------------------
# 4. Run 1,000-Iteration Monte Carlo SRA on an MSLIB Instance
# ---------------------------------------------------------------------------
def run_sra_instance(filepath, priority_rule='GRPW', num_runs=1000, seed=42):
    """Executes Experiment 8 Monte Carlo SRA for Strategy A and Strategy B."""
    project = to_propy_format(read_msrcp_file(filepath))
    instance_name = os.path.basename(filepath)
    rng = random.Random(f'{seed}-{instance_name}')

    # Step 1: Baseline priority list (fixed reference schedule, as in Experiment 8)
    priority_list = create_priority_list(
        priority_rule,
        project['activity_names'],
        project['activity_set'],
        project['activity_dependencies'],
        project['resource_requirements'],
    )

    baseline = {}
    for strat in (STRATEGY_A, STRATEGY_B):
        baseline[strat] = serial_sgs_multiskill(project, priority_list, strat)

    # Step 2: Classify activities into Risk Classes 1, 2, 3
    activity_classes, static_float = classify_activities(project)

    # Step 3: Monte Carlo simulation loop (same sampled durations for fair A vs. B)
    sim_records = {STRATEGY_A: [], STRATEGY_B: []}

    for _ in range(num_runs):
        sampled_cont = sample_durations(project, activity_classes, rng)
        effective_int = get_durations(project, sampled_cont)

        for strat in (STRATEGY_A, STRATEGY_B):
            if baseline[strat]['status'] != 'ok':
                continue
            res = serial_sgs_multiskill(
                project, priority_list, strat, durations=sampled_cont
            )
            if res['status'] == 'ok':
                crit_set = find_resource_critical_activities(project, res)
                sim_records[strat].append({
                    'makespan': res['makespan'],
                    'durations': effective_int,
                    'critical_set': crit_set,
                    'secondary_worker_days': res['secondary_worker_days'],
                })

    # Step 4: Compute sensitivity metrics and instance summary
    act_metrics = {
        strat: compute_sra_metrics(project, sim_records[strat])
        for strat in (STRATEGY_A, STRATEGY_B)
        if sim_records[strat]
    }

    summary_rows = []
    for strat in (STRATEGY_A, STRATEGY_B):
        recs = sim_records[strat]
        if not recs:
            summary_rows.append({
                'instance': instance_name,
                'rule': priority_rule,
                'strategy': strat,
                'status': 'infeasible',
                'baseline_makespan': '',
                'mean_makespan': '',
                'std_makespan': '',
                'p90_makespan': '',
                'p95_makespan': '',
                'mean_secondary_worker_days': '',
            })
            continue

        cmax_vals = sorted(r['makespan'] for r in recs)
        n = len(cmax_vals)
        p90 = cmax_vals[min(n - 1, int(0.90 * n))]
        p95 = cmax_vals[min(n - 1, int(0.95 * n))]

        summary_rows.append({
            'instance': instance_name,
            'rule': priority_rule,
            'strategy': strat,
            'status': 'ok',
            'baseline_makespan': baseline[strat]['makespan'],
            'mean_makespan': round(statistics.mean(cmax_vals), 2),
            'std_makespan': round(statistics.stdev(cmax_vals), 2) if n > 1 else 0.0,
            'p90_makespan': p90,
            'p95_makespan': p95,
            'mean_secondary_worker_days': round(
                statistics.mean(r['secondary_worker_days'] for r in recs), 2
            ),
        })

    activity_rows = []
    for act in sorted(project['activity_set'].keys()):
        if project['activity_set'][act][0] == 0:
            continue  # Skip dummy start/end
        m_a = act_metrics.get(STRATEGY_A, {}).get(act, {})
        m_b = act_metrics.get(STRATEGY_B, {}).get(act, {})
        activity_rows.append({
            'instance': instance_name,
            'rule': priority_rule,
            'activity': act,
            'baseline_duration': project['activity_set'][act][0],
            'uncertainty_class': activity_classes[act],
            'static_float': static_float[act],
            'RCI_A': m_a.get('RCI', ''),
            'RCI_B': m_b.get('RCI', ''),
            'RSI_A': m_a.get('RSI', ''),
            'RSI_B': m_b.get('RSI', ''),
            'RSSI_A': m_a.get('RSSI', ''),
            'RSSI_B': m_b.get('RSSI', ''),
            'CRIt_A': m_a.get('CRI_t', ''),
            'CRIt_B': m_b.get('CRI_t', ''),
        })

    return summary_rows, activity_rows


if __name__ == '__main__':
    from run_multiskill_experiment import list_instances
    folder = os.path.join(BASE_DIR, 'MSLIB3')
    files = sorted(
        (os.path.join(folder, f) for f in os.listdir(folder) if f.endswith('.msrcp')),
        key=lambda p: (len(os.path.basename(p)), os.path.basename(p)),
    )
    # Filtert eerst op 30 activiteiten en neemt daarna elke 100e instantie (~120 projecten)
    sample_files = list_instances(folder, step=100)

    all_summary, all_activities = [], []
    for idx, path in enumerate(sample_files, start=1):
        s_rows, a_rows = run_sra_instance(path, priority_rule='GRPW', num_runs=1000)
        all_summary.extend(s_rows)
        all_activities.extend(a_rows)
        print(f'[{idx}/{len(sample_files)}] {os.path.basename(path)} done -> {s_rows}')

    if all_summary:
        with open(os.path.join(BASE_DIR, 'sra_summary.csv'), 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(all_summary[0].keys()))
            writer.writeheader()
            writer.writerows(all_summary)

    if all_activities:
        with open(os.path.join(BASE_DIR, 'sra_activity_metrics.csv'), 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(all_activities[0].keys()))
            writer.writeheader()
            writer.writerows(all_activities)

    print('\nSaved sra_summary.csv and sra_activity_metrics.csv')
