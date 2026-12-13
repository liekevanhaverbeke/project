"""
Step 5: Cost & break-even analysis, Strategy A (single-skilled + external hiring)
versus Strategy B (multi-skilled, cross-training investment).

Uses the SAME setup as the rest of the project (nothing in the existing modules
is changed): MSLIB3, only 30-activity projects, every 100th instance
(list_instances(step=100) -> 119 projects), GRPW priority rule, parser seed 0.

Cost Module (MSRCPSP_DataFormat.pdf of MSLIB)
---------------------------------------------
    line 1:  fixed minimum starting cost F0 (100), variable minimum starting cost V0 (1)
    block 1: fixed skill cost f(s, l)    if a resource masters skill s at level l
    block 2: variable skill cost v(s, l) if a resource masters skill s at level l
So a resource that masters the skill set S_w costs
    fixed     F_w = F0 + sum_{s in S_w} f(s, l_ws)
    variable  V_w = V0 + sum_{s in S_w} v(s, l_ws)
Every extra skill a worker masters makes him/her more expensive (skill-based pay).

Cost model (assumptions)
------------------------
* Own workers are on the payroll for the project: every own worker costs F_w
  once (starting cost), whether deployed or not, plus V_w per day worked.
  (Option --fixed-cost deployed: only workers deployed on at least one
  activity pay F_w, as in a cost-minimising MSRCPSP; results in
  cost_results_deployed/.)
* Strategy A: single-skilled workforce, every worker only masters the primary
  skill: S_w = {primary}.
    - Feasible instance:   activities wait for primary-skill workers.
    - Infeasible instance: the own staff cannot cover some (skill, level) slot.
      A hires the MINIMUM number of contractors (exact skill, exact level) so
      every activity can be staffed; contractors are only used when no own
      worker is free and cost premium x (F + V x days), premium 1.5x - 2.0x.
* Strategy B: S_w = {primary} + the secondary skills B actually uses
  (`cross_training_pairs`). The higher F_w and V_w of these workers is the
  skill-pay premium of multi-skilling (taken from the data). On top of that a
  one-off training cost T per cross-trained (worker, skill) pair (unknown ->
  break-even).
* Indirect cost per project day = theta x daily direct labour cost of the
  project (labour cost of B / makespan of B), theta = 0, 0.25, 0.5, 1.0
  (base 0.5: overhead of 50% on direct labour).

Break-even training cost per cross-trained pair:
    T* = (Cost_A - Cost_B without training) / pairs_B
B is cheaper as long as the real training cost per pair is below T*.
T* is in MSLIB currency units: 100 = F0, the minimum starting cost of one worker.

Part 2 (66 both-feasible instances): if sra_summary.csv exists, the time savings
of B under uncertainty (mean and P95 makespan) are valued with the same
overhead rate.

Outputs (folder cost_results/):
    cost_instances.csv          one row per instance
    cost_analysis_results.xlsx  report tables (Part 1 + Part 2 + sensitivity)
    fig_*.png                   figures for the report
"""

import argparse
import contextlib
import copy
import os
import sys
import types

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import pandas as pd

# ProPy's my_General_Functions imports `fitz` (PyMuPDF) only to show PDF files.
# This script never shows PDFs, so an empty placeholder is enough if it is missing.
try:
    import fitz  # noqa: F401
except ImportError:
    sys.modules['fitz'] = types.ModuleType('fitz')

import multiskill_sgs
from Python_Modules.my_RCP_Scheduler import create_priority_list
from msrcp_parser import read_msrcp_file
from multiskill_sgs import (
    STRATEGY_A,
    STRATEGY_B,
    check_schedule,
    serial_sgs_multiskill,
    to_propy_format,
)
from run_multiskill_experiment import list_instances

PRIORITY_RULE = 'GRPW'                 # same rule as run_sra.py
PREMIUMS = [1.5, 1.75, 2.0]            # external hiring premium (one-pager)
THETAS = [0, 0.25, 0.5, 1.0]           # overhead as share of daily direct labour
TRAINING_GRID = [0, 25, 50, 100, 200, 400]  # training cost per pair (F0 = 100)
BASE_PREMIUM = 1.5
BASE_THETA = 0.5
FIXED_COST_MODE = 'payroll'            # or 'deployed' (set with --fixed-cost)


