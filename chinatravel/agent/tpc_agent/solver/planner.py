"""Composition root for the stateful symbolic travel planner."""
import os

from chinatravel.agent.base import BaseAgent
from chinatravel.environment.tools.poi.apis import Poi

from .activities import ActivityMixin
from .budget_pool import BudgetPoolMixin
from .constraint_keys import SOLVER_CONSTRAINT_KEYS
from .dfs import DFSMixin
from .execution import DirectExecutionMixin
from .ranking import RankingMixin
from .rule_critic import RuleCritic
from .search import SearchMixin
from .transport import TransportMixin
from .validation import ValidationMixin


class SymbolicPlanner(
    BudgetPoolMixin,
    SearchMixin,
    DFSMixin,
    ValidationMixin,
    RankingMixin,
    ActivityMixin,
    TransportMixin,
    DirectExecutionMixin,
    BaseAgent,
):
    # Used by the OR-branch reset protocol in SearchMixin.
    core_constraint_keys = SOLVER_CONSTRAINT_KEYS

    def __init__(self, **kwargs):
        super().__init__(name="SymbolicPlanner", **kwargs)
        cache_dir = kwargs.get("cache_dir", "cache/")
        if not os.path.exists(cache_dir):
            os.makedirs(cache_dir)
        self.cache_dir = cache_dir

        self.method = kwargs["method"]
        self.ablation_mode = kwargs.get("ablation_mode", "E_rule")
        self.safe_lb_pruned_count = 0
        self._hotel_budget_bt = 0
        self.memory = {}
        self.TIME_CUT = 60 * 5 - 10
        self.debug = kwargs.get("debug", False)
        self.poi_search = Poi()

        # 规则式 Critic
        self.critic = RuleCritic()

        self.visited_attractions = set()
        self.visited_restaurants = set()

        self.best_plan_overall = {}
        self.least_logic_err = 1000
