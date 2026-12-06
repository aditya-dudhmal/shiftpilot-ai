"""Scheduler tests: hard constraints must never be violated."""
from app.config import DAYS
from app.scheduler import generate_schedule
from app.seed import SEED_EMPLOYEES


def _emps():
    return [{"name": e["name"], "role": e["role"],
             "max_hours_per_week": e["max_hours_per_week"],
             "availability": e["availability"]} for e in SEED_EMPLOYEES]


def test_generate_respects_availability_and_max_hours():
    result = generate_schedule(_emps())
    assert result["assignments"], "scheduler produced no assignments"
    by_emp = {}
    for a in result["assignments"]:
        emp = next(e for e in _emps() if e["name"] == a["employee_name"])
        assert a["shift"] in emp["availability"].get(a["day"], []), f"{a} violates availability"
        by_emp.setdefault(a["employee_name"], []).append(a)
    for name, shifts in by_emp.items():
        emp = next(e for e in _emps() if e["name"] == name)
        assert len(shifts) * 4 <= emp["max_hours_per_week"], f"{name} over max hours"
        days = [s["day"] for s in shifts]
        assert len(days) == len(set(days)), f"{name} double-booked on a day"


def test_generate_coverage_is_high():
    result = generate_schedule(_emps())
    # Weekly demand is 126 slots; the 20-person roster can work ~118
    # shifts, so 75%+ is the bar for this deliberately tight roster.
    assert result["coverage"] >= 0.75, f"coverage too low: {result['coverage']}"


def test_day_off_constraint_is_honoured():
    result = generate_schedule(_emps(), constraints=[
        {"kind": "day_off", "employee_name": "Maya Patel", "payload": {"day": "Friday"}}])
    assert not [a for a in result["assignments"]
                if a["employee_name"] == "Maya Patel" and a["day"] == "Friday"]


def test_evening_cap_constraint_is_honoured():
    result = generate_schedule(_emps(), constraints=[
        {"kind": "limit_evening_shifts", "employee_name": "Alex Morgan", "payload": {"max": 1}}])
    evenings = [a for a in result["assignments"]
                if a["employee_name"] == "Alex Morgan" and a["shift"] == "Evening"]
    assert len(evenings) <= 1


def test_empty_roster_returns_no_assignments():
    result = generate_schedule([])
    assert result["assignments"] == [] and result["status"] == "no-employees"


def test_empty_roster_still_reports_all_unfilled_positions():
    result = generate_schedule([])
    assert sum(v["required"] for v in result["unfilled"]) == 126


def test_shift_preference_breaks_tie_after_coverage_and_fairness():
    employee = {"name": "Test Cook", "role": "Cook", "max_hours_per_week": 4,
                "availability": {"Monday": ["Morning", "Evening"]}}
    result = generate_schedule([employee], {"Morning": {"Cook": 1}, "Evening": {"Cook": 1}},
                               [{"kind": "prefer_shift", "employee_name": "Test Cook",
                                 "payload": {"shift": "Evening"}}])
    assert [x["shift"] for x in result["assignments"]] == ["Evening"]


def test_greedy_honors_strictest_caps_avoidance_and_clopening():
    from app.scheduler import _greedy

    employee = {"name": "Test Cook", "role": "Cook", "max_hours_per_week": 8,
                "availability": {"Monday": ["Evening"], "Tuesday": ["Morning", "Midday"],
                                 "Wednesday": ["Morning"], "Thursday": ["Morning"]}}
    assignments, _, _ = _greedy(
        [employee], {s: {"Cook": 1} for s in ["Morning", "Midday", "Evening"]},
        [{"kind": "max_hours", "employee_name": "test cook", "payload": {"max_hours": cap}}
         for cap in (8, 20)] +
        [{"kind": "avoid_shift", "employee_name": "Test Cook", "payload": {"shift": "Midday"}}],
    )
    assert [(a["day"], a["shift"]) for a in assignments] == [
        ("Monday", "Evening"), ("Wednesday", "Morning"),
    ]