# ---------------------------------------------------------------------------
# 1. Resource costs from the Cost Module
# ---------------------------------------------------------------------------
def resource_cost_rates(ms_data, w, skills):
    """(fixed, variable per day) of worker w (0-based) mastering `skills` (0-based)."""
    cd = ms_data['cost_data']
    levels = ms_data['workforce_levels'][w]
    fixed = cd['fixed_min'] + sum(cd['fixed_skill_costs'][s][levels[s] - 1] for s in skills)
    var = cd['var_min'] + sum(cd['var_skill_costs'][s][levels[s] - 1] for s in skills)
    return fixed, var


def schedule_cost(project, result, n_internal, extra_skills=None):
    """Labour cost of a schedule.

    Every worker masters the primary skill, plus extra_skills[w] (0-based worker
    -> set of 0-based skills) for Strategy B. Workers with index >= n_internal
    (0-based) are contractors.

    Returns dict: internal, skill_premium (part of internal caused by the extra
    skills), external (at 1x), external_days, workers_used.
    """
    ms = project['ms_data']
    extra_skills = extra_skills or {}
    dur = {a: result['finish'][a] - result['start'][a] for a in result['start']}
    days = {}
    for act, assigned in result['assignment'].items():
        for w, _, _ in assigned:
            days[w - 1] = days.get(w - 1, 0) + dur[act]
    if FIXED_COST_MODE == 'payroll':
        for w in range(n_internal):          # idle own workers still get paid F_w
            days.setdefault(w, 0)

    out = {'internal': 0.0, 'skill_premium': 0.0, 'external': 0.0,
           'external_days': 0, 'workers_used': 0}
    for w, d in days.items():
        primary = ms['primary_skills'][w + 1] - 1
        skills = {primary} | set(extra_skills.get(w, ()))
        fixed, var = resource_cost_rates(ms, w, skills)
        cost = fixed + var * d
        if w >= n_internal:
            out['external'] += cost
            out['external_days'] += d
        else:
            out['internal'] += cost
            out['workers_used'] += d > 0
            if len(skills) > 1:
                f1, v1 = resource_cost_rates(ms, w, {primary})
                out['skill_premium'] += cost - (f1 + v1 * d)
    return out


# ---------------------------------------------------------------------------
# 2. Strategy A with external hiring
# ---------------------------------------------------------------------------
def minimum_external_hires(project):
    """Smallest set of contractors so that Strategy A can staff every activity.

    Under Strategy A every worker only has one (primary) skill, so the staffing
    problem splits per skill: the k-th highest required level of an activity
    needs the k-th highest available primary-skill level. Contractors are added
    at the exact missing level and shared by all activities.

    Returns a list of (skill 0-based, level), one entry per contractor.
    """
    ms = project['ms_data']
    own = {s: [] for s in range(ms['num_skills'])}
    for w in range(ms['num_resources']):
        s = ms['primary_skills'][w + 1] - 1
        own[s].append(ms['workforce_levels'][w][s])

    hires = []
    for act, slots in project['level_requirements'].items():
        for s in range(ms['num_skills']):
            needed = sorted((lvl for k, lvl in slots if k == s), reverse=True)
            while True:
                pool = sorted(own[s] + [l for k, l in hires if k == s], reverse=True)
                gap = next(
                    (lvl for i, lvl in enumerate(needed)
                     if i >= len(pool) or pool[i] < lvl),
                    None,
                )
                if gap is None:
                    break
                hires.append((s, gap))
    return hires


def add_contractors(project, hires):
    """Copy of the project with contractors appended to the workforce."""
    p = copy.deepcopy(project)
    ms = p['ms_data']
    n = ms['num_resources']
    for i, (s, lvl) in enumerate(hires):
        skills = [0] * ms['num_skills']
        levels = [0] * ms['num_skills']
        skills[s], levels[s] = 1, lvl
        ms['workforce_skills'].append(skills)
        ms['workforce_levels'].append(levels)
        ms['primary_skills'][n + i + 1] = s + 1
    ms['num_resources'] = n + len(hires)
    return p


