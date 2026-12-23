import unittest

from chinatravel.agent.tpc_agent.solver.budget_pool import BudgetPoolMixin
from chinatravel.agent.tpc_agent.constraints.budget_rules import BudgetRulesMixin


class PoolFixture(BudgetPoolMixin):
    ablation_mode = "E_rule"
    merged_budget_pool = [
        {"types": ["restaurant", "restaurant", "attraction"], "total": 100},
        {"types": ["restaurant", "innercity"], "total": 90},
    ]
    _per_pool_estimates = [{"restaurant": 40}, {"restaurant": 35}]
    intercity_budget = hotel_budget = restaurant_budget = attraction_budget = None
    innercity_budget = overall_budget = None

    def __init__(self):
        self.safe_lb_pruned_count = 0

    def _get_plan_costs(self, plan, **kwargs):
        return dict(intercity=0, hotel=0, restaurant=40, attraction=20, innercity=10)

    def _unvisited_must_lb(self, **kwargs):
        return 0, 0


class BudgetRulesFixture(BudgetRulesMixin):
    def _decompose_by_median_weights(self, pool, query):
        return {category: pool["total"] / len(pool["types"]) for category in pool["types"]}


class BudgetPoolTest(unittest.TestCase):
    def test_overlap_uses_tightest_soft_prior(self):
        self.assertEqual(PoolFixture()._soft_est("restaurant"), 35)

    def test_safe_lower_bound_ignores_soft_cap_and_deduplicates_types(self):
        f = PoolFixture()
        self.assertFalse(f._violates_safe_lb([], {"restaurant": 40}))
        self.assertTrue(f._violates_safe_lb([], {"restaurant": 41}))
        self.assertEqual(f.safe_lb_pruned_count, 1)

    def test_preprocessing_preserves_per_pool_priors(self):
        c = {"merged_budget_pool": [
            {"types": ["restaurant", "attraction"], "total": 100},
            {"types": ["restaurant", "hotel"], "total": 80},
        ], "restaurant_budget": None}
        result = BudgetRulesFixture()._decompose_merged_budget_pools(c, {"days": 2})
        self.assertEqual(result["_estimated_restaurant_budget"], 40)
        self.assertEqual(result["_per_pool_estimates"], [
            {"restaurant": 50, "attraction": 50}, {"restaurant": 40, "hotel": 40},
        ])
        self.assertIsNone(result["restaurant_budget"])


if __name__ == "__main__":
    unittest.main()
