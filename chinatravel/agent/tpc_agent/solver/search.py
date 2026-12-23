"""Stateful solver component; shares original solver state via facade."""
import time
import pandas as pd
import json
from chinatravel.agent.tpc_agent.solver.utils import (
    time_compare_if_earlier_equal,
    calc_cost_from_itinerary_wo_intercity,
    add_time_delta,
    get_time_delta,
    TimeOutError,
    extract_user_constraints_by_DSL,
)
from chinatravel.agent.tpc_agent.solver.rule_critic import RuleCritic

class SearchMixin:
    def symbolic_search(self, symoblic_query, constraints_json=None, requirement_list=None):
        # 计时器和计数器初始化
        self.time_before_search = time.time()
        self.llm_inference_time_count = 0
        self.llm_rec_format_error = 0
        self.llm_rec_count = 0
        self.search_nodes = 0
        self.backtrack_count = 0
        self.constraints_validation_count = 0
        self.commonsense_pass_count = 0
        self.logical_pass_count = 0
        self.all_constraints_pass = 0
        self.least_plan_schema, self.least_plan_comm, self.least_plan_logic = None, None, None
        self.least_plan_logical_pass = -1

        # 关键修复：在使用 self.memory 之前，必须先加载城市数据
        target_city = symoblic_query["target_city"]
        if target_city in self.env.support_cities and symoblic_query["start_city"] in self.env.support_cities:
            self.memory["accommodations"] = self.collect_poi_info_all(target_city, "accommodation")
            self.memory["attractions"] = self.collect_poi_info_all(target_city, "attraction")
            self.memory["restaurants"] = self.collect_poi_info_all(target_city, "restaurant")
        else:
            return False, {"error_info": f"Unsupported cities {symoblic_query['start_city']} -> {target_city}."}

        self.query = symoblic_query
        
        print(f"User's Constraints: \n{symoblic_query['nature_language']}")

        # 提取用户约束 (hard logic)
        if constraints_json is None or requirement_list is None:
            constraints_json, requirement_list = extract_user_constraints_by_DSL(symoblic_query, self.memory)

        # 设置约束属性
        self.all_satisfy = constraints_json.get("all_satisfy", True)
        self.must_see_attraction = constraints_json.get("must_see_attraction", None)
        self.must_see_attraction_type = constraints_json.get("must_see_attraction_type", None)
        self.must_not_see_attraction = constraints_json.get("must_not_see_attraction", None)
        self.must_not_see_attraction_type = constraints_json.get("must_not_see_attraction_type", None)
        self.only_free_attractions = constraints_json.get("only_free_attractions", None)
        self.must_visit_restaurant = constraints_json.get("must_visit_restaurant", None)
        self.must_visit_restaurant_type = constraints_json.get("must_visit_restaurant_type", None)
        self.must_not_visit_restaurant = constraints_json.get("must_not_visit_restaurant", None)
        self.must_not_visit_restaurant_type = constraints_json.get("must_not_visit_restaurant_type", None)
        self.activities_stay_time_dict = constraints_json.get("activities_stay_time_dict", None)
        self.activities_arrive_time_dict = constraints_json.get("activities_arrive_time_dict", None)
        self.activities_leave_time_dict = constraints_json.get("activities_leave_time_dict", None)
        self.activities_visit_period_dict = constraints_json.get("activities_visit_period_dict", None)
        self.must_live_hotel = constraints_json.get("must_live_hotel", None)
        self.must_not_live_hotel = constraints_json.get("must_not_live_hotel", None)
        self.must_live_hotel_feature = constraints_json.get("must_live_hotel_feature", None)
        self.must_not_live_hotel_feature = constraints_json.get("must_not_live_hotel_feature", None)
        self.must_live_hotel_location_limit = constraints_json.get("must_live_hotel_location_limit", None)
        self.must_live_hotel_price_per_person_per_night = constraints_json.get("must_live_hotel_price_per_person_per_night", None)  # 🔧 新增：人均每晚价格上限
        self.bed_number = constraints_json.get("bed_number", None)
        self.room_number = constraints_json.get("room_number", None)
        self.attraction_visit_order = constraints_json.get("attraction_visit_order", None)
        self.must_innercity_transport = constraints_json.get("must_innercity_transport", None)  # 🔧 语义：至少使用一次（已合并 preferred）
        self.must_not_innercity_transport = constraints_json.get("must_not_innercity_transport", None)
        self.transport_rules_by_distance = constraints_json.get("transport_rules_by_distance", None)
        self.must_depart_transport = constraints_json.get("must_depart_transport", None)
        self.must_return_transport = constraints_json.get("must_return_transport", None)
        self.must_not_depart_transport = constraints_json.get("must_not_depart_transport", None)
        self.must_not_return_transport = constraints_json.get("must_not_return_transport", None)
        # 🔧 新增：特定班次约束
        self.must_depart_train_id = constraints_json.get("must_depart_train_id", None)
        self.must_return_train_id = constraints_json.get("must_return_train_id", None)
        self.must_depart_flight_id = constraints_json.get("must_depart_flight_id", None)
        self.must_return_flight_id = constraints_json.get("must_return_flight_id", None)
        # 🔧 新增：交通时间约束
        self.must_depart_time_range = constraints_json.get("must_depart_time_range", None)
        self.must_return_time_range = constraints_json.get("must_return_time_range", None)
        self.must_depart_arrival_time_range = constraints_json.get("must_depart_arrival_time_range", None)
        self.must_return_arrival_time_range = constraints_json.get("must_return_arrival_time_range", None)
        
        # 🔧 关键修复：区分精确预算（硬约束）和估算预算（软引导）
        # - 精确预算：用户明确指定，必须严格满足（如 hotel_budget: 2000）
        # - 估算预算：从合并预算池分解得到，仅作为搜索引导，不强制检查（如 _estimated_hotel_budget: 800）
        # - 合并预算池：最终只检查池内所有类型的总和 ≤ total
        
        # 只读取精确预算（不包括estimated）
        self.attraction_budget = constraints_json.get("attraction_budget", None)
        self.restaurant_budget = constraints_json.get("restaurant_budget", None)
        self.restaurant_price_per_person_max = constraints_json.get("restaurant_price_per_person_max", None)
        self.hotel_budget = constraints_json.get("hotel_budget", None)
        self.innercity_budget = constraints_json.get("innercity_budget", None)
        self.intercity_budget = constraints_json.get("intercity_budget", None)
        self.overall_budget = constraints_json.get("overall_budget", None)
        
        # 🔧 存储估算预算（仅用于排序/引导，不作为硬约束）
        self._estimated_attraction_budget = constraints_json.get("_estimated_attraction_budget", None)
        self._estimated_restaurant_budget = constraints_json.get("_estimated_restaurant_budget", None)
        self._estimated_hotel_budget = constraints_json.get("_estimated_hotel_budget", None)
        self._estimated_innercity_budget = constraints_json.get("_estimated_innercity_budget", None)
        self._estimated_intercity_budget = constraints_json.get("_estimated_intercity_budget", None)
        
        # 🔧 调试日志：显示估算预算（仅作为参考，不强制检查）
        estimated_budgets = []
        if self._estimated_attraction_budget:
            estimated_budgets.append(f"景点(≈{self._estimated_attraction_budget}元)")
        if self._estimated_restaurant_budget:
            estimated_budgets.append(f"餐饮(≈{self._estimated_restaurant_budget}元)")
        if self._estimated_hotel_budget:
            estimated_budgets.append(f"酒店(≈{self._estimated_hotel_budget}元)")
        if self._estimated_innercity_budget:
            estimated_budgets.append(f"市内交通(≈{self._estimated_innercity_budget}元)")
        if self._estimated_intercity_budget:
            estimated_budgets.append(f"城际交通(≈{self._estimated_intercity_budget}元)")
        if estimated_budgets:
            print(f"[预算池分解] 估算预算（软引导）: {', '.join(estimated_budgets)}")
        # 🔧 新增：存储合并预算约束池（用于最终验证）
        self.merged_budget_pool = constraints_json.get("merged_budget_pool", None)
        self.hotel_price_per_room_night_max = constraints_json.get("hotel_price_per_room_night_max", None)
        self._per_pool_estimates = constraints_json.get("_per_pool_estimates", None)
        self.safe_lb_pruned_count = 0
        self._hotel_budget_bt = 0

        self.requirement_list = requirement_list

        self.critic = RuleCritic()
        self.stop_search = False
        self.default_plan = {
            "people_number": symoblic_query["people_number"],
            "start_city": symoblic_query["start_city"],
            "target_city": symoblic_query["target_city"],
            "itinerary": [],
        }
        
        # 关键修复：初始化所有在搜索过程中使用的状态变量
        self.too_many_backtrack = False
        self.all_satisfy_flag = False
        self.best_plan_overall = None
        
        # 主搜索逻辑
        success, plan = self._perform_search_with_or_logic(symoblic_query)
        return success, plan

    def _perform_search_with_or_logic(self, query):
        # ---------- OR逻辑优化：逐分支尝试策略 ----------
        if (self.all_satisfy is False) and isinstance(self.requirement_list, list) and len(self.requirement_list) > 1:
            print(f"\n[OR逻辑] 检测到{len(self.requirement_list)}个可选分支，将逐个尝试...")
            
            est_keys = [
                "_estimated_attraction_budget",
                "_estimated_restaurant_budget",
                "_estimated_hotel_budget",
                "_estimated_innercity_budget",
                "_estimated_intercity_budget",
                "_per_pool_estimates",
                "hotel_price_per_room_night_max",
            ]
            original_constraints = {k: getattr(self, k, None) for k in self.core_constraint_keys + est_keys}
            
            for branch_idx, branch_constraint in enumerate(self.requirement_list):
                if not isinstance(branch_constraint, dict):
                    continue
                
                print(f"\n[OR逻辑] 尝试分支 {branch_idx + 1}/{len(self.requirement_list)}: {branch_constraint}")
                
                # 恢复原始约束（含预算估算与单间限价，防止跨分支状态污染）
                for key, val in original_constraints.items():
                    setattr(self, key, val)
                # 清空上一分支的估算先验，仅保留当前分支显式携带的估算（若有）
                for ek in est_keys:
                    if ek not in branch_constraint:
                        setattr(self, ek, None)
                
                # 注入当前分支的约束
                self.all_satisfy = True
                for key, val in branch_constraint.items():
                    if val is not None:
                        setattr(self, key, val)
                
                self.backtrack_count = 0
                self.too_many_backtrack = False
                self.stop_search = False
                self._hotel_budget_bt = 0
                
                try:
                    success, plan = self._do_search_with_constraints(query)
                    has_full_itin = isinstance(plan, dict) and len(plan.get("itinerary", [])) >= int(query.get("days", 1))
                    if success and has_full_itin:
                        print(f"\n[OR逻辑] 分支 {branch_idx + 1} 成功生成方案！")
                        return True, plan
                    else:
                        print(f"[OR逻辑] 分支 {branch_idx + 1} 搜索失败，尝试下一个分支...")
                except Exception as e:
                    print(f"[OR逻辑] 分支 {branch_idx + 1} 异常: {e}，尝试下一个分支...")
                
                self.backtrack_count = 0
                self.too_many_backtrack = False
                self.stop_search = False
                self._hotel_budget_bt = 0
            
            print(f"\n[OR逻辑] 所有分支都失败，返回无解（避免退回丢失分支预算约束的误判方案）...")
            self.all_satisfy = False
            for key, val in original_constraints.items():
                setattr(self, key, val)
            return False, self.default_plan
        
        # 执行主搜索逻辑 (AND 或 单分支)
        return self._do_search_with_constraints(query)

    def _do_search_with_constraints(self, query):
        """
        执行主搜索逻辑：遍历去程/返程/酒店组合，调用DFS生成方案
        """
        # 重置访问记录（每次分支搜索都要清空）
        poi_plan = {}
        self.restaurants_visiting = []
        self.attractions_visiting = []
        self.food_type_visiting = []
        self.spot_type_visiting = []
        self.attraction_names_visiting = []
        self.restaurant_names_visiting = []
        
        query_room_number = self.room_number
        query_room_numbed = self.bed_number
        
        print(f"query room number: {query_room_number}")
        print(f"query room numbed: {query_room_numbed}")
        
        if self.transport_rules_by_distance is not None:
            if isinstance(self.transport_rules_by_distance, str):
                    self.transport_rules_by_distance = json.loads(self.transport_rules_by_distance)
            elif isinstance(self.transport_rules_by_distance, dict):
                self.transport_rules_by_distance = [self.transport_rules_by_distance]
            elif isinstance(self.transport_rules_by_distance, list):
                self.transport_rules_by_distance = [
                    rule for rule in self.transport_rules_by_distance if isinstance(rule, dict)
                ]

        source_city = query["start_city"] # 获取出发城市
        target_city = query["target_city"] # 获取目标城市

        query_room_number = self.room_number
        query_room_numbed = self.bed_number

        # ---------- OR逻辑启发式标志：当 all_satisfy=False 时，根据分支内容启用相应的排序/偏好 ----------
        self.or_has_attraction_budget = False
        self.or_has_restaurant_budget = False
        self.or_has_overall_budget = False
        self.or_hotel_features = set()
        if isinstance(self.requirement_list, list) and (self.all_satisfy is False):
            for req in self.requirement_list:
                if not isinstance(req, dict):
                    continue
                if req.get("attraction_budget") is not None:
                    self.or_has_attraction_budget = True
                if req.get("restaurant_budget") is not None:
                    self.or_has_restaurant_budget = True
                if req.get("overall_budget") is not None:
                    self.or_has_overall_budget = True
                feats = req.get("must_live_hotel_feature")
                if feats:
                    if isinstance(feats, list):
                        self.or_hotel_features.update([str(f) for f in feats])
                    else:
                        self.or_hotel_features.add(str(feats))

        # 收集去程和返程的城际火车交通选项
        train_go = self.collect_intercity_transport(source_city, target_city, "train")
        train_back = self.collect_intercity_transport(target_city, source_city, "train")

        # 收集去程和返程的城际飞机交通选项
        flight_go = self.collect_intercity_transport(
            source_city, target_city, "airplane"
        )
        flight_back = self.collect_intercity_transport(
            target_city, source_city, "airplane"
        )

        # 🔧 关键修复：must_not_depart_transport 去程不允许的方式（使用独立if，不用elif）
        if self.must_not_depart_transport is not None:
            if "train" in self.must_not_depart_transport:
                train_go = pd.DataFrame()  # 置空火车
            if "airplane" in self.must_not_depart_transport:
                flight_go = pd.DataFrame()  # 置空飞机

        # 🔧 关键修复：must_not_return_transport 返程不允许的方式（使用独立if）
        if self.must_not_return_transport is not None:
            if "train" in self.must_not_return_transport:
                train_back = pd.DataFrame()
            if "airplane" in self.must_not_return_transport:
                flight_back = pd.DataFrame()

        # 🔧 关键修复：must_depart_transport 去程必须的方式
        # 语义：如果指定了必须的方式，则只保留这些方式（清空其他方式）
        if self.must_depart_transport is not None:
            must_depart_set = set(self.must_depart_transport)
            # 如果只允许火车 → 清空飞机
            if "train" in must_depart_set and "airplane" not in must_depart_set:
                flight_go = pd.DataFrame()
            # 如果只允许飞机 → 清空火车
            elif "airplane" in must_depart_set and "train" not in must_depart_set:
                train_go = pd.DataFrame()
            # 如果两者都允许，则都不清空（保留所有方式）

        # 🔧 关键修复：must_return_transport 返程必须的方式
        # 语义：如果指定了必须的方式，则只保留这些方式（清空其他方式）
        if self.must_return_transport is not None:
            must_return_set = set(self.must_return_transport)
            # 如果只允许火车 → 清空飞机
            if "train" in must_return_set and "airplane" not in must_return_set:
                flight_back = pd.DataFrame()
            # 如果只允许飞机 → 清空火车
            elif "airplane" in must_return_set and "train" not in must_return_set:
                train_back = pd.DataFrame()
            # 如果两者都允许，则都不清空（保留所有方式）

        # 计算可用航班和火车的数量，如果为 None 则设为 0
        flight_go_num = 0 if flight_go is None else flight_go.shape[0]
        train_go_num = 0 if train_go is None else train_go.shape[0]
        flight_back_num = 0 if flight_back is None else flight_back.shape[0]
        train_back_num = 0 if train_back is None else train_back.shape[0]

        # 合并最终的去程与返程交通选项
        # 🔧 修复：使用 ignore_index=True 重置索引，避免索引重复导致的问题
        go_info = pd.concat([train_go, flight_go], axis=0, ignore_index=True)
        back_info = pd.concat([train_back, flight_back], axis=0, ignore_index=True)

        # 打印调试信息，显示交通选项数量
        if self.debug:
            print(
                "from {} to {}: {} flights, {} trains".format(
                    source_city, target_city, flight_go_num, train_go_num
                )
            )
            print(
                "from {} to {}: {} flights, {} trains".format(
                    target_city, source_city, flight_back_num, train_back_num
                )
            )

            print(go_info.head())
            print(back_info.head())

        # 🔧 检查交通数据是否为空
        if go_info is None or go_info.empty:
            print(f"[错误] 从{query['start_city']}到{query['target_city']}没有可用的交通方式")
            return False, {"error": "无可用交通方式", "itinerary": []}
        
        if back_info is None or back_info.empty:
            print(f"[错误] 从{query['target_city']}到{query['start_city']}没有可用的返程交通")
            return False, {"error": "无可用返程交通", "itinerary": []}

        # 对去程城际交通进行排序
        ranking_go = self.ranking_intercity_transport_go(go_info, query)

        # 对酒店进行排序
        ranking_hotel = self.ranking_hotel(self.memory["accommodations"], query)

        default_hotel = (
            self.memory["accommodations"]
            .sort_values(by="price")
            .index
            .tolist()
        )

        # 根据查询对市内交通进行排序
        # 🔧 修复：must_innercity_transport 表示"至少使用一次"，而非"只能使用"
        # 因此不应该硬替换 ranking，而是调整优先级
        self.innercity_transports_ranking = ["metro", "taxi", "walk"]
        
        # 如果有 must_innercity_transport，将其放在前面（提高优先级）
        if self.must_innercity_transport is not None:
            must_set = set(self.must_innercity_transport)
            # 将 must 的交通方式放在最前面
            must_list = [t for t in self.must_innercity_transport if t in ["metro", "taxi", "walk"]]
            # 将其他交通方式放在后面
            other_list = [t for t in ["metro", "taxi", "walk"] if t not in must_set]
            self.innercity_transports_ranking = must_list + other_list
            print(f"[市内交通优先级] must_innercity_transport={self.must_innercity_transport}, 调整后排名: {self.innercity_transports_ranking}")
        
        # 排除禁止的交通方式
        if self.must_not_innercity_transport is not None:
            self.innercity_transports_ranking = [
                t for t in self.innercity_transports_ranking
                if t not in self.must_not_innercity_transport
            ]
            print(f"[市内交通排除] must_not_innercity_transport={self.must_not_innercity_transport}, 最终排名: {self.innercity_transports_ranking}")
        
        # 🔧 新增：预算可行性检查 - 避免无效回溯
        # 如果有城际预算约束，检查最便宜的往返组合是否满足预算
        forced_cheapest_transport = False  # 标志：是否强制使用最便宜组合
        forced_go_idx = None
        forced_back_idx = None
        
        if self.intercity_budget is not None and not go_info.empty and not back_info.empty:
            # 找到最便宜的去程和返程
            go_costs = go_info["Cost"].fillna(float('inf'))
            back_costs = back_info["Cost"].fillna(float('inf'))
            
            min_go_cost = go_costs.min()
            min_back_cost = back_costs.min()
            min_intercity_cost = (min_go_cost + min_back_cost) * query["people_number"]
            
            if self.intercity_budget < min_intercity_cost:
                # 预算不足，无法满足约束
                print(f"⚠️ [预算可行性检查] 城际预算{self.intercity_budget}元不足！")
                print(f"   最便宜组合需要: {min_intercity_cost:.2f}元")
                print(f"   去程最低: {min_go_cost:.2f}元/人 × {query['people_number']}人 = {min_go_cost * query['people_number']:.2f}元")
                print(f"   返程最低: {min_back_cost:.2f}元/人 × {query['people_number']}人 = {min_back_cost * query['people_number']:.2f}元")
                print(f"   → [降级策略] 强制选择最便宜的往返组合（忽略预算约束）")
                
                # 🔧 找到最便宜的去程和返程的位置索引
                # 方法：遍历找到Cost最小的行的位置
                forced_go_idx = None
                forced_back_idx = None
                
                for i in range(len(go_info)):
                    if go_info.iloc[i]["Cost"] == min_go_cost:
                        forced_go_idx = i
                        break
                
                for i in range(len(back_info)):
                    if back_info.iloc[i]["Cost"] == min_back_cost:
                        forced_back_idx = i
                        break
                
                if forced_go_idx is not None and forced_back_idx is not None:
                    forced_cheapest_transport = True
                    # 修改ranking_go，只包含最便宜的选项
                    ranking_go = [forced_go_idx]
                else:
                    print(f"   ❌ [降级策略失败] 无法找到最便宜的交通组合索引")
                    forced_cheapest_transport = False
        
        # [ABLATION Safe LB] Pre-loop mathematical lower-bound check over all intercity & hotel options
        if self._violates_global_safe_lb(go_info, back_info, query):
            return False, self.default_plan

        # 遍历排序后的去程交通
        intercity_budget_msg = "intercity budget not satisfied, backtrack..."
        intercity_budget_count = 0
        for go_i in ranking_go:
            go_info_i = go_info.iloc[go_i]  # 获取当前去程交通信息
            if pd.isna(go_info_i["Cost"]):
                continue
            poi_plan["go_transport"] = go_info_i  # 将其添加到计划中
            self.search_nodes += 1

            # 对返程城际交通进行排序（依赖于去程信息）
            # 🔧 修改：如果强制使用最便宜组合，只返回最便宜的返程
            if forced_cheapest_transport:
                ranking_back = [forced_back_idx]
                print(f"   → [降级策略] 只尝试最便宜的返程班次（避免无效回溯）")
            else:
                ranking_back = self.ranking_intercity_transport_back(
                    back_info, query, go_info_i
                )
            
            # 🔧 存储所有返程选项(用于极小预算提前返程决策)
            poi_plan["back_transport_all_options"] = back_info.to_dict('records')
            
            # 遍历排序后的返程交通
            for back_i in ranking_back:
                if time.time() > self.time_before_search + self.TIME_CUT:
                    self.default_plan["backtrack_count"] = self.backtrack_count
                    return True, self.default_plan

                back_info_i = back_info.iloc[back_i]  # 获取当前返程交通信息
                if pd.isna(back_info_i["Cost"]):
                    continue
                poi_plan["back_transport"] = back_info_i  # 将其添加到计划中

                self.search_nodes += 1

                # 检查城际交通预算
                # 🔧 修改：如果使用强制最便宜组合策略，跳过预算检查（我们知道会超，但这是最优解）
                self.intercity_cost = (poi_plan["go_transport"]["Cost"] + poi_plan["back_transport"]["Cost"]) * query["people_number"]
                if not self.too_many_backtrack and not forced_cheapest_transport:
                    if self.intercity_budget is not None and self.intercity_budget < self.intercity_cost:
                        intercity_budget_count += 1
                        print(f"{intercity_budget_msg}（{intercity_budget_count}次）".ljust(80), end='\r', flush=True)
                        print("intercity budget not satisfied, backtrack...")
                        self.backtrack_count += 1
                        continue
                elif forced_cheapest_transport:
                    # 计算实际成本（用于后续预算管理）
                    print(f"   → [降级策略] 使用最便宜组合（实际成本{self.intercity_cost:.2f}元 > 预算{self.intercity_budget}元），继续规划")

                # [ABLATION Safe LB] Prune intercity pair before hotel loop if provably infeasible
                if self._violates_safe_lb([], include_selected_hotel=False, min_hotel_lb=self._min_possible_hotel_cost(query)):
                    self.backtrack_count += 1
                    continue

                if query["days"] > 1:  # 如果天数大于 1，则需要考虑酒店
                    # cnt = 0
                    # 🔧 优化：基于去程终点站动态排序酒店（预算模式下距离优先）
                    if self.innercity_budget is not None:
                        # 使用去程交通的终点站作为参考位置
                        arrival_station = go_info_i["To"]
                        ranking_hotel_dynamic = self.ranking_hotel(
                            self.memory["accommodations"], 
                            query, 
                            current_position=arrival_station
                        )
                    else:
                        # 无预算约束，使用预先计算的价格排序
                        ranking_hotel_dynamic = ranking_hotel
                    
                    # 遍历排序后的酒店选项
                    for hotel_i in ranking_hotel_dynamic:
                        # 获取当前酒店信息
                        poi_plan["accommodation"] = self.memory["accommodations"].iloc[hotel_i]

                        # 获取酒店房间类型（床位数）
                        room_type = poi_plan["accommodation"]["numbed"]
                        self.search_nodes += 1

                        # 计算所需的房间数量
                        required_rooms = (int((query["people_number"] - 1) / room_type) + 1)

                        # 检查查询中的房间类型是否与当前酒店匹配，不匹配则回溯
                        if not self.too_many_backtrack:
                            if query_room_numbed != None and query_room_numbed != room_type:
                                self.backtrack_count += 1
                                print("bed_number not match, backtrack...")
                                continue

                        # 如果查询中指定了房间数量，则使用该数量
                        if query_room_number != None:
                            required_rooms = query_room_number

                        # 检查房间数量和类型是否满足人数要求
                        if query_room_number != None and query_room_numbed != None:
                            pass  # 如果同时指定了房间数量和类型，则直接通过
                        else:
                            if (
                                    room_type * required_rooms >= query["people_number"]
                            ) and (
                                    room_type * required_rooms < query["people_number"] + room_type
                            ):
                                pass  # 如果房间足够容纳人数且不过分多余，则通过
                            else:
                                if query_room_number != None and room_type == 2:
                                    pass   # 特殊情况，如果指定了房间数量且房间类型为2，则通过
                                else:
                                    if not self.too_many_backtrack:
                                        self.backtrack_count += 1
                                        # print("room_number * room_type not match, backtrack...")
                                        continue  # 不满足要求则回溯

                        # 所需的房间数量
                        self.required_rooms = required_rooms

                        # 检查酒店的预算
                        self.hotel_cost = poi_plan["accommodation"]["price"] * required_rooms * (query["days"] - 1)
                        if self.hotel_price_per_room_night_max is not None and poi_plan["accommodation"]["price"] > self.hotel_price_per_room_night_max + 1e-6:
                            self.backtrack_count += 1
                            continue
                        if not self.too_many_backtrack:
                            if self.hotel_budget is not None and self.hotel_budget < self.hotel_cost:
                                self.backtrack_count += 1
                                #print("hotel budget not satisfied, backtrack...")
                                continue

                        # 检查当前总预算
                        self.overall_cost = self.intercity_cost + self.hotel_cost
                        if not self.too_many_backtrack:
                            if self.overall_budget is not None and self.overall_budget < self.overall_cost:
                                self.backtrack_count += 1
                                print("overall cost < intercity + hotel, backtrack...")
                                print(f"[早期预算检查] 总预算{self.overall_budget:.1f}元 < 城际{self.intercity_cost:.1f}+酒店{self.hotel_cost:.1f} = {self.overall_cost:.1f}元")
                                continue

                        # [ABLATION Safe LB] Prune hotel before DFS if intercity + hotel + must_lb > any pool/budget
                        if self._violates_safe_lb([]):
                            self.backtrack_count += 1
                            continue

                        self._hotel_budget_bt = 0
                        print("search: ...")
                        # 尝试通过 DFS 搜索 POI 计划
                        try:
                            success, plan = self.dfs_poi(
                                query,
                                poi_plan, # go、back、accommodation
                                plan=[],
                                current_time="",
                                current_position="",
                            )
                        except TimeOutError as e:
                            print("TimeOutError")
                            return False, {"error_info": "TimeOutError"}
                        # exit(0)

                        # print(success, plan)
                        if success:
                            return True, plan
                        else:
                            if time.time() > self.time_before_search + self.TIME_CUT:
                                self.default_plan["backtrack_count"] = self.backtrack_count
                                return True, self.default_plan

                            self.backtrack_count += 1
                            print("search failed given the intercity-transport and hotels, backtrack...")
                    # 都不满足，则从所有酒店中选
                    print("No Hotel satisfies constraint")
                    rnbc = 0 # room number bed count
                    ohbc = 0 # over hotel budget count
                    oobc = 0 # over overall budget count
                    
                    # 🔧 新增：预先统计有多少酒店因为 bed_number 不匹配
                    bed_number_mismatch_count = 0
                    for hotel_i in default_hotel:
                        room_type = self.memory["accommodations"].iloc[hotel_i]["numbed"]
                        if query_room_numbed != None and query_room_numbed != room_type:
                            bed_number_mismatch_count += 1
                    
                    # 🔧 新增：如果所有酒店都因为 bed_number 不匹配，则创建满足 bed_number 的备选列表
                    fallback_hotel_list = default_hotel
                    if bed_number_mismatch_count == len(default_hotel) and query_room_numbed != None:
                        print(f"[降级机制] 价格范围内没有满足 bed_number={query_room_numbed} 的酒店，筛选所有满足床位要求的酒店...")
                        # 从所有酒店中筛选满足 bed_number 的酒店
                        matching_bed_hotels = self.memory["accommodations"][
                            self.memory["accommodations"]["numbed"] == query_room_numbed
                        ].sort_values(by="price")
                        
                        if not matching_bed_hotels.empty:
                            fallback_hotel_list = matching_bed_hotels.index.tolist()
                            print(f"[降级机制] 找到 {len(fallback_hotel_list)} 家满足 bed_number={query_room_numbed} 的酒店，按价格排序")
                        else:
                            print(f"[降级机制] 警告：数据库中没有 bed_number={query_room_numbed} 的酒店")
                    
                    for hotel_i in fallback_hotel_list:
                        # 获取当前酒店信息
                        poi_plan["accommodation"] = self.memory["accommodations"].iloc[hotel_i]

                        # 获取酒店房间类型（床位数）
                        room_type = poi_plan["accommodation"]["numbed"]
                        self.search_nodes += 1

                        # 计算所需的房间数量
                        required_rooms = (int((query["people_number"] - 1) / room_type) + 1)

                        # 🔧 修改：如果使用了降级机制（fallback_hotel_list 已经按 bed_number 筛选），则跳过 bed_number 检查
                        using_fallback = (bed_number_mismatch_count == len(default_hotel) and query_room_numbed != None)
                        
                        # 检查查询中的房间类型是否与当前酒店匹配，不匹配则回溯
                        if not self.too_many_backtrack and not using_fallback:
                            if query_room_numbed != None and query_room_numbed != room_type:
                                self.backtrack_count += 1
                                rnbc += 1
                                print("bed_number not match, backtrack...")
                                continue

                        # 如果查询中指定了房间数量，则使用该数量
                        if query_room_number != None:
                            required_rooms = query_room_number

                        # 检查房间数量和类型是否满足人数要求
                        if query_room_number != None and query_room_numbed != None:
                            pass  # 如果同时指定了房间数量和类型，则直接通过
                        else:
                            if (
                                    room_type * required_rooms >= query["people_number"]
                            ) and (
                                    room_type * required_rooms < query["people_number"] + room_type
                            ):
                                pass  # 如果房间足够容纳人数且不过分多余，则通过
                            else:
                                if query_room_number != None and room_type == 2:
                                    pass   # 特殊情况，如果指定了房间数量且房间类型为2，则通过
                                else:
                                    if not self.too_many_backtrack:
                                        self.backtrack_count += 1
                                        # print("room_number * room_type not match, backtrack...")
                                        continue  # 不满足要求则回溯

                        # 所需的房间数量
                        self.required_rooms = required_rooms

                        # 🔧 修改：如果使用了降级机制，放宽预算检查（优先满足 bed_number 约束）
                        # 检查酒店的预算
                        if not self.too_many_backtrack and not using_fallback:
                            self.hotel_cost = poi_plan["accommodation"]["price"] * required_rooms * (query["days"] - 1)
                            if self.hotel_budget is not None and self.hotel_budget < self.hotel_cost:
                                self.backtrack_count += 1
                                ohbc += 1
                                #print("hotel budget not satisfied, backtrack...")
                                continue
                        else:
                            # 降级模式：仍然计算成本，但不强制预算约束
                            self.hotel_cost = poi_plan["accommodation"]["price"] * required_rooms * (query["days"] - 1)
                            if using_fallback:
                                print(f"[降级机制] 酒店价格: {poi_plan['accommodation']['price']:.2f}元/晚, 总成本: {self.hotel_cost:.2f}元 (忽略预算约束)")

                        # 检查当前总预算
                        if not self.too_many_backtrack and not using_fallback:
                            self.overall_cost = self.intercity_cost + self.hotel_cost
                            if self.overall_budget is not None and self.overall_budget < self.overall_cost:
                                self.backtrack_count += 1
                                oobc += 1
                                print("overall cost < intercity + hotel, backtrack...")
                                print(f"[早期预算检查-多日游] 总预算{self.overall_budget:.1f}元 < 城际{self.intercity_cost:.1f}+酒店{self.hotel_cost:.1f} = {self.overall_cost:.1f}元")
                                continue
                        else:
                            self.overall_cost = self.intercity_cost + self.hotel_cost

                        if self._violates_safe_lb([]):
                            self.backtrack_count += 1
                            continue

                        print("search: ...")
                        # 尝试通过 DFS 搜索 POI 计划
                        try:
                            success, plan = self.dfs_poi(
                                query,
                                poi_plan, # go、back、accommodation
                                plan=[],
                                current_time="",
                                current_position="",
                            )
                        except TimeOutError as e:
                            print("TimeOutError")
                            return False, {"error_info": "TimeOutError"}
                        # exit(0)


                        # print(success, plan)
                        if success:
                            return True, plan
                        else:
                            if time.time() > self.time_before_search + self.TIME_CUT:
                                self.default_plan["backtrack_count"] = self.backtrack_count
                                return True, self.default_plan

                            self.backtrack_count += 1
                            print("search failed given the intercity-transport and hotels, backtrack...")
                    # 放弃约束
                    if rnbc == len(default_hotel) or ohbc == len(default_hotel) or oobc == len(default_hotel):
                        for hotel_i in default_hotel:
                            # 获取当前酒店信息
                            poi_plan["accommodation"] = self.memory["accommodations"].iloc[hotel_i]

                            # 获取酒店房间类型（床位数）
                            room_type = poi_plan["accommodation"]["numbed"]
                            self.search_nodes += 1

                            # 计算所需的房间数量
                            required_rooms = (int((query["people_number"] - 1) / room_type) + 1)

                            if rnbc != len(default_hotel):
                                if query_room_numbed != None and query_room_numbed != room_type:
                                    self.backtrack_count += 1
                                    rnbc += 1
                                    print("bed_number not match, backtrack...")
                                    continue

                            # 如果查询中指定了房间数量，则使用该数量
                            if query_room_number != None:
                                required_rooms = query_room_number

                            # 检查房间数量和类型是否满足人数要求
                            if query_room_number != None and query_room_numbed != None:
                                pass  # 如果同时指定了房间数量和类型，则直接通过
                            else:
                                if (
                                        room_type * required_rooms >= query["people_number"]
                                ) and (
                                        room_type * required_rooms < query["people_number"] + room_type
                                ):
                                    pass  # 如果房间足够容纳人数且不过分多余，则通过
                                else:
                                    if query_room_number != None and room_type == 2:
                                        pass  # 特殊情况，如果指定了房间数量且房间类型为2，则通过
                                    else:
                                        self.backtrack_count += 1
                                        # print("room_number * room_type not match, backtrack...")
                                        continue  # 不满足要求则回溯

                            # 所需的房间数量
                            self.required_rooms = required_rooms

                            if ohbc != len(default_hotel):
                                # 检查酒店的预算
                                self.hotel_cost = poi_plan["accommodation"]["price"] * required_rooms * (query["days"] - 1)
                                if self.hotel_budget is not None and self.hotel_budget < self.hotel_cost:
                                    self.backtrack_count += 1
                                    ohbc += 1
                                    # print("hotel budget not satisfied, backtrack...")
                                    continue

                            if oobc != len(default_hotel):
                                # 检查当前总预算
                                self.overall_cost = self.intercity_cost + self.hotel_cost
                                if self.overall_budget is not None and self.overall_budget < self.overall_cost:
                                    self.backtrack_count += 1
                                    oobc += 1
                                    print("overall cost < intercity + hotel, backtrack...")
                                    print(f"[早期预算检查-默认酒店] 总预算{self.overall_budget:.1f}元 < 城际{self.intercity_cost:.1f}+酒店{self.hotel_cost:.1f} = {self.overall_cost:.1f}元")
                                    continue

                            if self._violates_safe_lb([]):
                                self.backtrack_count += 1
                                continue

                            print("search: ...")
                            # 尝试通过 DFS 搜索 POI 计划
                            try:
                                success, plan = self.dfs_poi(
                                    query,
                                    poi_plan,  # go、back、accommodation
                                    plan=[],
                                    current_time="",
                                    current_position="",
                                )
                            except TimeOutError as e:
                                print("TimeOutError")
                                return False, {"error_info": "TimeOutError"}
                            # exit(0)

                            # print(success, plan)
                            if success:
                                return True, plan
                            else:
                                if time.time() > self.time_before_search + self.TIME_CUT:
                                    self.default_plan["backtrack_count"] = self.backtrack_count
                                    return True, self.default_plan

                                self.backtrack_count += 1
                                print("search failed given the intercity-transport and hotels, backtrack...")

                else:  # 如果旅行天数只有 1 天，则不需要考虑酒店
                    self.hotel_cost = 0
                    # 检查返程交通的开始时间是否早于或等于去程交通的结束时间
                    if time_compare_if_earlier_equal(
                            poi_plan["back_transport"]["BeginTime"],
                            poi_plan["go_transport"]["EndTime"],
                    ):
                        self.backtrack_count += 1
                        print("back_transport BeginTime earlier than go_transport EndTime, backtrack...")
                        continue

                    # 计算城际交通的总成本（无酒店）
                    # 🔧 修改：如果使用强制最便宜组合策略，跳过预算检查
                    if forced_cheapest_transport:
                        # 计算实际成本（用于后续预算管理）
                        self.intercity_cost = (poi_plan["go_transport"]["Cost"] + poi_plan["back_transport"]["Cost"]) * query["people_number"]
                        print(f"   → [一日游-降级策略] 使用最便宜组合（实际成本{self.intercity_cost:.2f}元 > 预算{self.intercity_budget}元）")
                    elif not self.too_many_backtrack:
                        self.intercity_cost = (poi_plan["go_transport"]["Cost"] + poi_plan["back_transport"]["Cost"]) * query["people_number"]
                        if self.intercity_budget is not None and self.intercity_budget < self.intercity_cost:
                            self.backtrack_count += 1
                            print("[one-day-trip]intercity budget < cost, backtrack...")
                            continue

                    print("search: ...")
                    # 尝试通过 DFS 搜索 POI 计划
                    try:
                        success, plan = self.dfs_poi(
                            query,
                            poi_plan,
                            plan=[],
                            current_time="",
                            current_position="",
                        )
                    except TimeOutError as e:
                        print("TimeOutError")
                        return False, {"error_info": "TimeOutError"}

                    # print(success, plan)
                    if success:
                        return True, plan
                    else:
                        if time.time() > self.time_before_search + self.TIME_CUT:
                            self.default_plan["backtrack_count"] = self.backtrack_count
                            return True, self.default_plan

                        self.backtrack_count += 1
                        print("search failed given the intercity-transport and hotels, backtrack...")

        return False, {"error_info": "No solution found."}
