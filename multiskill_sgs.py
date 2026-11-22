"""
Multi-skilled Serial Schedule Generation Scheme (SGS) for MSLIB instances.

Extends the serial SGS of ProPy Experiment 3 (Python_Modules/my_RCP_Scheduler.py)
with a worker-assignment step at decision time t, for two strategies:

  Strategy A (single-skilled): a worker may only be assigned to his/her
      primary skill. If not enough primary-skill workers are free, the
      activity WAITS (start time is pushed back).
  Strategy B (multi-skilled): a worker may be assigned to any skill he/she
      has (primary or secondary). Each time an activity is staffed, as few
      secondary skills as possible are used, so they only cover a shortage
      (bottleneck).

  Both strategies: every required worker has a minimum skill level (Skill
  Level Requirements Module). Only workers at or above that level qualify.

Differences with ProPy's serial_sgs:
  - ProPy only checks a capacity number per resource per day. Here every
    individual worker gets his/her own timeline, because a multi-skilled
    worker can do only one thing at a time (counting capacity per skill would
    count him/her once for every skill and overestimate Strategy B).
  - The same workers stay on an activity from start to finish (standard
    MSRCPSP assumption). ProPy's per-day capacity check implicitly allows an
    activity to switch workers halfway. Because the serial SGS also fills
    earlier gaps in the schedule, worker time gets fragmented, so Strategy A
    here usually is equal to or longer than ProPy's serial_sgs with capacity =
    number of primary-skill holders (which also ignores skill levels).
    Both strategies use the same fixed-worker assumption, so A vs. B is fair.

Assumptions:
  - A higher level than required is allowed and does not shorten the activity.
  - Among equally good workers the lowest sufficient level is chosen, so
    experts stay free for activities that need them.
  - The Cost, Common Resource Usage and Rework modules are not used.
  - Durations are whole days. Durations passed via `durations` are rounded
    half up, with a minimum of 1 day for every activity that takes time.

This module does NOT import ProPy, so it stays fast and can be called many
times (e.g. 1,000 Monte Carlo iterations per instance).
"""

import math

STRATEGY_A = 'A'
STRATEGY_B = 'B'


# ---------------------------------------------------------------------------
# 0. Minimum skill levels per required worker
# ---------------------------------------------------------------------------
def read_skill_level_requirements(filepath, resource_requirements):
    """Reads the Skill Level Requirements Module (not returned by the parser).

    A row holds one level per required worker, grouped per skill. Requirements
    (2, 0, 1) with row "3 5 4" means: skill 1 at level >= 3, skill 1 at
    level >= 5, skill 3 at level >= 4. A row "-1" means nobody is required.
    Activities are numbered 1, 2, ... in file order.

    Returns {activity: [(skill 0-based, minimum level), ...]}.
    """
    rows, inside = [], False
    with open(filepath) as f:
        for line in f:
            line = line.strip()
            if line.startswith('\\*'):
                inside = 'Skill Level Requirements Module' in line
            elif inside and line:
                rows.append([] if line == '-1' else [int(x) for x in line.split()])

    if len(rows) != len(resource_requirements):
        raise ValueError(f'{filepath}: expected one skill-level row per activity')

    result = {}
    for act, levels in enumerate(rows, start=1):
        skills = [s for s, n in enumerate(resource_requirements[act]) for _ in range(n)]
        if len(skills) != len(levels):
            raise ValueError(f'{filepath}: activity {act} needs one level per worker')
        result[act] = list(zip(skills, levels))
    return result


# ---------------------------------------------------------------------------
# 1. Convert the output of msrcp_parser.read_msrcp_file to ProPy's formats
# ---------------------------------------------------------------------------
def to_propy_format(parsed):
    """Converts the tuple returned by read_msrcp_file into ProPy data structures.

    ProPy expects:
      activity_set:          {activity: (duration, cost)}
      activity_dependencies: {activity: (predecessors, successors)}
      resource_requirements: {activity: (req_skill_1, req_skill_2, ...)}
      resource_availability: {'Skill 1': capacity, ...}  (Strategy A capacities)

    Returns a dict with these structures plus activity_names, ms_data and
    level_requirements (read from the same file).
    """
    (
        filepath,
        activity_set_raw,
        successors_list,
        activity_names,
        resource_requirements_raw,
        res_avail_A,
        ms_data,
    ) = parsed

    activity_set = {
        act: (data['duration'], data['cost'])
        for act, data in activity_set_raw.items()
    }

    predecessors_list = {act: [] for act in activity_set}
    for act, succs in successors_list.items():
        for s in succs:
            predecessors_list[s].append(act)

    activity_dependencies = {
        act: (predecessors_list[act], list(successors_list.get(act, [])))
        for act in activity_set
    }

    resource_requirements = {
        act: tuple(reqs) for act, reqs in resource_requirements_raw.items()
    }

    resource_availability_A = {
        f'Skill {s + 1}': cap for s, cap in enumerate(res_avail_A)
    }

    return {
        'filepath': filepath,
        'activity_set': activity_set,
        'activity_dependencies': activity_dependencies,
        'activity_names': activity_names,
        'resource_requirements': resource_requirements,
        'level_requirements': read_skill_level_requirements(
            filepath, resource_requirements
        ),
        'resource_availability_A': resource_availability_A,
        'ms_data': ms_data,
    }


