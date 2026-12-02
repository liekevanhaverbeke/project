"""
Runs the multi-skilled serial SGS (multiskill_sgs.py) on MSLIB instances
for all 13 priority rules of ProPy Experiment 3 and both strategies.

For every instance x rule it:
  1. builds the priority list with ProPy's create_priority_list
  2. schedules with Strategy A (single-skilled, wait) and Strategy B (multi-skilled)
  3. checks both schedules (precedence, staffing, no double-booked workers)
  4. also runs ProPy's own serial_sgs with primary-skill capacities, as a
     reference: that makespan assumes workers may switch activity halfway and
     ignores skill levels, so it is a looser benchmark, not a must-equal check
and writes one row per instance x rule x strategy to results_multiskill.csv.

Instances where Strategy A cannot staff some activity at all (too few primary
holders of a skill at the required level) get status 'infeasible' for A, with the reason in the CSV. That share is
reported as a result in itself. Compare makespans only where both are 'ok'.

Requires the ProPy modules in ./Python_Modules and their packages:
    pip install networkx pymupdf pillow ipython matplotlib numpy
"""

import csv
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from Python_Modules.my_RCP_Scheduler import create_priority_list, serial_sgs
from msrcp_parser import read_msrcp_file
from multiskill_sgs import (
    STRATEGY_A,
    STRATEGY_B,
    check_schedule,
    serial_sgs_multiskill,
    to_propy_format,
)

PRIORITY_RULES = [
    'SPT', 'LPT', 'MIS', 'MTS', 'LNRJ', 'GRPW',
    'EST', 'EFT', 'LST', 'LFT', 'MSLK', 'GRWC', 'GCRWC',
]
def has_30_activities(filepath):
    """Checks if the instance has 30 real activities (+2 dummies = 32)."""
    with open(filepath, 'r') as f:
        lines = [line.strip() for line in f if line.strip()]
    for i, line in enumerate(lines):
        if line.startswith('\\*') and 'Project Module' in line:
            num_activities = int(lines[i + 1].split()[0])
            return num_activities == 32
    return False


def list_instances(folder, step=1):
    """All 30-activity .msrcp files in natural order, every `step`-th one."""
    files = [
        os.path.join(folder, f) for f in os.listdir(folder)
        if f.endswith('.msrcp') and has_30_activities(os.path.join(folder, f))
    ]
    files.sort(key=lambda p: (len(os.path.basename(p)), os.path.basename(p)))
    return files[::step]


def run_instance(filepath, rules=PRIORITY_RULES):
    project = to_propy_format(read_msrcp_file(filepath))
    ms = project['ms_data']
    rows = []

    for rule in rules:
        priority_list = create_priority_list(
            rule,
            project['activity_names'],
            project['activity_set'],
            project['activity_dependencies'],
            project['resource_requirements'],
        )

        results = {}
        for strategy in (STRATEGY_A, STRATEGY_B):
            res = serial_sgs_multiskill(project, priority_list, strategy)
            if res['status'] == 'ok':
                check_schedule(project, res, strategy)
            results[strategy] = res

        # Reference: ProPy serial_sgs with primary-skill capacities (workers may switch)
        propy_makespan = ''
        if results[STRATEGY_A]['status'] == 'ok':
            propy_makespan, _, _ = serial_sgs(
                project['activity_names'],
                project['activity_set'],
                project['activity_dependencies'],
                project['resource_requirements'],
                project['resource_availability_A'],
                priority_list,
            )

        for strategy, res in results.items():
            ok = res['status'] == 'ok'
            rows.append({
                'instance': os.path.basename(filepath),
                'rule': rule,
                'strategy': strategy,
                'status': res['status'],
                'makespan': res['makespan'],
                'best_known_makespan': ms['best_known_makespan'],
                'num_workers': ms['num_resources'],
                'worker_days': res['worker_days'] if ok else '',
                'secondary_assignments': res['secondary_assignments'] if ok else '',
                'secondary_worker_days': res['secondary_worker_days'] if ok else '',
                'cross_training_pairs': len(res['cross_training_pairs']) if ok else '',
                'propy_capacity_makespan': propy_makespan if strategy == STRATEGY_A else '',
                'infeasible_reason': res.get('reason', ''),
            })
    return rows


if __name__ == '__main__':
    folder = os.path.join(BASE_DIR, 'MSLIB3')
    # Pilot: every 100th MSLIB3 instance (10 instances). The first instances of
    # MSLIB3 have tiny workforces and are all infeasible under Strategy A, so
    # taking files[:10] would give no A results at all.
    instances = list_instances(folder, step=100)

    all_rows = []
    for i, path in enumerate(instances, start=1):
        rows = run_instance(path)
        all_rows.extend(rows)
        a = [r['makespan'] for r in rows if r['strategy'] == 'A']
        b = [r['makespan'] for r in rows if r['strategy'] == 'B']
        print(f'[{i}/{len(instances)}] {os.path.basename(path)}  A: {a}  B: {b}')

    out = os.path.join(BASE_DIR, 'results_multiskill.csv')
    with open(out, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        writer.writeheader()
        writer.writerows(all_rows)

    print(f'\nWrote {len(all_rows)} rows to {out}')
    # Feasibility does not depend on the priority rule, so count per instance
    for strategy in (STRATEGY_A, STRATEGY_B):
        infeasible = {
            r['instance'] for r in all_rows
            if r['strategy'] == strategy and r['status'] == 'infeasible'
        }
        print(
            f'Strategy {strategy}: {len(infeasible)}/{len(instances)} instances '
            f'cannot be staffed ({len(infeasible) / len(instances):.0%})'
        )
