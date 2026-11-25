"""
Tests for multiskill_sgs.py. Run:  python test_multiskill_sgs.py

Only needs the parser and multiskill_sgs.py (no ProPy packages required).

  Test 1  Small example you can check by hand (A must wait, B uses a secondary skill)
  Test 2  Activity that only Strategy B can staff -> A 'infeasible', B ok
  Test 3  Worker assignment vs. brute force: feasibility AND lowest cost
  Test 4  If every worker has only one skill, A and B must give identical schedules
  Test 5  The schedule checker itself catches broken schedules
  Test 6  Every schedule on a sample of real MSLIB3/MSLIB4 instances is valid
  Test 7  Bug fix: no needless secondary skills
  Test 8  Bug fix: short sampled durations do not become 0 days
  Test 9  Bug fix: plot format has text IDs (and plots, if ProPy can be imported)
  Test 10 Skill levels are read correctly and enforced in A and B
  Test 11 No activity waits while a valid team was free earlier
  Test 12 Primary skill on a tie: random among the tied skills, reproducible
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
    sort_activities_by_predecessors,
    to_plot_format,
    to_propy_format,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def make_project(durations, successors, requirements, workforce_skills, primary_skills,
                 workforce_levels=None, level_requirements=None):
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
        # default: every skill has level 1 and every slot needs level 1
        'level_requirements': level_requirements or {
            a: [(s, 1) for s, n in enumerate(requirements[a]) for _ in range(n)]
            for a in acts
        },
        'ms_data': {
            'workforce_levels': workforce_levels or [list(r) for r in workforce_skills],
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
def test_3_matching_vs_brute_force():
    rng = random.Random(42)
    for _ in range(20000):
        n_workers, n_skills = rng.randint(1, 6), rng.randint(1, 4)
        levels, primary = [], {}
        for w in range(n_workers):
            row = [rng.randint(1, 5) if rng.random() < 0.6 else 0 for _ in range(n_skills)]
            if not any(row):
                row[rng.randrange(n_skills)] = rng.randint(1, 5)
            levels.append(row)
            primary[w + 1] = row.index(max(row)) + 1
        skills = [[int(x > 0) for x in row] for row in levels]
        slots = [(rng.randrange(n_skills), rng.randint(1, 4)) for _ in range(rng.randint(0, 4))]
        free = {w for w in range(n_workers) if rng.random() < 0.85}
        strategy = rng.choice('AB')
        ms = {'num_resources': n_workers, 'num_skills': n_skills, 'workforce_skills': skills,
              'workforce_levels': levels, 'primary_skills': primary}

        # All possible teams, judged on the rules written out independently of the weights
        best = None
        for team in itertools.permutations(sorted(free), len(slots)):
            if any(levels[w][s] < low for w, (s, low) in zip(team, slots)):
                continue
            secondary = [w for w, (s, _) in zip(team, slots) if primary[w + 1] != s + 1]
            if strategy == 'A' and secondary:
                continue
            score = (len(secondary), sum(sum(skills[w]) for w in secondary),
                     sum(levels[w][s] for w, (s, _) in zip(team, slots)))
            best = score if best is None else min(best, score)

        eligible = build_eligibility(ms, {1: slots}, strategy)
        result = assign_workers(slots, eligible, lambda w: w in free)
        assert (result is not None) == (best is not None), (slots, levels, free)
        if result is None:
            continue
        assert len(set(result)) == len(result) and set(result) <= free
        pairs = list(zip(result, slots))
        assert all(levels[w][s] >= low for w, (s, low) in pairs)
        secondary = [w for w, (s, _) in pairs if primary[w + 1] != s + 1]
        assert not (strategy == 'A' and secondary)
        score = (len(secondary), sum(sum(skills[w]) for w in secondary),
                 sum(levels[w][s] for w, (s, _) in pairs))
        assert score == best, (slots, levels, free, score, best)
    print('Test 3 OK  assignment is optimal vs. brute force on 20,000 random cases')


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

# ---------------------------------------------------------------------------
def test_7_no_needless_secondary_skill():
    """W1 has skills 1,2,3 (primary 1), W2 has 2,3 (primary 2). The task needs 2 and 3.
    Correct: W2 does skill 2 (primary), W1 does skill 3 (the only secondary use)."""
    p = make_project(
        durations={1: 0, 2: 2, 3: 0},
        successors={1: [2], 2: [3]},
        requirements={1: [0, 0, 0], 2: [0, 1, 1], 3: [0, 0, 0]},
        workforce_skills=[[1, 1, 1], [0, 1, 1]],
        primary_skills={1: 1, 2: 2},
    )
    b = serial_sgs_multiskill(p, [(1, 0), (2, 1), (3, 2)], 'B')
    assert b['assignment'][2] == [(1, 3, True), (2, 2, False)], b['assignment'][2]
    print('Test 7 OK  secondary skill only where there is a shortage')


# ---------------------------------------------------------------------------
def test_8_short_durations():
    p = make_project(
        durations={1: 0, 2: 3, 3: 0},
        successors={1: [2], 2: [3]},
        requirements={1: [0], 2: [1], 3: [0]},
        workforce_skills=[[1]],
        primary_skills={1: 1},
    )
    for sampled, days in ((0, 1), (0.01, 1), (0.4, 1), (1.49, 1), (1.5, 2), (2.5, 3), (7, 7)):
        d = {1: 0.4, 2: sampled}
        r = serial_sgs_multiskill(p, [(1, 0), (2, 1), (3, 2)], 'A', durations=d)
        assert r['makespan'] == days, (sampled, r['makespan'])
        assert r['finish'][1] == 0, 'dummy must stay 0 days'
        assert r['assignment'][2] == [(1, 1, False)]
        check_schedule(p, r, 'A', durations=d)
    print('Test 8 OK  short durations keep at least 1 day and their workers')


# ---------------------------------------------------------------------------
def test_9_plot_format():
    path = os.path.join(BASE_DIR, 'MSLIB4', 'MSLIB_Set4_501.msrcp')
    p = to_propy_format(read_msrcp_file(path))
    r = serial_sgs_multiskill(p, [(a, a) for a in p['activity_set']], 'B')
    schedule, reqs = to_plot_format(p, r)
    assert list(schedule) == ['DS'] + [f'A{i}' for i in range(1, 31)] + ['DE']
    assert schedule.keys() == reqs.keys()
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from Python_Modules.my_CPM_Scheduler import show_gantt_chart
        from Python_Modules.my_RCP_Scheduler import plot_resource_profiles
    except ImportError as e:
        print(f'Test 9 OK  plot format (drawing skipped: {e})')
        return
    show = plt.show
    plt.show = lambda *args, **kwargs: None
    try:
        show_gantt_chart(schedule)
        plot_resource_profiles(schedule, p['resource_availability_A'], reqs)
    finally:
        plt.show = show
        plt.close('all')
    print('Test 9 OK  Gantt chart and resource profiles draw without errors')


# ---------------------------------------------------------------------------
def test_10_skill_levels():
    path = os.path.join(BASE_DIR, 'MSLIB4', 'MSLIB_Set4_501.msrcp')
    real = to_propy_format(read_msrcp_file(path))
    # row in the file: requirements "4 1 2 3", levels "1 1 2 3 3 5 5 1 3 4"
    assert real['level_requirements'][2] == [
        (0, 1), (0, 1), (0, 2), (0, 3), (1, 3), (2, 5), (2, 5), (3, 1), (3, 3), (3, 4),
    ]
    assert real['level_requirements'][1] == []

    # Two parallel tasks need skill 1 at level >= 4. W1 (primary 1, level 5),
    # W2 (primary 2, skill 1 at level 4), W3 (primary 1, level 2: never qualifies).
    p = make_project(
        durations={1: 0, 2: 3, 3: 2, 4: 0},
        successors={1: [2, 3], 2: [4], 3: [4]},
        requirements={1: [0, 0], 2: [1, 0], 3: [1, 0], 4: [0, 0]},
        workforce_skills=[[1, 0], [1, 1], [1, 0]],
        primary_skills={1: 1, 2: 2, 3: 1},
        workforce_levels=[[5, 0], [4, 5], [2, 0]],
        level_requirements={1: [], 2: [(0, 4)], 3: [(0, 4)], 4: []},
    )
    pl = [(1, 0), (2, 1), (3, 2), (4, 3)]
    a, b = serial_sgs_multiskill(p, pl, 'A'), serial_sgs_multiskill(p, pl, 'B')
    assert a['makespan'] == 5 and a['assignment'][3] == [(1, 1, False)]
    assert b['makespan'] == 3 and b['assignment'][3] == [(2, 1, True)]

    b['assignment'][3] = [(3, 1, False)]   # has the skill, but level too low
    try:
        check_schedule(p, b, 'B')
    except AssertionError:
        pass
    else:
        raise AssertionError('checker accepted a worker below the required level')
    print('Test 10 OK skill levels are read and enforced in A and B')


# ---------------------------------------------------------------------------
def test_11_no_needless_waiting():
    rng = random.Random(3)
    checked = 0
    for path in load_sample(step=800):
        p = to_propy_format(read_msrcp_file(path))
        ms, pl = p['ms_data'], random_priority(p, rng)
        for strategy in ('A', 'B'):
            r = serial_sgs_multiskill(p, pl, strategy)
            if r['status'] != 'ok':
                continue
            busy = {w: set() for w in range(ms['num_resources'])}
            order = sort_activities_by_predecessors(
                p['activity_set'], p['activity_dependencies'], pl)
            for act in order:
                slots = p['level_requirements'][act]
                days = r['finish'][act] - r['start'][act]
                earliest = max((r['finish'][x] for x in p['activity_dependencies'][act][0]),
                               default=0)

                def team_possible(t):
                    # simple matching, written independently of assign_workers
                    owner = {}

                    def place(i, seen):
                        s, low = slots[i]
                        for w, row in enumerate(ms['workforce_levels']):
                            if w in seen or row[s] < low:
                                continue
                            if strategy == 'A' and ms['primary_skills'][w + 1] != s + 1:
                                continue
                            if not busy[w].isdisjoint(range(t, t + days)):
                                continue
                            seen.add(w)
                            if w not in owner or place(owner[w], seen):
                                owner[w] = i
                                return True
                        return False

                    return all(place(i, set()) for i in range(len(slots)))

                for t in range(earliest, r['start'][act]):
                    assert not team_possible(t), (path, strategy, act, t)
                for w, _, _ in r['assignment'][act]:
                    busy[w - 1].update(range(r['start'][act], r['finish'][act]))
                checked += 1
    print(f'Test 11 OK no needless waiting ({checked} activities checked)')


# ---------------------------------------------------------------------------
def test_12_random_tie_break():
    tied_workers, choices = 0, set()
    for path in load_sample(step=1000):
        first = read_msrcp_file(path, tie_break='first')[6]
        draw = read_msrcp_file(path)[6]
        assert read_msrcp_file(path)[6]['primary_skills'] == draw['primary_skills'], \
            'same file and seed must give the same primary skills'
        other_seed = read_msrcp_file(path, seed=1)[6]
        for w, levels in enumerate(draw['workforce_levels'], start=1):
            tied = [s + 1 for s, v in enumerate(levels) if v == max(levels)]
            assert draw['primary_skills'][w] in tied
            assert first['primary_skills'][w] == tied[0]
            if len(tied) > 1:
                tied_workers += 1
                choices.add(draw['primary_skills'][w] == tied[0])
                choices.add(other_seed['primary_skills'][w] == tied[0])
        assert sum(draw['max_skill_pool']) == sum(first['max_skill_pool'])
        assert sum(draw['primary_skills'].values()) > 0
    assert choices == {True, False}, 'random draw never differs from the first skill'
    print(f'Test 12 OK random tie-break among tied skills only ({tied_workers} tied workers)')


if __name__ == '__main__':
    test_1_hand_example()
    test_2_infeasible_under_A()
    test_3_matching_vs_brute_force()
    test_4_single_skilled_workforce_gives_A_equals_B()
    test_5_checker_catches_errors()
    test_6_valid_schedules_on_mslib()
    test_7_no_needless_secondary_skill()
    test_8_short_durations()
    test_9_plot_format()
    test_10_skill_levels()
    test_11_no_needless_waiting()
    test_12_random_tie_break()
    print('\nAll tests passed.')
