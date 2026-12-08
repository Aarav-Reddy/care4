"""Deterministic semantic validation for Care4 scenario state machines.

The JSON Schema constrains the shape of a scenario template.  This module
validates the relationships between states, actions, reveals, and terminal
branches so a structurally valid template cannot strand the candidate UI.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from typing import Any

MAX_SCENARIO_TURNS = 50


class ScenarioGraphValidationError(ValueError):
    """Raised when a scenario graph is structurally valid JSON but unsafe to run."""


def _string_set(values: object) -> set[str]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        return set()
    return {value for value in values if isinstance(value, str) and value}


def _information_codes(template: Mapping[str, Any], field: str) -> set[str]:
    values = template.get(field)
    if not isinstance(values, list):
        return set()
    return {
        str(item["information_code"])
        for item in values
        if isinstance(item, dict)
        and isinstance(item.get("information_code"), str)
        and item["information_code"]
    }


def scenario_graph_issues(
    template: Mapping[str, Any], *, maximum_turns: int = MAX_SCENARIO_TURNS
) -> tuple[str, ...]:
    """Return stable, human-readable semantic issues for one template graph."""

    template_id = str(template.get("template_id") or "<unknown-template>")
    prefix = f"{template_id}: "
    issues: list[str] = []
    if maximum_turns < 1:
        return (prefix + "maximum_turns must be positive",)

    initial_state = template.get("initial_state")
    initial_details = template.get("initial_state_details")
    if not isinstance(initial_state, str) or not initial_state:
        issues.append(prefix + "initial_state is missing")
        initial_state = ""
    if not isinstance(initial_details, dict) or initial_details.get("state_code") != initial_state:
        issues.append(prefix + "initial_state and initial_state_details.state_code disagree")

    actions_value = template.get("available_actions")
    action_catalog = _string_set(actions_value)
    if not isinstance(actions_value, list) or len(action_catalog) != len(actions_value):
        issues.append(prefix + "available_actions must be a unique non-empty string catalog")

    transitions_value = template.get("transitions")
    if not isinstance(transitions_value, list) or not transitions_value:
        return tuple(sorted({*issues, prefix + "transitions must be a non-empty array"}))

    available_information = _information_codes(template, "available_information")
    hidden_information = _information_codes(template, "hidden_information")
    defined_information = available_information | hidden_information

    outgoing: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
    incoming_terminal_flags: dict[str, set[bool]] = defaultdict(set)
    transition_ids: set[str] = set()
    state_action_pairs: set[tuple[str, str]] = set()
    parsed_transitions: list[tuple[str, str, str, bool]] = []

    for index, value in enumerate(transitions_value):
        location = f"{prefix}transition[{index}]"
        if not isinstance(value, dict):
            issues.append(location + " must be an object")
            continue
        transition_id = value.get("transition_id")
        from_state = value.get("from_state")
        to_state = value.get("to_state")
        action = value.get("action_code")
        terminal = value.get("terminal")
        if not isinstance(transition_id, str) or not transition_id:
            issues.append(location + " has no transition_id")
        elif transition_id in transition_ids:
            issues.append(prefix + f"duplicate transition_id {transition_id}")
        else:
            transition_ids.add(transition_id)
        if not all(isinstance(item, str) and item for item in (from_state, to_state, action)):
            issues.append(location + " has an invalid state or action reference")
            continue
        if not isinstance(terminal, bool):
            issues.append(location + " terminal must be boolean")
            continue
        parsed_from_state = str(from_state)
        parsed_to_state = str(to_state)
        parsed_action = str(action)
        transition_ref = (
            transition_id if isinstance(transition_id, str) and transition_id else f"index-{index}"
        )
        pair = (parsed_from_state, parsed_action)
        if pair in state_action_pairs:
            issues.append(
                prefix + f"duplicate state/action pair {parsed_from_state} + {parsed_action}"
            )
        else:
            state_action_pairs.add(pair)
        if parsed_action not in action_catalog:
            issues.append(
                prefix + f"transition action {parsed_action} is absent from available_actions"
            )
        reveals = _string_set(value.get("reveals"))
        undefined_reveals = sorted(reveals - defined_information)
        for reveal in undefined_reveals:
            issues.append(
                prefix + f"transition {transition_id} reveals undefined information {reveal}"
            )
        outgoing[parsed_from_state].append((parsed_to_state, transition_ref, terminal))
        incoming_terminal_flags[parsed_to_state].add(terminal)
        parsed_transitions.append((parsed_from_state, parsed_to_state, transition_ref, terminal))

    hidden_values = template.get("hidden_information")
    if isinstance(hidden_values, list):
        for item in hidden_values:
            if not isinstance(item, dict):
                continue
            information_code = str(item.get("information_code") or "<unknown>")
            reveal_actions = _string_set(item.get("reveal_action_codes"))
            for action in sorted(reveal_actions - action_catalog):
                issues.append(
                    prefix
                    + "hidden information "
                    + f"{information_code} references unavailable action {action}"
                )

    if initial_state and initial_state not in outgoing:
        issues.append(prefix + f"initial state {initial_state} has no outgoing action")

    for state, flags in sorted(incoming_terminal_flags.items()):
        if len(flags) > 1:
            issues.append(prefix + f"state {state} is reached with conflicting terminal flags")
        if True in flags and outgoing.get(state):
            issues.append(prefix + f"terminal state {state} also has outgoing actions")

    terminal_conditions = template.get("terminal_conditions")
    has_terminal_transition = any(terminal for *_unused, terminal in parsed_transitions)
    has_terminal_conditions = (
        isinstance(terminal_conditions, list)
        and bool(terminal_conditions)
        and all(isinstance(value, str) and value.strip() for value in terminal_conditions)
    )
    if has_terminal_transition != has_terminal_conditions:
        issues.append(prefix + "terminal flags and terminal_conditions do not agree")

    reachable: set[str] = set()
    if initial_state:
        queue: deque[str] = deque([initial_state])
        while queue:
            state = queue.popleft()
            if state in reachable:
                continue
            reachable.add(state)
            for to_state, _transition_id, terminal in outgoing.get(state, []):
                if not terminal:
                    queue.append(to_state)

    for from_state, _to_state, transition_id, _terminal in parsed_transitions:
        if from_state not in reachable:
            issues.append(prefix + f"transition {transition_id} is unreachable")

    terminal_states = {
        to_state
        for from_state, to_state, _transition_id, terminal in parsed_transitions
        if terminal and from_state in reachable
    }
    for state in sorted(reachable - terminal_states):
        if not outgoing.get(state):
            issues.append(prefix + f"reachable nonterminal state {state} has no outgoing action")

    reverse: dict[str, set[str]] = defaultdict(set)
    for from_state, to_state, _transition_id, _terminal in parsed_transitions:
        if from_state in reachable:
            reverse[to_state].add(from_state)
    can_reach_terminal = set(terminal_states)
    queue = deque(sorted(terminal_states))
    while queue:
        state = queue.popleft()
        for predecessor in sorted(reverse.get(state, set())):
            if predecessor not in can_reach_terminal:
                can_reach_terminal.add(predecessor)
                queue.append(predecessor)
    for state in sorted(reachable - can_reach_terminal):
        issues.append(prefix + f"reachable state {state} cannot reach a terminal state")

    visiting: set[str] = set()
    visited: set[str] = set()
    cycle_reported = False

    def visit(state: str) -> None:
        nonlocal cycle_reported
        if state in visiting:
            if not cycle_reported:
                issues.append(prefix + "reachable cycle has no explicit bounded-cycle contract")
                cycle_reported = True
            return
        if state in visited or state in terminal_states:
            return
        visiting.add(state)
        for to_state, _transition_id, terminal in outgoing.get(state, []):
            if not terminal:
                visit(to_state)
        visiting.remove(state)
        visited.add(state)

    if initial_state:
        visit(initial_state)

    if not cycle_reported and initial_state and initial_state in can_reach_terminal:
        longest_to_state: dict[str, int] = {initial_state: 0}
        indegree: dict[str, int] = {state: 0 for state in reachable}
        for from_state, to_state, _transition_id, terminal in parsed_transitions:
            if from_state in reachable and not terminal and to_state in reachable:
                indegree[to_state] = indegree.get(to_state, 0) + 1
        topological = deque(sorted(state for state, degree in indegree.items() if degree == 0))
        while topological:
            state = topological.popleft()
            for to_state, _transition_id, terminal in outgoing.get(state, []):
                if state in longest_to_state:
                    longest_to_state[to_state] = max(
                        longest_to_state.get(to_state, 0), longest_to_state[state] + 1
                    )
                if not terminal and to_state in indegree:
                    indegree[to_state] -= 1
                    if indegree[to_state] == 0:
                        topological.append(to_state)
        longest_terminal_path = max(
            (longest_to_state.get(state, 0) for state in terminal_states), default=0
        )
        if longest_terminal_path > maximum_turns:
            issues.append(
                prefix + f"a branch needs {longest_terminal_path} turns; maximum is {maximum_turns}"
            )

    return tuple(sorted(set(issues)))


def validate_scenario_template_graph(
    template: Mapping[str, Any], *, maximum_turns: int = MAX_SCENARIO_TURNS
) -> None:
    """Raise one bounded error containing every semantic graph issue."""

    issues = scenario_graph_issues(template, maximum_turns=maximum_turns)
    if issues:
        raise ScenarioGraphValidationError("; ".join(issues))