# ---------------------------------------------------------------------------
# 2. Activity order: identical to ProPy's build_sorted_activities_by_predecessors
#    (copied logic, so ties are broken exactly as in ProPy's serial_sgs)
# ---------------------------------------------------------------------------
def sort_activities_by_predecessors(activity_set, activity_dependencies, priority_list):
    sorted_activities = []
    priority_dict = {activity: priority for activity, priority in priority_list}
    remaining_activities = set(activity_set.keys())
    no_predecessors = [
        a for a in remaining_activities
        if not activity_dependencies.get(a, ([], []))[0]
    ]
    while remaining_activities:
        no_predecessors.sort(key=lambda a: priority_dict.get(a, float('inf')))
        current = no_predecessors.pop(0)
        sorted_activities.append(current)
        remaining_activities.remove(current)
        for a in list(remaining_activities):
            if a not in no_predecessors:
                preds = activity_dependencies.get(a, ([], []))[0]
                if all(p in sorted_activities for p in preds):
                    no_predecessors.append(a)
    return sorted_activities


# ---------------------------------------------------------------------------
# 3. Eligibility: which worker may fill which slot, in order of preference
# ---------------------------------------------------------------------------
def build_eligibility(ms_data, level_requirements, strategy):
    """Returns {(skill, min level): [(worker 0-based, cost), ...]}, best first.

    A lower cost is a better choice. The weights make the criteria strict:
      1. as few secondary skills as possible
      2. secondary skill: workers with the fewest skills, so flexible ones stay free
      3. the lowest sufficient level
    """
    if strategy not in (STRATEGY_A, STRATEGY_B):
        raise ValueError("strategy must be 'A' or 'B'")

    skills = ms_data['workforce_skills']           # skills[w][s] in {0, 1}
    levels = ms_data['workforce_levels']           # levels[w][s], 0 = no skill
    primary = ms_data['primary_skills']            # {worker 1-based: skill 1-based}

    max_slots = max((len(slots) for slots in level_requirements.values()), default=0)
    max_level = max(max(row) for row in levels)
    # One step in a criterion outweighs all lower criteria over all slots together
    breadth_weight = max_level * max_slots + 1
    secondary_weight = (ms_data['num_skills'] * breadth_weight + max_level) * max_slots + 1

    eligible = {}
    for key in {slot for slots in level_requirements.values() for slot in slots}:
        s, min_level = key
        options = []
        for w in range(ms_data['num_resources']):
            if not skills[w][s] or levels[w][s] < min_level:
                continue
            cost = levels[w][s]
            if primary[w + 1] != s + 1:
                if strategy == STRATEGY_A:
                    continue
                cost += secondary_weight + breadth_weight * sum(skills[w])
            options.append((w, cost))
        options.sort(key=lambda option: (option[1], option[0]))
        eligible[key] = options
    return eligible


