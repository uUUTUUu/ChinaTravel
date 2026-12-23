"""Replay a recorded extraction error through the new constraint pipeline.

This is a mock service test, not a GPU generation or FuzzyWuzzy accuracy test.
Only the tiny exact-name catalog is mocked. If fuzzywuzzy is unavailable, its
matcher is mocked for import and defensive code paths in this test process.
"""
import importlib.util
import json
import sys
import types
import unittest
from unittest.mock import patch
from difflib import SequenceMatcher
from contextlib import nullcontext

try:
    import pandas as pd
except ImportError:
    pd = None


def _fake_extract(query, names, limit=5):
    def score(name):
        return 100 if query == name else (90 if query in name else int(100 * SequenceMatcher(None, query, name).ratio()))
    return sorted(((name, score(name)) for name in names), key=lambda x: -x[1])[:limit]


def _fake_fuzzy_module():
    module = types.ModuleType("fuzzywuzzy")
    module.process = types.SimpleNamespace(extract=_fake_extract,
        extractOne=lambda q, ns: next(iter(_fake_extract(q, ns, 1)), None))
    return module


class FakeLLM:
    name = "MockLLM"
    def __init__(self):
        self.calls = []

    def generate_messages(self, messages, *, json_mode=False):
        self.calls.append("extract")
        values = {"must_depart_transport": ["train"], "must_see_attraction_type": ["历史古迹"], "must_visit_restaurant_type": ["其他中餐"]}
        return json.dumps({"main_constraints": dict(values, all_satisfy=True), "requirement_list": [values]}, ensure_ascii=False)

    def generate(self, prompt, **kwargs):
        self.calls.append("verify")
        return "是"


@unittest.skipIf(pd is None, "pandas not installed")
class PipelineReplayTest(unittest.TestCase):
    def test_qwen_error_replay(self):
        mock_missing = importlib.util.find_spec("fuzzywuzzy") is None
        ctx = patch.dict(sys.modules, {"fuzzywuzzy": _fake_fuzzy_module()}) if mock_missing else nullcontext()
        with ctx:
            from chinatravel.agent.tpc_agent.constraints.pipeline import ConstraintPipeline
            catalog = {"attraction": ["黄鹤楼", "东湖"], "restaurant": ["餐厅甲"], "accommodation": ["武汉斯威特酒店(光谷步行街华中科技大学店)"]}
            llm = FakeLLM()
            pipe = ConstraintPipeline(llm, lambda city, kind: pd.DataFrame({"name": catalog[kind]}))
            q = {"start_city": "重庆", "target_city": "武汉", "days": 2, "people_number": 2,
                 "nature_language": "和闺蜜计划周末2天从重庆坐高铁到武汉游长江，想看黄鹤楼，顺便品尝当地的特色菜，请你为我们规划行程"}
            m, branches = pipe.prepare(q)
        self.assertEqual(m["must_see_attraction"], ["黄鹤楼"])
        self.assertEqual(m["must_visit_restaurant_type"], ["湖北菜"])
        self.assertEqual(m["must_depart_transport"], ["train"])
        self.assertEqual(m["must_return_transport"], ["train"])
        self.assertNotIn("must_see_attraction_type", m)
        self.assertEqual(m, branches[0])
        self.assertEqual(llm.calls, ["extract"], "deterministic correction should not require another LLM call")

if __name__ == "__main__":
    unittest.main()
