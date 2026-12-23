import math
from .utils import time_compare_if_earlier_equal


class RuleCritic:
    """
    规则式 Critic：在进入候选选择前统一收敛策略，减少回溯与深层硬编码。
    """

    def __init__(self):
        pass

    def decide(self, state: dict) -> dict:
        """
        输入：
          state: {
            'current_day': int, 'days': int, 'current_time': str,
            'has_back_transport': bool, 'distance_to_back_km': float|None,
            'restaurant_budget': float|None, 'meal_cost_used': float,
            'people_number': int, 'back_begin_time': str|None,
            'backtrack_count': int,
            'must_see_attraction': list|None,
            'attraction_names_visiting': list,
            'must_visit_restaurant': list|None,  # 新增
            'restaurant_names_visiting': list  # 新增
          }
        输出：策略字典：
          {
            'force_back_only': bool,
            'per_meal_limit': float|None
          }
        """
        current_day = state.get('current_day', 0)
        days = state.get('days', 1)
        current_time = state.get('current_time', '')
        has_back = state.get('has_back_transport', False)
        dist_to_back = state.get('distance_to_back_km', None)
        rest_budget = state.get('restaurant_budget', None)
        meal_used = state.get('meal_cost_used', 0.0)
        people = max(1, state.get('people_number', 1))
        back_begin_time = state.get('back_begin_time')
        backtracks = state.get('backtrack_count', 0)
        must_see = state.get('must_see_attraction')
        visited = state.get('attraction_names_visiting', [])
        must_visit_rest = state.get('must_visit_restaurant')  # 新增
        visited_rest = state.get('restaurant_names_visiting', [])  # 新增

        # 🔧 扩展：检查所有必访约束（景点+餐厅）
        has_unvisited_must = False
        if must_see:
            if any(a not in visited for a in must_see):
                has_unvisited_must = True
        
        if must_visit_rest:
            if any(r not in visited_rest for r in must_visit_rest):
                has_unvisited_must = True

        force_back_only = False

        # 最后一天优先返程
        if current_day == days - 1 and current_time != '':
            hh, mm = map(int, current_time.split(':'))

            # 1. 晚间 (≥19:30) 必须强制返程
            if (hh, mm) >= (19, 30):
                # 🔧 修复：即使晚间，也要检查必访
                if has_unvisited_must:
                    print(f"[Critic] 19:30但还有未完成必访，不强制返程")
                    force_back_only = False
                else:
                    force_back_only = True

            # 2. 白天：如果有未完成的必访，则不强制返程
            elif has_unvisited_must:
                pass  # Don't force back

            # 3. 白天：如果没有必访，且已到晚间（≥19:00），则强制返程
            elif not has_unvisited_must and time_compare_if_earlier_equal("19:00", current_time):
                force_back_only = True

        per_meal_limit = None
        if rest_budget is not None:
            # 估算剩余目标餐次数（午+晚）
            remaining_days = max(days - current_day, 1)
            target_meals = remaining_days * 2
            # 粗略给每顿的上限
            remaining_budget = max(0.0, rest_budget - meal_used)
            per_meal_limit = remaining_budget / target_meals if target_meals > 0 else remaining_budget
            # 安全下限：不为负
            per_meal_limit = max(0.0, per_meal_limit)

        return {
            'force_back_only': force_back_only,
            'per_meal_limit': per_meal_limit,
        }