@contextlib.contextmanager
def contractors_last(n_internal):
    """Makes the SGS pick a contractor only if no own worker can take the slot.

    serial_sgs_multiskill builds its preference lists with build_eligibility;
    here every contractor (index >= n_internal, 0-based) gets a large extra
    cost. The module itself is not modified; the patch is undone afterwards.
    """
    original = multiskill_sgs.build_eligibility

    def patched(ms_data, level_requirements, strategy):
        eligible = original(ms_data, level_requirements, strategy)
        penalty = 10 ** 9
        for key, options in eligible.items():
            options = [(w, c + penalty if w >= n_internal else c) for w, c in options]
            options.sort(key=lambda o: (o[1], o[0]))
            eligible[key] = options
        return eligible

    multiskill_sgs.build_eligibility = patched
    try:
        yield
    finally:
        multiskill_sgs.build_eligibility = original


# ---------------------------------------------------------------------------
# 3. One instance
# ---------------------------------------------------------------------------
def analyse_instance(filepath):
    project = to_propy_format(read_msrcp_file(filepath))
    ms = project['ms_data']
    n_int = ms['num_resources']
    priority_list = create_priority_list(
        PRIORITY_RULE,
        project['activity_names'],
        project['activity_set'],
        project['activity_dependencies'],
        project['resource_requirements'],
    )

    res_b = serial_sgs_multiskill(project, priority_list, STRATEGY_B)
    assert res_b['status'] == 'ok', f'{filepath}: B infeasible'
    check_schedule(project, res_b, STRATEGY_B)
    extra = {}
    for w, s in res_b['cross_training_pairs']:
        extra.setdefault(w - 1, set()).add(s - 1)
    cost_b = schedule_cost(project, res_b, n_int, extra)

    res_a = serial_sgs_multiskill(project, priority_list, STRATEGY_A)
    feasible_a = res_a['status'] == 'ok'
    hires = []
    if feasible_a:
        proj_a = project
    else:
        hires = minimum_external_hires(project)
        proj_a = add_contractors(project, hires)
        with contractors_last(n_int):
            res_a = serial_sgs_multiskill(proj_a, priority_list, STRATEGY_A)
        assert res_a['status'] == 'ok', f'{filepath}: A still infeasible'
    check_schedule(proj_a, res_a, STRATEGY_A)
    cost_a = schedule_cost(proj_a, res_a, n_int)

    return {
        'instance': os.path.basename(filepath),
        'num_workers': n_int,
        'feasible_A_own_staff': feasible_a,
        'contractors_hired_A': len(hires),
        'contractor_skills': ' '.join(f'S{s + 1}L{l}' for s, l in hires),
        'contractor_worker_days_A': cost_a['external_days'],
        'makespan_A': res_a['makespan'],
        'makespan_B': res_b['makespan'],
        'workers_used_A': cost_a['workers_used'],
        'workers_used_B': cost_b['workers_used'],
        'internal_labour_A': round(cost_a['internal'], 2),
        'external_labour_A_at_1x': round(cost_a['external'], 2),
        'labour_B': round(cost_b['internal'], 2),
        'skill_premium_B': round(cost_b['skill_premium'], 2),
        'worker_days': res_b['worker_days'],
        'secondary_worker_days_B': res_b['secondary_worker_days'],
        'cross_trained_pairs_B': len(res_b['cross_training_pairs']),
        'cross_trained_workers_B': len(extra),
        # daily direct labour cost of the project, basis for the overhead rate
        'daily_labour_cost': round(cost_b['internal'] / res_b['makespan'], 3),
    }


# ---------------------------------------------------------------------------
# 4. Cost model on top of the instance results
# ---------------------------------------------------------------------------
def overhead_per_day(row, theta):
    return theta * row['daily_labour_cost']


def cost_a(row, premium, theta):
    return (row['internal_labour_A'] + premium * row['external_labour_A_at_1x']
            + overhead_per_day(row, theta) * row['makespan_A'])


def cost_b_excl_training(row, theta):
    return row['labour_B'] + overhead_per_day(row, theta) * row['makespan_B']


def breakeven(row, premium, theta):
    """(break-even training cost per pair or None, saving before training)."""
    saving = cost_a(row, premium, theta) - cost_b_excl_training(row, theta)
    if row['cross_trained_pairs_B'] == 0:
        return None, saving
    return saving / row['cross_trained_pairs_B'], saving


