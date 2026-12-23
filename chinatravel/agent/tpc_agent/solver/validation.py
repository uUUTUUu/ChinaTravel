"""Stateful solver component; shares original solver state via facade."""
import time
import numpy as np
import re
from chinatravel.agent.tpc_agent.solver.utils import (
    time_compare_if_earlier_equal,
    calc_cost_from_itinerary_wo_intercity,
    add_time_delta,
    get_time_delta,
    TimeOutError,
    extract_user_constraints_by_DSL,
)
from chinatravel.symbol_verification.commonsense_constraint import (
    func_commonsense_constraints,
)
from chinatravel.symbol_verification.hard_constraint import (
    get_symbolic_concepts,
    evaluate_constraints,
    evaluate_constraints_py,
)
from copy import deepcopy

class ValidationMixin:
    def check_constraint(self, plan, constraints):
        # 初始化访问记录
        visited_attractions = set()
        visited_attraction_types = set()
        visited_restaurants = set()
        visited_restaurant_types = set()

        logic_fail = False
        backtrack = False

        overall_cost = 0
        attraction_cost = 0
        restaurant_cost = 0
        innercity_cost = 0
        for day_activities in plan:
            for activity in day_activities["activities"]:
                if activity["type"] in ["breakfast", "lunch", "dinner"]:
                    overall_cost += activity["cost"]
                    restaurant_cost += activity["cost"]
                elif activity["type"] == "attraction":
                    overall_cost += activity["cost"]
                    attraction_cost += activity["cost"]
                innercity_cost += sum(transport.get("cost", 0) for transport in activity.get("transports", []))
        self.overall_cost = overall_cost + innercity_cost + self.hotel_cost + self.intercity_cost
        # print(f"overall cost: {self.overall_cost}, attraction cost:{attraction_cost}, restaurant cost: {restaurant_cost}, innercity cost: {innercity_cost}")

        if self.attraction_budget is not None and self.attraction_budget < attraction_cost:
            self.backtrack_count += 1
            print("attraction budget exceeded, backtrack...")
            logic_fail = True
            backtrack = True
            self.all_satisfy_flag = False
        # [ABLATION] Only check explicit restaurant_budget here (never penalize backtrack_count on _estimated_restaurant_budget)
        if self.restaurant_budget is not None and self.restaurant_budget < restaurant_cost:
            self.backtrack_count += 1
            print(f"[预算超标] 餐厅预算{self.restaurant_budget:.1f}元，实际{restaurant_cost:.1f}元（超{restaurant_cost - self.restaurant_budget:.1f}元）")
            logic_fail = True
            backtrack = True
            self.all_satisfy_flag = False
        if self.innercity_budget is not None and self.innercity_budget < innercity_cost:
            self.backtrack_count += 1
            print("innercity budget exceeded, backtrack...")
            logic_fail = True
            backtrack = True
            self.all_satisfy_flag = False
        if self.overall_budget is not None and self.overall_budget < self.overall_cost:
            self.backtrack_count += 1
            print("overall budget exceeded, backtrack...")
            logic_fail = True
            backtrack = True
            self.all_satisfy_flag = False

        # 遍历活动，统计信息并处理 must_not 类约束 & only_free_attractions
        for day in plan:
            for act in day["activities"]:
                poi_name = act.get("position")
                poi_info = None

                if act.get("type") == "attraction":
                    match = self.memory["attractions"][self.memory["attractions"]["name"] == poi_name]
                    if not match.empty:
                        poi_info = match.iloc[0].to_dict()
                        visited_attractions.add(poi_info["name"])
                        visited_attraction_types.add(poi_info["type"])

                        # visit period validation: start <= req_start and end >= req_end
                        if "activities_visit_period_dict" in constraints:
                            req = constraints["activities_visit_period_dict"].get(poi_name)
                            if isinstance(req, (list, tuple)) and len(req) == 2:
                                req_start, req_end = req[0], req[1]
                                act_start = act.get("start_time", "")
                                act_end = act.get("end_time", "")
                                if act_start and act_end:
                                    if (not time_compare_if_earlier_equal(act_start, req_start)) or time_compare_if_earlier_equal(act_end, req_end):
                                        print("visit period violated")
                                        backtrack = True

                        # must_not_see_attraction
                        if "must_not_see_attraction" in constraints:
                            if poi_info["name"] in constraints["must_not_see_attraction"]:
                                print("visited must_not_see_attraction")
                                backtrack = True

                        # must_not_see_attraction_type
                        if "must_not_see_attraction_type" in constraints:
                            if poi_info["type"] in constraints["must_not_see_attraction_type"]:
                                print("visited must_not_see_attraction_type")
                                backtrack = True

                        # only_free_attractions
                        if "only_free_attractions" in constraints and poi_info.get("price", 0) > 0:
                            print("only_free_attractions but not free")
                            backtrack = True

                elif act.get("type") in {"lunch", "dinner"}:
                    match = self.memory["restaurants"][self.memory["restaurants"]["name"] == poi_name]
                    if not match.empty:
                        poi_info = match.iloc[0].to_dict()
                        visited_restaurants.add(poi_info["name"])
                        visited_restaurant_types.add(poi_info["cuisine"])

                        # 🔧 关键修复：餐厅也要验证时间段约束（visit_period）
                        # visit period validation: start <= req_start and end >= req_end
                        if "activities_visit_period_dict" in constraints:
                            req = constraints["activities_visit_period_dict"].get(poi_name)
                            if isinstance(req, (list, tuple)) and len(req) == 2:
                                req_start, req_end = req[0], req[1]
                                act_start = act.get("start_time", "")
                                act_end = act.get("end_time", "")
                                if act_start and act_end:
                                    # 验证：start <= req_start（开始不能太晚）and end >= req_end（结束不能太早）
                                    if (not time_compare_if_earlier_equal(act_start, req_start)) or (not time_compare_if_earlier_equal(req_end, act_end)):
                                        print(f"[验证失败] 餐厅{poi_name}时间段违规: 实际{act_start}-{act_end}, 要求覆盖{req_start}-{req_end}")
                                        backtrack = True

                        # must_not_visit_restaurant
                        if "must_not_visit_restaurant" in constraints:
                            if poi_info["name"] in constraints["must_not_visit_restaurant"]:
                                print("visited must_not_visit_restaurant")
                                backtrack = True

                        # must_not_visit_restaurant_type
                        if "must_not_visit_restaurant_type" in constraints:
                            if poi_info["cuisine"] in constraints["must_not_visit_restaurant_type"]:
                                print("visited must_not_visit_restaurant_type")
                                backtrack = True

        # 遍历 must 类要求，统计是否满足
        # 注意：这些不满足不立即回溯，而是给机会后续补上
        if "must_see_attraction" in constraints:
            required = set(constraints["must_see_attraction"])
            if not required.issubset(visited_attractions):
                logic_fail = True

        if "must_see_attraction_type" in constraints:
            required = set(constraints["must_see_attraction_type"])
            if not required.issubset(visited_attraction_types):
                logic_fail = True

        if "must_visit_restaurant" in constraints:
            required = set(constraints["must_visit_restaurant"])
            if not required.issubset(visited_restaurants):
                logic_fail = True

        if "must_visit_restaurant_type" in constraints:
            required = set(constraints["must_visit_restaurant_type"])
            if not required.issubset(visited_restaurant_types):
                logic_fail = True

        # 🔧 修复：must_innercity_transport 语义是"至少使用一次"，而非"只能使用"
        if "must_innercity_transport" in constraints:
            required_modes = set(constraints["must_innercity_transport"])
            used_modes = set()
            
            # 统计行程中实际使用的市内交通方式
            for day in plan:
                for activity in day.get("activities", []):
                    for transport in activity.get("transports", []):
                        mode = transport.get("mode")
                        if mode:
                            used_modes.add(mode)
            
            # 检查是否至少使用了所有要求的交通方式
            if not required_modes.issubset(used_modes):
                missing = required_modes - used_modes
                print(f"must_innercity_transport not satisfied: required {required_modes}, but only used {used_modes}, missing {missing}")
                logic_fail = True

        # 🔧 修复：must_not_innercity_transport 表示禁止使用的交通方式，一次都不能出现
        if "must_not_innercity_transport" in constraints:
            forbidden_modes = set(constraints["must_not_innercity_transport"])
            used_modes = set()
            
            # 统计行程中实际使用的市内交通方式
            for day in plan:
                for activity in day.get("activities", []):
                    for transport in activity.get("transports", []):
                        mode = transport.get("mode")
                        if mode:
                            used_modes.add(mode)
            
            # 检查是否使用了禁止的交通方式（一次都不能出现）
            forbidden_used = forbidden_modes & used_modes
            if forbidden_used:
                print(f"must_not_innercity_transport violated: forbidden {forbidden_modes}, but used {forbidden_used}")
                logic_fail = True

        # 顺序约束检查（适用于景点与餐厅）
        if constraints.get("attraction_visit_order"):
            ordered_names = [n for n in constraints["attraction_visit_order"] if isinstance(n, str) and n.strip()]
            if len(ordered_names) >= 2:
                # 收集计划中相关 POI 的首次出现 (day_idx, start_time, end_time)
                first_occurrence = {}
                for day_idx, day_plan in enumerate(plan):
                    for activity in day_plan.get("activities", []):
                        act_type = activity.get("type")
                        if act_type not in {"attraction", "lunch", "dinner"}:
                            continue
                        name = activity.get("position")
                        if name in ordered_names and name not in first_occurrence:
                            first_occurrence[name] = (
                                day_idx,
                                activity.get("start_time", "00:00"),
                                activity.get("end_time", "00:00"),
                            )

                # 若尚未全部出现，则标记为逻辑未满足，但不强制回溯（留给后续补齐）
                if not set(ordered_names).issubset(set(first_occurrence.keys())):
                    logic_fail = True
                else:
                    # 成对检查顺序：后者要么在同日且 start_B >= end_A，要么在更晚的一天
                    for i in range(len(ordered_names) - 1):
                        a, b = ordered_names[i], ordered_names[i + 1]
                        day_a, start_a, end_a = first_occurrence[a]
                        day_b, start_b, end_b = first_occurrence[b]
                        if day_b < day_a:
                            backtrack = True
                            print(f"order violated: {b} occurs before {a} (day {day_b+1} < day {day_a+1})")
                            break
                        if day_b == day_a and not time_compare_if_earlier_equal(end_a, start_b):
                            backtrack = True
                            print(f"order violated: {b} starts before {a} ends on day {day_b+1} ({start_b} < {end_a})")
                            break

        return (not backtrack) and (not logic_fail), backtrack

    def check_requirement(self, plan):
        if self.all_satisfy:
            # 情况1：必须全部满足
            for constraints in self.requirement_list:
                ok, backtrack = self.check_constraint(plan, constraints)
                if backtrack:
                    return False, True  # 立即回溯
                if not ok:
                    return False, False  # 不满足但不强制回溯
            return True, False
        else:
            # 情况2：满足任一要求即可
            for constraints in self.requirement_list:
                ok, backtrack = self.check_constraint(plan, constraints)
                if backtrack:
                    return False, True
                if ok:
                    return True, False  # 有一组满足即可
            return False, False  # 所有组都不满足

    def check_budgets(self, plan):
        costs = self._get_plan_costs(plan)
        attraction_cost = costs["attraction"]
        restaurant_cost = costs["restaurant"]
        innercity_cost = costs["innercity"]
        actual_hotel_cost = costs["hotel"]
        actual_intercity_cost = costs["intercity"]
        self.overall_cost = attraction_cost + restaurant_cost + innercity_cost + actual_hotel_cost + actual_intercity_cost

        # [ABLATION] Check EVERY merged_budget_pool (deduplicated types)
        if self.merged_budget_pool is not None and isinstance(self.merged_budget_pool, list):
            type_cost_map = {
                "attraction": attraction_cost,
                "restaurant": restaurant_cost,
                "hotel": actual_hotel_cost,
                "innercity": innercity_cost,
                "intercity": actual_intercity_cost,
            }
            for pool_idx, pool in enumerate(self.merged_budget_pool):
                pool_types = list(dict.fromkeys(pool.get("types", [])))
                pool_total = pool.get("total", None)
                pool_description = pool.get("description", f"合并预算池{pool_idx+1}")
                if pool_total is None:
                    continue
                merged_cost = sum(type_cost_map[bt] for bt in pool_types if bt in type_cost_map)
                if merged_cost > pool_total + 1e-6:
                    self.backtrack_count += 1
                    print(f"[预算超标-合并预算] {pool_description}: {merged_cost:.1f}元 > 预算{pool_total:.1f}元")
                    return True

        # [ABLATION] Check EVERY explicit sub-budget independently (NEVER skipped by types_covered_by_pool!)
        if self.attraction_budget is not None and attraction_cost > self.attraction_budget + 1e-6:
            self.backtrack_count += 1
            return True
        if self.restaurant_budget is not None and restaurant_cost > self.restaurant_budget + 1e-6:
            self.backtrack_count += 1
            return True
        if self.hotel_budget is not None and actual_hotel_cost > self.hotel_budget + 1e-6:
            self.backtrack_count += 1
            return True
        if self.hotel_price_per_room_night_max is not None:
            for d in plan:
                for a in d.get("activities", []):
                    if a.get("type") == "accommodation" and float(a.get("price", 0) or 0) > self.hotel_price_per_room_night_max + 1e-6:
                        self.backtrack_count += 1
                        return True
        if self.innercity_budget is not None and innercity_cost > self.innercity_budget + 1e-6:
            self.backtrack_count += 1
            return True
        if self.intercity_budget is not None and actual_intercity_cost > self.intercity_budget + 1e-6:
            self.backtrack_count += 1
            return True
        if self.overall_budget is not None and self.overall_cost > self.overall_budget + 1e-6:
            self.backtrack_count += 1
            return True
        return False

    def constraints_validation(self, query, plan, poi_plan):

        backtrack = False
        logic_fail = False

        self.constraints_validation_count += 1

        res_plan = {
            "people_number": query["people_number"],
            "start_city": query["start_city"],
            "target_city": query["target_city"],
            "itinerary": plan,
        }
        print("validate the plan [for query {}]: ".format(query["uid"]))
        print(res_plan)

        self.least_plan_schema = deepcopy(res_plan)

        bool_result = func_commonsense_constraints(query, res_plan, verbose=True)

        # if not bool_result:
        #     exit(0)

        if bool_result:
            self.commonsense_pass_count += 1

        try:
            extracted_vars = get_symbolic_concepts(query, res_plan, need_ood=False)

        except:
            extracted_vars = None

        print(extracted_vars)

        # 【修复】处理 hard_logic_py
        hard_logic_py = query.get("hard_logic_py", [])
        
        # 调试信息
        print(f"[验证] hard_logic_py 存在: {hard_logic_py is not None}, 类型: {type(hard_logic_py)}, 长度: {len(hard_logic_py) if isinstance(hard_logic_py, (list, tuple)) else 'N/A'}")
        
        # 检查是否有有效的 DSL 约束
        has_valid_dsl = (
            hard_logic_py is not None and 
            isinstance(hard_logic_py, (list, tuple)) and 
            len(hard_logic_py) > 0 and
            any(isinstance(item, str) and len(item.strip()) > 0 for item in hard_logic_py)
        )
        
        if has_valid_dsl:
            print(f"[验证] 检测到 {len(hard_logic_py)} 条 DSL 约束，开始验证...")
            if len(hard_logic_py) > 0:
                print(f"[验证] 第一条约束预览: {str(hard_logic_py[0])[:100]}...")
            # 有DSL约束，进行逻辑验证
            logical_result = evaluate_constraints_py(hard_logic_py, res_plan, verbose=True)
            print(logical_result)

            logical_pass = True
            for idx, item in enumerate(logical_result):
                logical_pass = logical_pass and item

                if item:
                    print(hard_logic_py[idx], "passed!")
                else:
                    print(hard_logic_py[idx], "failed...")
            
            if bool_result and np.sum(logical_result) > self.least_plan_logical_pass:
                self.least_plan_comm = deepcopy(res_plan)
                self.least_plan_logical_pass = np.sum(logical_result)
            
            if logical_pass:
                self.logical_pass_count += 1

            bool_result = bool_result and logical_pass
        else:
            # 没有DSL约束（正式比赛模式），跳过逻辑验证
            print("[Info] No hard_logic_py constraints, skipping logic validation (competition mode)")
            logical_pass = True
            # 在没有DSL的情况下，常识约束通过即认为成功
            if bool_result:
                self.least_plan_comm = deepcopy(res_plan)
                self.logical_pass_count += 1

        if bool_result:
            print("\n Pass! \n")
            self.all_constraints_pass += 1

            if self.least_plan_logic is None:
                self.least_plan_logic = res_plan
        else:
            print("\n Failed \n")

        # plan = res_plan

        # print(result)
        # exit(0)

        if bool_result:
            res_plan["search_time_sec"] = time.time() - self.time_before_search
            res_plan["llm_inference_time_sec"] = self.llm_inference_time_count
            return True, res_plan
        else:
            return False, res_plan

    def extract_user_constraints_by_DSL(self, query):
        import re

        # 统一转成字符串，防止 None 或非字符串类型
        dsl = query.get("hard_logic_py", "")
        if isinstance(dsl, (list, tuple)):
            dsl = "\n".join(str(item) for item in dsl)
        elif not isinstance(dsl, str):
            dsl = str(dsl) if dsl is not None else ""

        def extract_list(s):
            return re.findall(r"[\"']([^\"']+)[\"']", s) or [s.strip()]

        def parse_single_dsl(dsl_str, query):
            """对单条 DSL 进行匹配"""
            res = {}

            # all_satisfy
            res["all_satisfy"] = False if re.search(
                r"result_list\s*=\s*\[\]\s*.*\s*result\s*=\s*False\s*.*\s*result\s*=\s*result\s*or\s*r",
                dsl_str,
                flags=re.S
            ) else True

            # attractions
            patterns = {
                "must_see_attraction": r'result\s*=\s*\(\{([^}]*)\}(?:&|<=)attraction_name_set',
                "must_see_attraction_type": r'result\s*=\s*\(\{([^}]*)\}(?:&|<=)attraction_type_set',
                "must_not_see_attraction": r'result\s*=\s*not\s*\(\{([^}]*)\}(?:&|<=)attraction_name_set',
                "must_not_see_attraction_type": r'result\s*=\s*not\s*\(\{([^}]*)\}(?:&|<=)attraction_type_set'
            }
            for key, pat in patterns.items():
                m = re.search(pat, dsl_str)
                res[key] = extract_list(m.group(1)) if m else None

            # only_free_attractions
            m = re.search(
                r"attraction_cost\s*\+=\s*activity_cost\(activity\).*?attraction_cost\s*<=\s*0",
                dsl_str, flags=re.S
            )
            if m:
                res["only_free_attractions"] = True
            else:
                res.pop("only_free_attractions", None)  # 如果不存在不会报错

            # activities time
            matches = re.findall(
                r"if\s+activity_position\(activity\)\s*==\s*'([^']+)'.*?activity_time\(activity\)\s*>=\s*([0-9]+)",
                dsl_str, flags=re.S
            )
            res["activities_stay_time_dict"] = {name: int(time) for name, time in matches} if matches else None

            matches = re.findall(
                r"if\s+activity_position\(activity\)\s*==\s*'([^']+)'.*?activity_start_time\(activity\)\s*<=\s*'([^']+)'",
                dsl_str, flags=re.S
            )
            res["activities_arrive_time_dict"] = {name: ["early", t] for name, t in matches} if matches else None

            matches = re.findall(
                r"if\s+activity_position\(activity\)\s*==\s*'([^']+)'.*?activity_end_time\(activity\)\s*>=\s*'([^']+)'",
                dsl_str, flags=re.S
            )
            res["activities_leave_time_dict"] = {name: ["late", t] for name, t in matches} if matches else None

            # restaurant
            patterns = {
                "must_visit_restaurant": r'result\s*=\s*\(\{([^}]*)\}(?:&|<=)restaurant_name_set',
                "must_visit_restaurant_type": r'result\s*=\s*\(\{([^}]*)\}(?:&|<=)restaurant_type_set',
                "must_not_visit_restaurant": r'result\s*=\s*not\s*\(\{([^}]*)\}(?:&|<=)restaurant_name_set',
                "must_not_visit_restaurant_type": r'result\s*=\s*not\s*\(\{([^}]*)\}(?:&|<=)restaurant_type_set'
            }
            for key, pat in patterns.items():
                m = re.search(pat, dsl_str)
                res[key] = extract_list(m.group(1)) if m else None

            # hotel
            patterns = {
                "must_live_hotel": r'result\s*=\s*\(\{([^}]*)\}(?:&|<=)accommodation_name_set',
                "must_not_live_hotel": r'result\s*=\s*not\s*\(\{([^}]*)\}(?:&|<=)accommodation_name_set',
                "must_live_hotel_feature": r'result\s*=\s*\(\{([^}]*)\}(?:&|<=)accommodation_type_set'
            }
            for key, pat in patterns.items():
                m = re.search(pat, dsl_str)
                res[key] = extract_list(m.group(1)) if m else None

            m = re.search(
                r"poi_distance\(target_city\(plan\)\s*,\s*'([^']+)'\s*,\s*accommodation_position\)\s*<=\s*([0-9\.]+)",
                dsl_str)
            res["must_live_hotel_location_limit"] = [{m.group(1): float(m.group(2))}] if m else None

            m = re.search(r"room_type\(activity\)\s*!=\s*([0-9]+)", dsl_str)
            res["bed_number"] = int(m.group(1)) if m else None

            m = re.search(r"room_count\(activity\)\s*!=\s*([0-9]+)", dsl_str)
            res["room_number"] = int(m.group(1)) if m else None

            # innercity transport
            res["must_innercity_transport"] = None
            if res["must_innercity_transport"] is None:
                m = re.search(r'result=\(\s*\{(.*?)\}\s*&\s*inner_city_transportation_set', dsl_str)
                res["must_innercity_transport"] = extract_list(m.group(1)) if m else None
            if res["must_innercity_transport"] is None:
                m = re.search(r"result=\(innercity_transport_set<=\s*\{([^}]*)\}\s*\)", dsl_str)
                res["must_innercity_transport"] = extract_list(m.group(1)) if m else None
            if res["must_innercity_transport"] is None:
                m = re.search(r"result=\(\s*\{([^}]*)\}\s*<=innercity_transport_set\)", dsl_str)
                res["must_innercity_transport"] = extract_list(m.group(1)) if m else None

            m = re.search(r'result\s*=\s*not\s*\(\s*\{(.*?)\}\s*&\s*inner_city_transportation_set', dsl_str)
            res["must_not_innercity_transport"] = extract_list(m.group(1)) if m else None

            # transport rules by distance
            m = re.search(
                r"innercity_transport_type\(activity_transports\(activity\)\)\s*!=\s*'([^']+)'.*?innercity_transport_distance\(activity_transports\(activity\)\)\s*>\s*([0-9\.]+)",
                dsl_str, flags=re.S)
            res["transport_rules_by_distance"] = [{"min_distance": float(m.group(2)), "max_distance": None,
                                                   "transport_type": [m.group(1)]}] if m else None

            # intercity transport
            m = re.search(r'allactivities\(plan\)\[0\]\[\'type\'\]\s*==\s*["\']([^"\']+)["\']', dsl_str)
            res["must_depart_transport"] = extract_list(m.group(1)) if m else None
            m = re.search(r'allactivities\(plan\)\[0\]\[\'type\'\]\s*!=\s*["\']([^"\']+)["\']', dsl_str)
            res["must_not_depart_transport"] = extract_list(m.group(1)) if m else None
            m = re.search(r'allactivities\(plan\)\[-1\]\[\'type\'\]\s*==\s*["\']([^"\']+)["\']', dsl_str)
            res["must_return_transport"] = extract_list(m.group(1)) if m else None
            m = re.search(r'allactivities\(plan\)\[-1\]\[\'type\'\]\s*!=\s*["\']([^"\']+)["\']', dsl_str)
            res["must_not_return_transport"] = extract_list(m.group(1)) if m else None

            if res["must_depart_transport"] is None and res["must_not_depart_transport"] is None and res[
                "must_return_transport"] is None and res["must_not_return_transport"] is None:
                m = re.search(r'result=\(\{([^}]*)\}==intercity_transport_set\)', dsl_str)
                res["intercity transport"] = extract_list(m.group(1)) if m else None
                if res.get("intercity transport"):
                    res["must_depart_transport"] = res["intercity transport"]
                    res["must_return_transport"] = res["intercity transport"]

            # budget
            budget_patterns = {
                "attraction_budget": r"attraction_cost\s*<=\s*([0-9]+)",
                "restaurant_budget": r"restaurant_cost\s*<=\s*([0-9]+)",
                "hotel_budget": r"accommodation_cost\s*<=\s*([0-9]+)",
                "innercity_budget": r"inner_city_transportation_cost\s*<=\s*([0-9]+)",
                "intercity_budget": r"inter_city_transportation_cost\s*<=\s*([0-9]+)",
                "overall_budget": r"total_cost\s*<=\s*([0-9]+)"
            }
            for key, pat in budget_patterns.items():
                m = re.search(pat, dsl_str)
                res[key] = float(m.group(1)) if m else None

            m = re.search(r"result=\(hotel_cost/people_count\(plan\)/\(day_count\(plan\)-1\)<=([0-9\.]+)\)", dsl_str)
            hb = float(m.group(1)) if m else None
            if hb != None:
                res["hotel_budget"] = query["days"] * query["people_number"] * hb

            m = re.search(r"result=\(food_cost/food_count/people_count\(plan\)<=([0-9\.]+)\)", dsl_str)
            res["restaurant_budget_per_meal"] = float(m.group(1)) if m else None

            # 🔧 修复：检查memory是否已初始化（避免从TPCAgent调用时未初始化）
            attr_info = None
            res_info = None
            try:
                if hasattr(self, 'memory') and isinstance(self.memory, dict):
                    attr_info = self.memory.get("attractions")
                    res_info = self.memory.get("restaurants")
            except Exception:
                pass

            # 确保 must_see_attraction / must_visit_restaurant 存在且是列表
            res.setdefault("must_see_attraction", [])
            res.setdefault("must_visit_restaurant", [])

            # 需要处理的三个 key
            dict_keys = [
                "activities_stay_time_dict",
                "activities_arrive_time_dict",
                "activities_leave_time_dict"
            ]

            # 初始化 must_see_attraction / must_visit_restaurant
            if not isinstance(res.get("must_see_attraction"), list):
                res["must_see_attraction"] = []
            if not isinstance(res.get("must_visit_restaurant"), list):
                res["must_visit_restaurant"] = []

            # 🔧 只在memory可用时才执行POI名称添加
            if attr_info is not None and res_info is not None:
                for key in dict_keys:
                    if res.get(key) is not None:
                        for name in res[key].keys():  # 直接遍历字典的 key
                            if name in attr_info["name"].values:
                                if name not in res["must_see_attraction"]:
                                    res["must_see_attraction"].append(name)
                            elif name in res_info["name"].values:
                                if name not in res["must_visit_restaurant"]:
                                    res["must_visit_restaurant"].append(name)

            res_filtered = {k: v for k, v in res.items() if v is not None}

            return res_filtered

        # 先解析完整 DSL
        results_main = parse_single_dsl(dsl, query)

        # 如果 all_satisfy=False，则分割 DSL
        results_list = []
        if not results_main["all_satisfy"]:
            sub_dsls = [s.strip() for s in dsl.split("result_list.append(result)") if s.strip()]
            for sub_dsl in sub_dsls:
                results_list.append(parse_single_dsl(sub_dsl, query))
        else:
            results_list = [results_main]

        return results_main, results_list
