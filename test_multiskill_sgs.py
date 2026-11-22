"""
Tests for multiskill_sgs.py. Run:  python test_multiskill_sgs.py

Only needs the parser and multiskill_sgs.py (no ProPy packages required).

  Test 1  Small example you can check by hand (A must wait, B uses a secondary skill)
  Test 2  Activity that only Strategy B can staff -> A 'infeasible', B ok
  Test 3  Worker assignment (matching) vs. brute force on 2,000 random cases
  Test 4  If every worker has only one skill, A and B must give identical schedules
  Test 5  The schedule checker itself catches broken schedules
  Test 6  Every schedule on a sample of real MSLIB3/MSLIB4 instances is valid
"""

import itertools
import os
import random

from msrcp_parser import read_msrcp_file
from multiskill_sgs import (
    assign_workers,
    build_eligibility,
    check_schedule,
    serial_sgs_multiskill,
    to_propy_format,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def make_project(durations, successors, requirements, workforce_skills, primary_skills):
    """Builds a small project in the same format as to_propy_format()."""
    acts = list(durations)
    preds = {a: [] for a in acts}
    for a, ss in successors.items():
        for s in ss:
            preds[s].append(a)
    return {
        'activity_set': {a: (durations[a], 0) for a in acts},
        'activity_dependencies': {a: (preds[a], successors.get(a, [])) for a in acts},
        'activity_names': {a: f'A{a}' for a in acts},
        'resource_requirements': {a: tuple(requirements[a]) for a in acts},
        'ms_data': {
            'num_resources': len(workforce_skills),
            'num_skills': len(workforce_skills[0]),
            'workforce_skills': workforce_skills,
            'primary_skills': primary_skills,
        },
    }


# ---------------------------------------------------------------------------
def test_1_hand_example():
    """
    Activities (1 = start, 4 = end):
        2: 3 days, needs 2 workers with skill 1
        3: 2 days, needs 1 worker  with skill 1
        2 and 3 can run in parallel.
    Workers:
        W1: skill 1 (primary)
        W2: skill 1 (primary)
        W3: skill 2 (primary) + skill 1 (secondary)
    Priority: activity 2 before 3.

    Strategy A: activity 2 takes W1+W2 on days 0-3. Activity 3 needs a skill-1
      worker, but W3 may only do skill 2 -> waits until day 3 -> makespan 5.
    Strategy B: W3 does activity 3 via his secondary skill on days 0-2
      -> makespan 3, 1 secondary assignment.
    """
    p = make_project(
        durations={1: 0, 2: 3, 3: 2, 4: 0},
        successors={1: [2, 3], 2: [4], 3: [4]},
        requirements={1: [0, 0], 2: [2, 0], 3: [1, 0], 4: [0, 0]},
        workforce_skills=[[1, 0], [1, 0], [1, 1]],
        primary_skills={1: 1, 2: 1, 3: 2},
    )
    priority = [(1, 0), (2, 1), (3, 2), (4, 3)]

    a = serial_sgs_multiskill(p, priority, 'A')
    b = serial_sgs_multiskill(p, priority, 'B')

    assert a['makespan'] == 5, a['makespan']
    assert a['start'][3] == 3
    assert a['secondary_assignments'] == 0
    assert b['makespan'] == 3, b['makespan']
    assert b['start'][3] == 0
    assert b['assignment'][3] == [(3, 1, True)]   # worker 3, skill 1, secondary
    assert b['cross_training_pairs'] == {(3, 1)}
    check_schedule(p, a, 'A')
    check_schedule(p, b, 'B')
    print('Test 1 OK  hand example: A = 5, B = 3 (W3 helps via secondary skill)')


# ---------------------------------------------------------------------------
def test_2_infeasible_under_A():
    """Activity 2 needs 3 workers with skill 1, but only W1 and W2 have it as primary."""
    p = make_project(
        durations={1: 0, 2: 4, 3: 0},
        successors={1: [2], 2: [3]},
        requirements={1: [0, 0], 2: [3, 0], 3: [0, 0]},
        workforce_skills=[[1, 0], [1, 0], [1, 1]],
        primary_skills={1: 1, 2: 1, 3: 2},
    )
    priority = [(1, 0), (2, 1), (3, 2)]
    a = serial_sgs_multiskill(p, priority, 'A')
    b = serial_sgs_multiskill(p, priority, 'B')
    assert a['status'] == 'infeasible'
    assert b['status'] == 'ok' and b['makespan'] == 4
    print('Test 2 OK  A infeasible (not enough primary-skill workers), B = 4')


# ---------------------------------------------------------------------------
def brute_force_possible(required, eligible, free):
    slots = [s for s, n in enumerate(required) for _ in range(n)]
    options = [[w for w in eligible[s] if w in free] for s in slots]
    return any(len(set(c)) == len(c) for c in itertools.product(*options))


def test_3_matching_vs_brute_force():
    rng = random.Random(42)
    for _ in range(2000):
        n_workers, n_skills = rng.randint(1, 6), rng.randint(1, 3)
        skills = [[rng.random() < 0.5 for _ in range(n_skills)] for _ in range(n_workers)]
        eligible = [[w for w in range(n_workers) if skills[w][s]] for s in range(n_skills)]
        required = [rng.randint(0, 2) for _ in range(n_skills)]
        free = {w for w in range(n_workers) if rng.random() < 0.8}

        result = assign_workers(required, eligible, lambda w: w in free)
        expected = brute_force_possible(required, eligible, free)
        assert (result is not None) == expected, (required, eligible, free)
        if result is not None:
            used = [w for w, _ in result.values()]
            assert len(used) == len(set(used)), 'worker used twice'
            for w, s in result.values():
                assert w in free and w in eligible[s]
            for s, n in enumerate(required):
                assert sum(1 for _, k in result.values() if k == s) == n
    print('Test 3 OK  matching agrees with brute force on 2,000 random cases')


# ---------------------------------------------------------------------------
def load_sample(step):
    files = []
    for lib in ('MSLIB3', 'MSLIB4'):
        folder = os.path.join(BASE_DIR, lib)
        names = sorted(
            (f for f in os.listdir(folder) if f.endswith('.msrcp')),
            key=lambda f: (len(f), f),
        )
        files += [os.path.join(folder, f) for f in names[::step]]
    return files


def random_priority(project, rng):
    return [(a, rng.random()) for a in project['activity_set']]


def test_4_single_skilled_workforce_gives_A_equals_B():
    rng = random.Random(7)
    n = 0
    for path in load_sample(step=400):
        p = to_propy_format(read_msrcp_file(path))
        ms = p['ms_data']
        # Remove all secondary skills: then B has no extra flexibility
        ms['workforce_skills'] = [
            [1 if ms['primary_skills'][w + 1] == s + 1 else 0 for s in range(ms['num_skills'])]
            for w in range(ms['num_resources'])
        ]
        pl = random_priority(p, rng)
        a = serial_sgs_multiskill(p, pl, 'A')
        b = serial_sgs_multiskill(p, pl, 'B')
        assert a['status'] == b['status']
        if a['status'] == 'ok':
            assert a['start'] == b['start'] and a['makespan'] == b['makespan']
            assert b['secondary_assignments'] == 0
            n += 1
    print(f'Test 4 OK  single-skilled workforce: A == B on {n} instances')


# ---------------------------------------------------------------------------
def test_5_checker_catches_errors():
    p = make_project(
        durations={1: 0, 2: 3, 3: 2, 4: 0},
        successors={1: [2, 3], 2: [4], 3: [4]},
        requirements={1: [0, 0], 2: [2, 0], 3: [1, 0], 4: [0, 0]},
        workforce_skills=[[1, 0], [1, 0], [1, 1]],
        primary_skills={1: 1, 2: 1, 3: 2},
    )
    good = serial_sgs_multiskill(p, [(1, 0), (2, 1), (3, 2), (4, 3)], 'B')

    def broken(change):
        r = {k: (dict(v) if isinstance(v, dict) else v) for k, v in good.items()}
        change(r)
        try:
            check_schedule(p, r, 'B')
        except AssertionError:
            return True
        return False

    # worker 1 on two activities at the same time
    assert broken(lambda r: r['assignment'].__setitem__(3, [(1, 1, False)]))
    # activity starts before its predecessor ends
    assert broken(lambda r: (r['start'].__setitem__(4, 0), r['finish'].__setitem__(4, 0)))
    # too few workers
    assert broken(lambda r: r['assignment'].__setitem__(2, [(1, 1, False)]))
    # worker without the skill
    p['ms_data']['workforce_skills'][2] = [0, 1]
    assert broken(lambda r: None)
    print('Test 5 OK  checker rejects double-booking, precedence, staffing and skill errors')


# ---------------------------------------------------------------------------
def test_6_valid_schedules_on_mslib():
    rng = random.Random(1)
    counts = {'ok': 0, 'infeasible': 0}
    for path in load_sample(step=200):
        p = to_propy_format(read_msrcp_file(path))
        pl = random_priority(p, rng)
        for strategy in ('A', 'B'):
            r = serial_sgs_multiskill(p, pl, strategy)
            counts[r['status']] += 1
            if r['status'] == 'ok':
                check_schedule(p, r, strategy)
    print(f'Test 6 OK  {counts["ok"]} valid schedules on MSLIB3+4 '
          f'({counts["infeasible"]} runs infeasible under A)')


if __name__ == '__main__':
    test_1_hand_example()
    test_2_infeasible_under_A()
    test_3_matching_vs_brute_force()
    test_4_single_skilled_workforce_gives_A_equals_B()
    test_5_checker_catches_errors()
    test_6_valid_schedules_on_mslib()
    print('\nAll tests passed.')