def add_cost_columns(df, premium=BASE_PREMIUM, theta=BASE_THETA):
    df = df.copy()
    df['overhead_per_day'] = df.apply(lambda r: overhead_per_day(r, theta), axis=1).round(2)
    df['cost_A'] = df.apply(lambda r: cost_a(r, premium, theta), axis=1).round(2)
    df['cost_B_excl_training'] = df.apply(lambda r: cost_b_excl_training(r, theta), axis=1).round(2)
    df['saving_B_before_training'] = (df['cost_A'] - df['cost_B_excl_training']).round(2)
    df['breakeven_T_per_pair'] = df.apply(lambda r: breakeven(r, premium, theta)[0], axis=1)
    return df


def group_label(row):
    if not row['feasible_A_own_staff']:
        return '1. A infeasible (needs contractors)'
    if row['cross_trained_pairs_B'] > 0:
        return '2. Both feasible, B uses secondary skills'
    return '3. Both feasible, B = A (no secondary skills)'


def _r(x, n=0):
    return round(float(x), n) if pd.notna(x) else None


def summary_table(df, premium, theta):
    d = add_cost_columns(df, premium, theta)
    rows = []
    for name, g in [('All instances', d)] + list(d.groupby('group')):
        be = g['breakeven_T_per_pair'].dropna()
        rows.append({
            'Group': name,
            'Projects (n)': len(g),
            'Share (%)': _r(100 * len(g) / len(d), 1),
            'Contractors hired by A (avg)': _r(g['contractors_hired_A'].mean(), 2),
            'Contractor worker-days A (avg)': _r(g['contractor_worker_days_A'].mean(), 1),
            'Makespan A (avg days)': _r(g['makespan_A'].mean(), 1),
            'Makespan B (avg days)': _r(g['makespan_B'].mean(), 1),
            'Cost A (avg)': _r(g['cost_A'].mean()),
            '  of which contractors (avg)': _r(premium * g['external_labour_A_at_1x'].mean()),
            'Cost B excl. training (avg)': _r(g['cost_B_excl_training'].mean()),
            '  of which skill-pay premium (avg)': _r(g['skill_premium_B'].mean()),
            'Saving B before training (avg)': _r(g['saving_B_before_training'].mean()),
            'Saving (% of cost A)': _r(100 * g['saving_B_before_training'].sum() / g['cost_A'].sum(), 1),
            'Cross-trained pairs B (avg)': _r(g['cross_trained_pairs_B'].mean(), 1),
            'Break-even T per pair, median': _r(be.median()) if len(be) else None,
            'Break-even T per pair, P25': _r(be.quantile(0.25)) if len(be) else None,
            'Break-even T per pair, P75': _r(be.quantile(0.75)) if len(be) else None,
        })
    return pd.DataFrame(rows)


def workforce_size_table(df, premium=BASE_PREMIUM, theta=BASE_THETA):
    """Feasibility and break-even per workforce size class (managerial insight)."""
    d = add_cost_columns(df, premium, theta)
    d['Workforce size'] = pd.cut(d['num_workers'], [0, 20, 50, 100, 10 ** 6],
                                 labels=['<= 20', '21-50', '51-100', '> 100'])
    rows = []
    for size, g in d.groupby('Workforce size', observed=True):
        be = g['breakeven_T_per_pair'].dropna()
        rows.append({
            'Workforce size (workers)': size,
            'Projects (n)': len(g),
            'A infeasible with own staff (%)': _r(100 * (~g['feasible_A_own_staff']).mean(), 1),
            'Contractors hired by A (avg)': _r(g['contractors_hired_A'].mean(), 1),
            'Makespan A - B (avg days)': _r((g['makespan_A'] - g['makespan_B']).mean(), 1),
            'Cross-trained pairs B (avg)': _r(g['cross_trained_pairs_B'].mean(), 1),
            'Saving B before training (avg)': _r(g['saving_B_before_training'].mean()),
            'Break-even T per pair, median': _r(be.median()) if len(be) else None,
            'Projects with negative break-even (B dearer even with free training)': int((be < 0).sum()),
        })
    return pd.DataFrame(rows)


