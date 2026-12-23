import unittest
from copy import deepcopy
from chinatravel.agent.tpc_agent.constraints.guardrails import repair_constraints, positive_exact_attractions, has_local_food_intent
from chinatravel.agent.tpc_agent.constraints.prompts import build_constraint_messages

class GuardrailTests(unittest.TestCase):
    def apply(self, text, city, constraints, catalog=(), branches=None):
        main = dict(constraints, all_satisfy=True)
        if branches is None:
            branches = [dict(constraints)]
        return repair_constraints(main, branches, {"nature_language": text, "target_city": city}, catalog)

    def test_actual_wrong_prediction_repaired(self):
        raw = {"must_depart_transport": ["train"], "must_see_attraction_type": ["历史古迹"], "must_visit_restaurant_type": ["其他中餐"]}
        text = "和闺蜜计划周末2天从重庆坐高铁到武汉游长江，想看黄鹤楼，顺便品尝当地的特色菜，请你为我们规划行程"
        main, branches = self.apply(text, "武汉", raw, ["黄鹤楼", "东湖"])
        self.assertEqual(main["must_see_attraction"], ["黄鹤楼"])
        self.assertEqual(main["must_visit_restaurant_type"], ["湖北菜"])
        self.assertNotIn("must_see_attraction_type", main)
        self.assertNotIn("must_see_attraction_type", branches[0])
        self.assertEqual(branches[0]["must_see_attraction"], ["黄鹤楼"])
        self.assertEqual(branches[0]["must_visit_restaurant_type"], ["湖北菜"])
        self.assertEqual(main["must_depart_transport"], ["train"])
        self.assertEqual(raw["must_visit_restaurant_type"], ["其他中餐"])
        self.assertEqual(repair_constraints(main, branches, {"nature_language": text,"target_city":"武汉"}, ["黄鹤楼"]), (main,branches))

    def test_exact_name_and_explicit_category(self):
        m, _ = self.apply("想看黄鹤楼，也想去历史古迹", "武汉", {"must_see_attraction_type":["历史古迹"]}, ["黄鹤楼"])
        self.assertEqual(m["must_see_attraction"], ["黄鹤楼"])
        self.assertEqual(m["must_see_attraction_type"], ["历史古迹"])

    def test_name_not_available(self):
        m, _ = self.apply("想看黄鹤楼", "武汉", {"must_see_attraction_type":["历史古迹"]}, ["东湖"])
        self.assertNotIn("must_see_attraction", m)

    def test_negative_and_location(self):
        for text in ("不想看黄鹤楼", "想去黄鹤楼附近住酒店", "住在黄鹤楼附近", "想去黄鹤楼这样的景点"):
            self.assertEqual(positive_exact_attractions(text,["黄鹤楼"]),[])

    def test_destination_not_origin(self):
        m, _ = self.apply("从北京到武汉，品尝当地的特色菜", "武汉市", {"must_visit_restaurant_type":["北京菜"]})
        self.assertEqual(m["must_visit_restaurant_type"], ["湖北菜"])

    def test_explicit_other_cuisine_is_preserved(self):
        m, _ = self.apply("想吃当地特色菜和川菜", "wuhan", {"must_visit_restaurant_type":["川菜", "其他中餐"]})
        self.assertEqual(m["must_visit_restaurant_type"], ["川菜", "湖北菜"])

    def test_negated_local_and_explicit_snacks(self):
        for text in ("不想吃当地特色菜", "想尝试当地特色小吃", "想吃川菜", "想看当地特色景点", "体验当地特色建筑", "不想品尝当地特色"):
            self.assertFalse(has_local_food_intent(text))
        m,_=self.apply("不想吃当地特色菜", "武汉", {})
        self.assertNotIn("must_visit_restaurant_type",m)

    def test_denied_local_cuisine_no_override(self):
        m,_=self.apply("想吃当地特色菜，但不吃湖北菜", "武汉", {"must_not_visit_restaurant_type":["湖北菜"]})
        self.assertNotIn("must_visit_restaurant_type", m)

    def test_or_isolation(self):
        query={"nature_language":"想看黄鹤楼或者吃当地特色菜", "target_city":"武汉"}
        main={"all_satisfy":False};branches=[{"must_see_attraction_type":["历史古迹"]},{"must_visit_restaurant_type":["其他中餐"]}]
        self.assertEqual(repair_constraints(main, branches, query, ["黄鹤楼"]),(main,branches))

    def test_generic_request_unmodified(self):
        m,_ = self.apply("计划旅游三天，预算4000元", "武汉", {"overall_budget":4000})
        self.assertEqual(m, {"all_satisfy":True,"overall_budget":4000})

    def test_prompt_profiles(self):
        q={"start_city":"重庆","target_city":"武汉","days":2,"people_number":2,"nature_language":"想看黄鹤楼"}
        for profile in ("legacy","v2.1"):
            messages=build_constraint_messages(q,profile)
            prompt="\n".join(m["content"] for m in messages)
            self.assertIn("具体景点",prompt)
            self.assertIn("黄鹤楼",prompt)
            self.assertIn("湖北菜",prompt)
        self.assertEqual(build_constraint_messages(q,"v2.1")[0]["role"],"system")

if __name__ == "__main__":
    unittest.main()