# ---------------------------------------------------------------------------
# 4. Assignment step at time t (minimum-cost matching: slots -> workers)
# ---------------------------------------------------------------------------
def assign_workers(slots, eligible, is_free):
    """Gives every slot its own free worker, at the lowest total cost.

    slots:    [(skill, min level), ...], one entry per required worker
    eligible: result of build_eligibility
    is_free:  function(worker) -> True if the worker is free during the interval

    Slots are filled one by one. A new slot may move workers that were chosen
    for earlier slots if that is cheaper overall (successive shortest paths).
    If a valid assignment exists it is found, and it has the lowest cost.

    Returns [worker for each slot] or None if infeasible.
    """
    n = len(slots)
    free = {}

    # With n slots, a slot never needs more than its n best free workers
    candidates = {}
    for key in set(slots):
        best = []
        for w, cost in eligible[key]:
            if w not in free:
                free[w] = is_free(w)
            if free[w]:
                best.append((w, cost))
                if len(best) == n:
                    break
        if len(best) < slots.count(key):
            return None
        candidates[key] = best
    costs = [dict(candidates[key]) for key in slots]

    slot_of, worker_of = {}, [None] * n
    for new_slot in range(n):
        distance = {new_slot: 0}   # cheapest extra cost to free up this slot
        came_from = {}             # slot -> (previous slot, worker taken from slot)
        ends = {}                  # unused worker -> (total extra cost, last slot)
        queue = [new_slot]
        for i in queue:            # the queue grows while we go through it
            for w, cost in costs[i].items():
                if worker_of[i] == w:
                    continue
                total = distance[i] + cost
                if w in slot_of:
                    j = slot_of[w]
                    total -= costs[j][w]
                    if j not in distance or total < distance[j]:
                        distance[j] = total
                        came_from[j] = (i, w)
                        queue.append(j)
                elif w not in ends or total < ends[w][0]:
                    ends[w] = (total, i)
        if not ends:
            return None

        w = min(ends, key=lambda worker: (ends[worker][0], worker))
        i = ends[w][1]
        while True:
            previous = came_from.get(i)
            worker_of[i] = w
            slot_of[w] = i
            if i == new_slot:
                break
            i, w = previous

    return worker_of


def get_durations(project, durations=None):
    """Whole-day durations: rounded half up, at least 1 day if the activity takes time."""
    result = {a: d for a, (d, _) in project['activity_set'].items()}
    for act, d in (durations or {}).items():
        if act not in result:
            raise KeyError(f'unknown activity {act!r} in durations')
        if d < 0:
            raise ValueError(f'activity {act}: negative duration {d}')
        if result[act] > 0:
            result[act] = max(1, math.floor(d + 0.5))
    return result


# ---------------------------------------------------------------------------
# 5. The multi-skilled serial SGS
# ---------------------------------------------------------------------------
def serial_sgs_multiskill(
    project,
    priority_list,
    strategy,
    durations=None,
):
    """Serial SGS with worker assignment at decision time t.

    project:       dict returned by to_propy_format
    priority_list: list of (activity, value) from ProPy's create_priority_list
                   (lower value = higher priority, as in ProPy)
    strategy:      'A' (single-skilled) or 'B' (multi-skilled)
    durations:     optional {activity: duration} to override the file durations
                   (use this for Monte Carlo runs, see get_durations)

    Returns a dict with:
      status:               'ok' or 'infeasible'
      reason:               explanation when infeasible
      makespan:             project duration
      start, finish:        {activity: time}
      assignment:           {activity: [(worker 1-based, skill 1-based, is_secondary)]}
      activity_schedule:    ProPy format {act: [(name, dur, cost, start, end, slack)]},
                            for plotting, convert it with to_plot_format first
      worker_days:          total worker-days (identical for A and B; their cost can
                            differ, because rates depend on the workers' levels)
      secondary_assignments: number of (activity, worker) assignments on a secondary skill
      secondary_worker_days: worker-days spent on a secondary skill
      cross_training_pairs:  set of (worker, skill) secondary combinations actually used
                             (= the cross-training Strategy B relies on)
    """
    activity_set = project['activity_set']
    deps = project['activity_dependencies']
    names = project['activity_names']
    ms_data = project['ms_data']
    primary = ms_data['primary_skills']

    slots = project['level_requirements']
    dur = get_durations(project, durations)
    eligible = build_eligibility(ms_data, slots, strategy)

    # Infeasibility check: can each activity be staffed if ALL workers were free?
    for act in activity_set:
        if assign_workers(slots[act], eligible, lambda w: True) is None:
            needed = [(s + 1, level) for s, level in slots[act]]
            return {
                'status': 'infeasible',
                'reason': (
                    f'activity {act} needs (skill, min level) {needed}, which the '
                    f'workforce cannot cover under strategy {strategy}'
                ),
                'makespan': None,
            }

    horizon = sum(dur.values()) + 1
    busy = [bytearray(horizon) for _ in range(ms_data['num_resources'])]

    start, finish, assignment = {}, {}, {}

    for act in sort_activities_by_predecessors(activity_set, deps, priority_list):
        preds = deps[act][0]
        t = max((finish[p] for p in preds), default=0)
        d = dur[act]
        needed = slots[act] if d > 0 else []

        if not needed:
            chosen = []
        else:
            while True:
                chosen = assign_workers(
                    needed, eligible, lambda w: 1 not in busy[w][t:t + d]
                )
                if chosen is not None:
                    break
                t += 1  # same time increment as ProPy's serial_sgs

        for w in chosen:
            busy[w][t:t + d] = b'\x01' * d

        start[act] = t
        finish[act] = t + d
        assignment[act] = sorted(
            (w + 1, s + 1, primary[w + 1] != s + 1) for w, (s, _) in zip(chosen, needed)
        )

    makespan = max(finish.values())

    worker_days = sum(dur[a] * len(assignment[a]) for a in assignment)
    secondary = [
        (a, w, s) for a in assignment for (w, s, sec) in assignment[a] if sec
    ]

    activity_schedule = {
        a: [(names[a], dur[a], activity_set[a][1], start[a], finish[a], 0)]
        for a in activity_set
    }

    return {
        'status': 'ok',
        'makespan': makespan,
        'start': start,
        'finish': finish,
        'assignment': assignment,
        'activity_schedule': activity_schedule,
        'worker_days': worker_days,
        'secondary_assignments': len(secondary),
        'secondary_worker_days': sum(dur[a] for a, _, _ in secondary),
        'cross_training_pairs': {(w, s) for _, w, s in secondary},
    }