def share_b_cheaper(df, premium, theta, t):
    """% of instances where B (training cost t per pair) costs <= A.

    Only instances where the strategies differ (A needs contractors or B uses
    secondary skills) are counted; where B = A the choice does not matter.
    """
    df = df[(~df['feasible_A_own_staff']) | (df['cross_trained_pairs_B'] > 0)]
    win = sum(
        cost_b_excl_training(r, theta) + t * r['cross_trained_pairs_B']
        <= cost_a(r, premium, theta) + 1e-9
        for _, r in df.iterrows()
    )
    return 100 * win / len(df)


# ---------------------------------------------------------------------------
# 5. Part 2: value the SRA time savings
# ---------------------------------------------------------------------------
def sra_cost_table(df, sra_path):
    sra = pd.read_csv(sra_path)
    ok = sra[sra['status'] == 'ok'].pivot(
        index='instance', columns='strategy',
        values=['baseline_makespan', 'mean_makespan', 'p95_makespan'])
    ok.columns = [f'{m}_{s}' for m, s in ok.columns]
    ok = ok.dropna().reset_index()
    m = ok.merge(df, on='instance')
    rows = []
    for theta in THETAS:
        for name, g in [('All both-feasible', m),
                        ('B uses secondary skills', m[m['cross_trained_pairs_B'] > 0])]:
            if not len(g):
                continue
            rate = theta * g['daily_labour_cost']
            det = rate * (g['baseline_makespan_A'] - g['baseline_makespan_B'])
            exp = rate * (g['mean_makespan_A'] - g['mean_makespan_B'])
            p95 = rate * (g['p95_makespan_A'] - g['p95_makespan_B'])
            lab = g['internal_labour_A'] - g['labour_B']
            pairs = g['cross_trained_pairs_B'].where(g['cross_trained_pairs_B'] > 0)
            be_det = ((lab + det) / pairs).dropna()
            be_exp = ((lab + exp) / pairs).dropna()
            be_p95 = ((lab + p95) / pairs).dropna()
            rows.append({
                'Overhead ratio theta': theta,
                'Group': name,
                'Projects (n)': len(g),
                'Labour saving B (avg)': _r(lab.mean()),
                'Overhead saving: baseline plan (avg)': _r(det.mean()),
                'Overhead saving: expected, mean of 1,000 runs (avg)': _r(exp.mean()),
                'Overhead saving: at P95 (avg)': _r(p95.mean()),
                'Break-even T median: baseline plan': _r(be_det.median()) if len(be_det) else None,
                'Break-even T median: expected': _r(be_exp.median()) if len(be_exp) else None,
                'Break-even T median: P95': _r(be_p95.median()) if len(be_p95) else None,
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 6. Figures
# ---------------------------------------------------------------------------
def make_figures(df, out):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np

    plt.rcParams.update({'font.size': 10, 'axes.spines.top': False,
                         'axes.spines.right': False})
    blue, orange, grey = '#2a6fb0', '#d9822b', '#9aa3ad'

    # Fig 1: feasibility by workforce size (Figure 4.1 in the report)
    size_labels = ['≤ 20', '21–50', '51–100', '> 100']
    sizes = pd.cut(df['num_workers'], [0, 20, 50, 100, 10 ** 6], labels=size_labels)
    table = pd.crosstab(sizes, df['group']).reindex(size_labels, fill_value=0)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    bottom = np.zeros(len(table))
    x = np.arange(len(table))
    for group, col in zip(sorted(table.columns), [orange, blue, grey]):
        values = table[group].values
        ax.bar(x, values, bottom=bottom, color=col, label=group[3:], width=0.6,
               edgecolor='white', linewidth=1)
        for i, (b, h) in enumerate(zip(bottom, values)):
            if h >= 3:
                ax.text(i, b + h / 2, str(h), ha='center', va='center',
                        color='white', fontweight='bold')
        bottom += values
    for i, total in enumerate(bottom):
        ax.text(i, total + 0.8, f'n = {int(total)}', ha='center', va='bottom', fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels(size_labels)
    ax.set_xlabel('Workforce size (number of workers)')
    ax.set_ylabel('Number of projects')
    ax.set_ylim(0, bottom.max() + 6)
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.25), ncol=3,
              frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(out, 'fig_feasibility.png'), dpi=200, bbox_inches='tight')
    plt.close(fig)

    # Fig 2: share of instances where B is cheaper, by training cost and premium (Figure 4.3)
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.9), sharey=True)
    t_grid = np.linspace(0, 400, 81)
    for ax, theta in zip(axes, [0, BASE_THETA]):
        for prem, ls in zip(PREMIUMS, ['-', '--', ':']):
            ax.plot(t_grid, [share_b_cheaper(df, prem, theta, t) for t in t_grid],
                    ls, color=blue, label=f'Contractor premium {prem}')
        ax.axvline(100, color=grey, lw=0.9, ls='--',
                   label='Minimum starting cost of one worker (100)')
        ax.set_title(f'Overhead {int(theta * 100)}%', fontsize=10)
        ax.set_xlabel('Training cost T per cross-trained combination (units)')
        ax.set_ylim(0, 101)
        ax.grid(axis='y', alpha=0.3)
    axes[0].set_ylabel('Instances where Strategy B\nis cheaper (%)')
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc='lower center', bbox_to_anchor=(0.5, -0.08),
               ncol=4, frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(out, 'fig_share_b_cheaper.png'), dpi=200, bbox_inches='tight')
    plt.close(fig)

    # Fig 3: break-even T per instance vs. number of cross-trained pairs (Figure 4.2)
    from matplotlib.ticker import FixedLocator, NullLocator, ScalarFormatter
    d = add_cost_columns(df)
    g = d[d['breakeven_T_per_pair'].notna()]
    lo, hi = -100, 350
    fig, ax = plt.subplots(figsize=(7, 4))
    for feas, col, lab in [(False, orange, 'A infeasible (needs contractors)'),
                           (True, blue, 'Both feasible, B uses secondary skills')]:
        h = g[g['feasible_A_own_staff'] == feas]
        ax.scatter(h['cross_trained_pairs_B'], h['breakeven_T_per_pair'].clip(lo + 10, hi - 10),
                   s=26, color=col, alpha=0.85, label=lab, edgecolor='white', linewidth=0.5)
    for _, r in g[(g['breakeven_T_per_pair'] > hi) | (g['breakeven_T_per_pair'] < lo)].iterrows():
        y = hi - 10 if r['breakeven_T_per_pair'] > hi else lo + 10
        ax.annotate(f"{r['breakeven_T_per_pair']:.0f} (off scale)", (r['cross_trained_pairs_B'], y),
                    xytext=(7, 0), textcoords='offset points', ha='left',
                    va='center', fontsize=8)
    ax.axhline(0, color='black', lw=0.8)
    ax.axhline(100, color=grey, lw=0.9, ls='--',
               label='Minimum starting cost of one worker (100)')
    ax.set_ylim(lo, hi)
    ax.set_xscale('log')
    ticks = [t for t in [1, 2, 5, 10, 20, 50] if t <= g['cross_trained_pairs_B'].max() * 1.2]
    ax.xaxis.set_major_locator(FixedLocator(ticks))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_major_formatter(ScalarFormatter())
    ax.set_xlabel('Cross-trained combinations needed by Strategy B (log scale)')
    ax.set_ylabel('Break-even training cost T*\n(units per combination)')
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.2), ncol=3,
              frameon=False, fontsize=8)
    ax.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(out, 'fig_breakeven_scatter.png'), dpi=200, bbox_inches='tight')
    plt.close(fig)


