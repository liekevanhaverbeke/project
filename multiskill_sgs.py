"""
Multi-skilled Serial Schedule Generation Scheme (SGS) for MSLIB instances.

Extends the serial SGS of ProPy Experiment 3 (Python_Modules/my_RCP_Scheduler.py)
with a worker-assignment step at decision time t, for two strategies:

  Strategy A (single-skilled): a worker may only be assigned to his/her
      primary skill. If not enough primary-skill workers are free, the
      activity WAITS (start time is pushed back).
  Strategy B (multi-skilled): a worker may be assigned to any skill he/she
      has (primary or secondary). Primary-skill workers are tried first;
      secondary skills are only used to resolve a shortage (bottleneck).

Differences with ProPy's serial_sgs:
  - ProPy only checks a capacity number per resource per day. Here every
    individual worker gets his/her own timeline, because a multi-skilled
    worker can do only one thing at a time (counting capacity per skill would
    count him/her once for every skill and overestimate Strategy B).
  - The same workers stay on an activity from start to finish (standard
    MSRCPSP assumption). ProPy's per-day capacity check implicitly allows an
    activity to switch workers halfway. Because the serial SGS also fills
    earlier gaps in the schedule, worker time gets fragmented, so Strategy A
    here can be LONGER than ProPy's serial_sgs with capacity = number of
    primary-skill holders (in a test on MSLIB4: equal in ~2/3 of the runs).
    Both strategies use the same fixed-worker assumption, so A vs. B is fair.

Assumptions:
  - Skill levels are ignored for the assignment (any worker who has a skill
    can perform it). They are only used by the parser to define the primary
    skill.
  - Durations are integers (as in ProPy). For the Monte Carlo step, pass the
    sampled durations via the `durations` argument (rounded to integers).

This module does NOT import ProPy, so it stays fast and can be called many
times (e.g. 1,000 Monte Carlo iterations per instance).
"""

STRATEGY_A = 'A'
STRATEGY_B = 'B'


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

    Returns a dict with these structures plus activity_names and ms_data.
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
# 3. Eligibility: which worker may fill which skill under each strategy
# ---------------------------------------------------------------------------
def build_eligibility(ms_data, strategy):
    """Returns eligible[s] = ordered list of workers (0-based) allowed for skill s.

    Order = preference: primary-skill workers first, then (Strategy B only)
    secondary-skill workers with the fewest skills first, so that the most
    flexible workers stay available for other bottlenecks.
    """
    skills = ms_data['workforce_skills']           # skills[w][s] in {0, 1}
    primary = ms_data['primary_skills']            # {worker 1-based: skill 1-based}
    n_workers = ms_data['num_resources']
    n_skills = ms_data['num_skills']

    eligible = []
    for s in range(n_skills):
        prim = [w for w in range(n_workers) if primary[w + 1] == s + 1]
        if strategy == STRATEGY_A:
            eligible.append(prim)
        elif strategy == STRATEGY_B:
            sec = [
                w for w in range(n_workers)
                if skills[w][s] == 1 and primary[w + 1] != s + 1
            ]
            sec.sort(key=lambda w: (sum(skills[w]), w))
            eligible.append(prim + sec)
        else:
            raise ValueError("strategy must be 'A' or 'B'")
    return eligible


# ---------------------------------------------------------------------------
# 4. Assignment step at time t (bipartite matching: skill slots -> workers)
# ---------------------------------------------------------------------------
def assign_workers(required, eligible, is_free):
    """Tries to fill every required skill slot with a distinct free worker.

    required: tuple with number of workers needed per skill
    eligible: eligible[s] = ordered list of workers allowed for skill s
    is_free:  function(worker) -> True if the worker is free during the interval

    Uses augmenting paths (Kuhn's algorithm), so if any valid assignment exists
    it is found (a simple greedy could miss it). Candidates are tried in
    preference order (primary skill first).

    Returns {slot_index: (worker, skill)} or None if infeasible.
    """
    slots = [s for s, n in enumerate(required) for _ in range(n)]
    if not slots:
        return {}

    candidates = [[w for w in eligible[s] if is_free(w)] for s in slots]

    # Quick count check before the matching
    for s, n in enumerate(required):
        if n and sum(1 for w in eligible[s] if is_free(w)) < n:
            return None

    worker_to_slot = {}

    def try_slot(i, visited):
        for w in candidates[i]:
            if w in visited:
                continue
            visited.add(w)
            if w not in worker_to_slot or try_slot(worker_to_slot[w], visited):
                worker_to_slot[w] = i
                return True
        return False

    for i in range(len(slots)):
        if not try_slot(i, set()):
            return None

    return {i: (w, slots[i]) for w, i in worker_to_slot.items()}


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
                   (use this for Monte Carlo runs)

    Returns a dict with:
      status:               'ok' or 'infeasible'
      reason:               explanation when infeasible
      makespan:             project duration
      start, finish:        {activity: time}
      assignment:           {activity: [(worker 1-based, skill 1-based, is_secondary)]}
      activity_schedule:    ProPy format {act: [(name, dur, cost, start, end, slack)]},
                            usable with show_gantt_chart / plot_resource_profiles
      worker_days:          total worker-days (identical for A and B)
      secondary_assignments: number of (activity, worker) assignments on a secondary skill
      secondary_worker_days: worker-days spent on a secondary skill
      cross_training_pairs:  set of (worker, skill) secondary combinations actually used
                             (= the cross-training Strategy B relies on)
    """
    activity_set = project['activity_set']
    deps = project['activity_dependencies']
    reqs = project['resource_requirements']
    names = project['activity_names']
    ms_data = project['ms_data']
    primary = ms_data['primary_skills']

    dur = {a: activity_set[a][0] for a in activity_set}
    if durations is not None:
        dur.update({a: int(round(d)) for a, d in durations.items()})

    eligible = build_eligibility(ms_data, strategy)

    # Infeasibility check: can each activity be staffed if ALL workers were free?
    for act, req in reqs.items():
        if assign_workers(req, eligible, lambda w: True) is None:
            return {
                'status': 'infeasible',
                'reason': (
                    f'activity {act} needs {list(req)} workers per skill, which the '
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
        req = reqs[act]

        if d == 0 or sum(req) == 0:
            chosen = {}
        else:
            while True:
                chosen = assign_workers(
                    req, eligible, lambda w: 1 not in busy[w][t:t + d]
                )
                if chosen is not None:
                    break
                t += 1  # same time increment as ProPy's serial_sgs

        for w, s in chosen.values():
            busy[w][t:t + d] = b'\x01' * d

        start[act] = t
        finish[act] = t + d
        assignment[act] = sorted(
            (w + 1, s + 1, primary[w + 1] != s + 1) for w, s in chosen.values()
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
    """Raises AssertionError if precedence, staffing or worker-overlap rules are broken."""
    activity_set = project['activity_set']
    deps = project['activity_dependencies']
    reqs = project['resource_requirements']
    ms_data = project['ms_data']
    dur = {a: activity_set[a][0] for a in activity_set}
    if durations is not None:
        dur.update({a: int(round(d)) for a, d in durations.items()})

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