# ---------------------------------------------------------------------------
# 6. Validation helper: checks a result is a correct schedule
# ---------------------------------------------------------------------------
def check_schedule(project, result, strategy, durations=None):
    """Raises AssertionError if precedence, staffing, level or overlap rules are broken."""
    activity_set = project['activity_set']
    deps = project['activity_dependencies']
    reqs = project['resource_requirements']
    ms_data = project['ms_data']
    dur = get_durations(project, durations)

    start, finish, assignment = result['start'], result['finish'], result['assignment']
    for a in activity_set:
        assert finish[a] - start[a] == dur[a], f'{a}: wrong duration'
        for p in deps[a][0]:
            assert start[a] >= finish[p], f'{a} starts before predecessor {p} ends'
        if dur[a] > 0:
            counts = [0] * ms_data['num_skills']
            for w, s, _ in assignment[a]:
                assert ms_data['workforce_skills'][w - 1][s - 1] == 1, \
                    f'worker {w} lacks skill {s}'
                if strategy == STRATEGY_A:
                    assert ms_data['primary_skills'][w] == s, \
                        f'strategy A used worker {w} on non-primary skill {s}'
                counts[s - 1] += 1
            assert tuple(counts) == tuple(reqs[a]), f'{a}: staffing {counts} != {reqs[a]}'
            # Per skill: the k-th lowest assigned level must reach the k-th lowest minimum
            for s in range(ms_data['num_skills']):
                given = sorted(
                    ms_data['workforce_levels'][w - 1][s]
                    for w, k, _ in assignment[a] if k == s + 1
                )
                minimum = sorted(
                    level for k, level in project['level_requirements'][a] if k == s
                )
                assert all(g >= m for g, m in zip(given, minimum)), \
                    f'{a}: skill {s + 1} levels {given} below required {minimum}'

    intervals = {}
    for a, lst in assignment.items():
        for w, _, _ in lst:
            if dur[a] > 0:
                intervals.setdefault(w, []).append((start[a], finish[a]))
    for w, iv in intervals.items():
        iv.sort()
        for (s1, e1), (s2, _) in zip(iv, iv[1:]):
            assert s2 >= e1, f'worker {w} is double-booked'
    return True


# ---------------------------------------------------------------------------
# 7. Plotting helper
# ---------------------------------------------------------------------------
def to_plot_format(project, result):
    """Returns (activity_schedule, resource_requirements) for ProPy's plots.

    ProPy's plots need text activity IDs ('DS', 'A1', ..., 'DE'), the parser
    uses numbers. Only for plotting: scheduling keeps the numbers, because text
    IDs would make the tie-breaking differ from one Python run to the next.

        schedule, reqs = to_plot_format(project, result)
        show_gantt_chart(schedule)
        plot_resource_profiles(schedule, project['resource_availability_A'], reqs)

    The capacity in that last plot is that of Strategy A, so a Strategy B
    schedule can rise above it: that excess is covered by secondary skills.
    """
    first, last = min(project['activity_set']), max(project['activity_set'])
    key = {a: f'A{a - 1}' for a in project['activity_set']}
    key[first], key[last] = 'DS', 'DE'   # keyDummyStart, keyDummyEnd in ProPy
    schedule = {key[a]: row for a, row in result['activity_schedule'].items()}
    requirements = {key[a]: req for a, req in project['resource_requirements'].items()}
    return schedule, requirements