# ---------------------------------------------------------------------------
# 7. Excel output
# ---------------------------------------------------------------------------
def write_excel(path, sheets):
    with pd.ExcelWriter(path, engine='openpyxl') as xw:
        for name, (title, note, frame) in sheets.items():
            pd.DataFrame([[title], [note], ['']]).to_excel(
                xw, sheet_name=name, index=False, header=False)
            frame.to_excel(xw, sheet_name=name, index=False, startrow=3)
            ws = xw.sheets[name]
            for col in ws.columns:
                width = max(len(str(c.value)) if c.value is not None else 0
                            for c in list(col)[3:])
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 45)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--step', type=int, default=100)
    parser.add_argument('--sra', default=os.path.join(BASE_DIR, 'sra_summary.csv'))
    parser.add_argument('--fixed-cost', choices=['payroll', 'deployed'], default='payroll',
                        help='payroll: all own workers pay the starting cost (default); '
                             'deployed: only workers used in the schedule')
    args = parser.parse_args()

    global FIXED_COST_MODE
    FIXED_COST_MODE = args.fixed_cost
    out = os.path.join(BASE_DIR, 'cost_results' if args.fixed_cost == 'payroll'
                       else 'cost_results_deployed')
    os.makedirs(out, exist_ok=True)

    files = list_instances(os.path.join(BASE_DIR, 'MSLIB3'), step=args.step)
    rows = []
    for i, f in enumerate(files, 1):
        rows.append(analyse_instance(f))
        r = rows[-1]
        print(f"[{i}/{len(files)}] {r['instance']:<24} A own staff: "
              f"{'ok' if r['feasible_A_own_staff'] else 'infeasible'}  "
              f"contractors={r['contractors_hired_A']}  "
              f"Cmax A={r['makespan_A']} B={r['makespan_B']}  pairs B={r['cross_trained_pairs_B']}")

    df = pd.DataFrame(rows)
    df['group'] = df.apply(group_label, axis=1)
    detail = add_cost_columns(df)
    detail.to_csv(os.path.join(out, 'cost_instances.csv'), index=False)

    base = summary_table(df, BASE_PREMIUM, BASE_THETA)

    sens = []
    for prem in PREMIUMS:
        for theta in THETAS:
            for _, r in summary_table(df, prem, theta).iterrows():
                sens.append({'Premium': prem, 'Overhead ratio theta': theta,
                             'Group': r['Group'], 'Projects (n)': r['Projects (n)'],
                             'Saving B before training (avg)': r['Saving B before training (avg)'],
                             'Saving (% of cost A)': r['Saving (% of cost A)'],
                             'Break-even T per pair, median': r['Break-even T per pair, median']})
    sens = pd.DataFrame(sens)

    grid = pd.DataFrame([
        {'Premium': prem, 'Overhead ratio theta': theta,
         **{f'T = {t}': _r(share_b_cheaper(df, prem, theta, t), 1) for t in TRAINING_GRID}}
        for prem in PREMIUMS for theta in THETAS
    ])

    setting = (f'Fixed cost mode: {FIXED_COST_MODE}. Premium {BASE_PREMIUM}x, overhead {int(BASE_THETA * 100)}% of the daily '
               'direct labour cost. Currency units of the MSLIB Cost Module (100 = minimum '
               'starting cost of one worker).')
    sheets = {
        'Part1_Summary': (
            '1. Feasibility and cost: Strategy A (own staff + contractors) vs. Strategy B (cross-training)',
            f'All {len(df)} instances. {setting} Break-even T = maximum one-off training cost per '
            'cross-trained (worker, skill) pair for which B is still cheaper.',
            base),
        'Part1_WorkforceSize': (
            '1b. Feasibility and break-even by workforce size', setting,
            workforce_size_table(df)),
        'Part1_Sensitivity': (
            '2. Sensitivity of the saving and break-even training cost to premium and overhead',
            'theta = overhead per project day as a share of the daily direct labour cost.',
            sens),
        'Part1_ShareBCheaper': (
            '3. Share of projects (%) where Strategy B is cheaper or equal (only the projects where A and B differ)',
            'Columns: assumed training cost T per cross-trained pair (100 = minimum starting cost of a worker).',
            grid),
        'Instances': ('4. Instance-level results', setting, detail),
    }
    if os.path.exists(args.sra):
        sheets['Part2_SRA_Costs'] = (
            '5. Cost value of the SRA time savings (both-feasible instances)',
            'Overhead savings of B valued at the baseline plan, at the expected (mean) makespan '
            'and at P95 of the 1,000 Monte Carlo runs.',
            sra_cost_table(df, args.sra))
    else:
        print(f'No {args.sra} found: Part 2 sheet skipped (run run_sra.py first).')

    write_excel(os.path.join(out, 'cost_analysis_results.xlsx'), sheets)
    make_figures(df, out)

    print('\n' + base.to_string(index=False))
    print(f'\nSaved results in {out}')


if __name__ == '__main__':
    main()
