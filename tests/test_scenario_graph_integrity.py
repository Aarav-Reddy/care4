"""Exhaustive graph and flagship submit regressions for published scenarios."""

from __future__ import annotations

import uuid
from copy import deepcopy

from apps.governance.crypto import put_encrypted_json
from apps.simulations.services import (
    apply_turn,
    deterministic_compile,
    load_ontology,
    start_session,
)
from care4.scenario_graph import MAX_SCENARIO_TURNS, scenario_graph_issues
from tests.domain_support import Care4DomainTestCase


class PublishedScenarioGraphTests(Care4DomainTestCase):
    def test_all_published_graphs_and_every_reachable_branch_terminate(self) -> None:
        ontology = load_ontology()
        self.assertEqual(len(ontology["templates"]), 18)
        for template in ontology["templates"]:
            with self.subTest(template=template["template_id"]):
                self.assertEqual(scenario_graph_issues(template), ())
                outgoing: dict[str, list[dict[str, object]]] = {}
                for transition in template["transitions"]:
                    outgoing.setdefault(transition["from_state"], []).append(transition)

                def traverse(
                    state: str,
                    depth: int,
                    path: tuple[str, ...],
                    adjacency: dict[str, list[dict[str, object]]],
                ) -> None:
                    self.assertLess(depth, MAX_SCENARIO_TURNS, path)
                    choices = adjacency.get(state, [])
                    self.assertTrue(choices, f"nonterminal dead end: {path}")
                    for choice in choices:
                        next_path = (*path, str(choice["action_code"]))
                        if choice["terminal"]:
                            self.assertTrue(next_path)
                        else:
                            traverse(
                                str(choice["to_state"]),
                                depth + 1,
                                next_path,
                                adjacency,
                            )

                traverse(str(template["initial_state"]), 0, (), outgoing)

    def test_validator_rejects_dead_end_cycle_duplicate_unreachable_and_bad_reveal(self) -> None:
        source = load_ontology()["templates"][0]
        cases: list[tuple[str, dict[str, object], str]] = []

        dead_end = deepcopy(source)
        dead_end["transitions"] = [
            item for item in dead_end["transitions"] if item["from_state"] != "ENGAGED"
        ]
        cases.append(("dead end", dead_end, "has no outgoing action"))

        cycle = deepcopy(source)
        cycle["transitions"].append(
            {
                **cycle["transitions"][0],
                "transition_id": "T_CYCLE",
                "from_state": "INFORMED",
                "action_code": "ACKNOWLEDGE_CONCERN",
                "to_state": "INITIAL",
            }
        )
        cases.append(("cycle", cycle, "bounded-cycle contract"))

        duplicate = deepcopy(source)
        duplicate["transitions"].append(
            {**duplicate["transitions"][0], "transition_id": "T_DUPLICATE"}
        )
        cases.append(("duplicate", duplicate, "duplicate state/action pair"))

        unreachable = deepcopy(source)
        unreachable["transitions"].append(
            {
                **unreachable["transitions"][0],
                "transition_id": "T_UNREACHABLE",
                "from_state": "NEVER_REACHED",
                "to_state": "STILL_UNREACHED",
            }
        )
        cases.append(("unreachable", unreachable, "is unreachable"))

        bad_reveal = deepcopy(source)
        bad_reveal["transitions"][0]["reveals"] = ["NOT_DEFINED"]
        cases.append(("bad reveal", bad_reveal, "reveals undefined information"))

        for name, template, expected in cases:
            with self.subTest(case=name):
                self.assertIn(expected, "; ".join(scenario_graph_issues(template)))

    def test_flagship_acknowledge_branch_submits_through_completion(self) -> None:
        session, _turn = self.create_session()
        instance = session.scenario_set.instances.get(ordinal=1)
        templates = load_ontology()["templates"]
        ordinary = next(
            item for item in templates if item["template_id"] == "ordinary_routine_support"
        )
        selected_templates = [
            ordinary,
            *[item for item in templates if item is not ordinary][:5],
        ]
        compiled = deterministic_compile([], selected_templates, seed=4242, mode="DEMO", count=6)
        payload = next(
            item
            for item in compiled["instances"]
            if item["source_template_id"] == "ordinary_routine_support"
        )
        payload["scenario_instance_id"] = str(instance.id)
        payload["organization_id"] = str(self.north.id)
        payload["profile_id"] = str(session.scenario_set.profile_version_id)
        payload["profile_version"] = session.scenario_set.profile_version.version_number
        payload["stable_order"] = 0
        put_encrypted_json(
            organization=self.north,
            object_uuid=instance.id,
            record_type="scenario_instance",
            schema_version="1.0",
            value=payload,
            expected_revision=instance.content_record.revision,
        )
        type(instance).objects.filter(id=instance.id).update(
            template_id="ordinary_routine_support",
            category="ORDINARY_ROUTINE_SUPPORT",
        )

        session = start_session(session, candidate=self.candidate)
        for action in (
            "ACKNOWLEDGE_CONCERN",
            "ASK_CLARIFYING_QUESTION",
            "FOLLOW_AUTHORIZED_PLAN",
        ):
            turn = apply_turn(
                session,
                candidate=self.candidate,
                action_codes=[action],
                question_code=action if action.startswith("ASK_") else "",
                request_token=uuid.uuid4(),
                expected_revision=session.revision,
            )
            self.assertEqual(turn.session_id, session.id)
            session.refresh_from_db()

        self.assertEqual(session.state, "COMPLETED")
        self.assertEqual(session.turns.count(), 3)
        self.assertTrue(hasattr(session, "assessment"))
