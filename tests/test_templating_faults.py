import random
import re
import unittest

from api_mock_lab.faults import FaultConfig, FaultEngine, LatencyConfig
from api_mock_lab.routes import Scenario
from api_mock_lab.templating import TemplateContext, render_string, render_value


def ctx():
    return TemplateContext(
        path_params={"id": "42"},
        query={"verbose": "true"},
        headers={"X-Tenant": "acme"},
        json_body={"user": {"name": "Ada", "age": 30}, "tags": ["x", "y"]},
    )


class TestTemplating(unittest.TestCase):
    def test_path_param(self):
        self.assertEqual(render_value({"id": "{{id}}"}, ctx()), {"id": "42"})

    def test_embedded_param(self):
        self.assertEqual(render_string("user-{{id}}-x", ctx()), "user-42-x")

    def test_query_and_header(self):
        self.assertEqual(render_string("{{query.verbose}}", ctx()), "true")
        self.assertEqual(render_string("{{header.x-tenant}}", ctx()), "acme")

    def test_body_nested_and_typed(self):
        self.assertEqual(render_string("{{body.user.name}}", ctx()), "Ada")
        # Lone placeholder keeps native JSON type.
        self.assertEqual(render_value({"age": "{{body.user.age}}"}, ctx()), {"age": 30})

    def test_body_list_index(self):
        self.assertEqual(render_string("{{body.tags.1}}", ctx()), "y")

    def test_missing_is_empty(self):
        self.assertEqual(render_string("a{{nope}}b", ctx()), "ab")
        self.assertEqual(render_string("{{body.missing.deep}}", ctx()), "")

    def test_now_and_uuid(self):
        now = render_string("{{now}}", ctx())
        self.assertRegex(now, r"^\d{4}-\d{2}-\d{2}T.*Z$")
        uid = render_string("{{uuid}}", ctx())
        self.assertRegex(uid, r"^[0-9a-f-]{36}$")
        self.assertNotEqual(render_string("{{uuid}}", ctx()), uid)

    def test_nested_rendering(self):
        out = render_value({"a": [{"b": "{{id}}"}, 3, None]}, ctx())
        self.assertEqual(out, {"a": [{"b": "42"}, 3, None]})


class TestLatencyParsing(unittest.TestCase):
    def test_fixed(self):
        cfg = LatencyConfig.from_dict({"fixed_ms": 5})
        self.assertEqual(cfg.delay_ms(random.Random(1)), 5.0)

    def test_range_seeded_deterministic(self):
        cfg = LatencyConfig.from_dict({"min_ms": 10, "max_ms": 20, "seed": 3})
        a = [cfg.delay_ms(random.Random(3)) for _ in range(1)]
        rng1, rng2 = random.Random(3), random.Random(3)
        seq1 = [cfg.delay_ms(rng1) for _ in range(5)]
        seq2 = [cfg.delay_ms(rng2) for _ in range(5)]
        self.assertEqual(seq1, seq2)
        self.assertTrue(all(10 <= d <= 20 for d in seq1))
        self.assertEqual(a[0], seq1[0])

    def test_invalid_range_rejected(self):
        with self.assertRaises(ValueError):
            LatencyConfig.from_dict({"min_ms": 20, "max_ms": 10})
        with self.assertRaises(ValueError):
            LatencyConfig.from_dict({"min_ms": 5})
        with self.assertRaises(ValueError):
            LatencyConfig.from_dict({"fixed_ms": -1})


class TestFaults(unittest.TestCase):
    def test_seeded_error_sequence_deterministic(self):
        def seq():
            eng = FaultEngine(LatencyConfig(), FaultConfig(error_rate=0.5, seed=42))
            return [eng.should_error() for _ in range(10)]
        self.assertEqual(seq(), seq())
        # Matches a raw Random(42) reference sequence of < 0.5 draws.
        ref_rng = random.Random(42)
        self.assertEqual(seq(), [ref_rng.random() < 0.5 for _ in range(10)])

    def test_always_and_never(self):
        always = FaultEngine(LatencyConfig(), FaultConfig(error_rate=1.0, seed=1))
        self.assertTrue(all(always.should_error() for _ in range(5)))
        never = FaultEngine(LatencyConfig(), FaultConfig(error_rate=0.0, seed=1))
        self.assertFalse(any(never.should_error() for _ in range(5)))

    def test_drop_rate_one(self):
        eng = FaultEngine(LatencyConfig(), FaultConfig(drop_rate=1.0, seed=1))
        self.assertTrue(eng.should_drop())

    def test_invalid_rates_rejected(self):
        with self.assertRaises(ValueError):
            FaultConfig.from_dict({"error_rate": 1.5})
        with self.assertRaises(ValueError):
            FaultConfig.from_dict({"drop_rate": -0.1})


class TestScenario(unittest.TestCase):
    def test_repeat_last(self):
        sc = Scenario.from_dict({"mode": "repeat_last", "responses": [
            {"status": 202}, {"status": 200}]})
        self.assertEqual([sc.pick(i).status for i in range(4)], [202, 200, 200, 200])

    def test_cycle(self):
        sc = Scenario.from_dict({"mode": "cycle", "responses": [
            {"status": 202}, {"status": 200}]})
        self.assertEqual([sc.pick(i).status for i in range(4)], [202, 200, 202, 200])

    def test_empty_scenario_rejected(self):
        with self.assertRaises(ValueError):
            Scenario.from_dict({"responses": []})


if __name__ == "__main__":
    unittest.main()
