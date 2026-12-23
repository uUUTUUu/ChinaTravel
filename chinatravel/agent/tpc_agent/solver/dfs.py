"""Stateful solver component; shares original solver state via facade."""
import time
import pandas as pd
from chinatravel.agent.tpc_agent.solver.utils import (
    time_compare_if_earlier_equal,
    calc_cost_from_itinerary_wo_intercity,
    add_time_delta,
    get_time_delta,
    TimeOutError,
    extract_user_constraints_by_DSL,
)

class DFSMixin:
    def _has_unfinished_must_visit(self, plan):
        """
        检查是否有未完成的必访约束（景点/餐厅）
        
        返回：True表示还有未完成的必访
        """
        # 提取plan中已访问的POI
        visited_attractions = set()
        visited_restaurants = set()
        visited_attr_types = set()
        visited_rest_types = set()
        
        if isinstance(plan, list):
            for day_plan in plan:
                if isinstance(day_plan, dict) and "activities" in day_plan:
                    for act in day_plan["activities"]:
                        if not isinstance(act, dict):
                            continue
                        
                        poi_name = act.get("position", "")
                        act_type = act.get("type", "")
                        
                        # 收集已访问的景点
                        if act_type == "attraction":
                            visited_attractions.add(poi_name)
                        # 收集已访问的餐厅
                        elif act_type in ["lunch", "dinner", "restaurant"]:
                            visited_restaurants.add(poi_name)
        
        # 检查必访景点
        if self.must_see_attraction:
            for must_attr in self.must_see_attraction:
                if must_attr not in visited_attractions:
                    print(f"[约束检查] 未完成必访景点: {must_attr}")
                    return True
        
        # 检查必访餐厅
        if self.must_visit_restaurant:
            for must_rest in self.must_visit_restaurant:
                if must_rest not in visited_restaurants:
                    print(f"[约束检查] 未完成必访餐厅: {must_rest}")
                    return True
        
        # 检查必访景点类型
        if self.must_see_attraction_type:
            # 收集已访问景点的类型
            for day_plan in plan:
                if isinstance(day_plan, dict) and "activities" in day_plan:
                    for act in day_plan["activities"]:
                        if act.get("type") == "attraction":
                            # 需要从数据库查询景点类型
                            poi_name = act.get("position", "")
                            try:
                                attractions_df = self.memory.get("attractions")
                                if attractions_df is not None and not attractions_df.empty:
                                    attr_row = attractions_df[attractions_df["name"] == poi_name]
                                    if not attr_row.empty:
                                        attr_type = attr_row.iloc[0].get("type", "")
                                        if attr_type:
                                            visited_attr_types.add(attr_type)
                            except Exception:
                                pass
            
            for must_type in self.must_see_attraction_type:
                if must_type not in visited_attr_types:
                    print(f"[约束检查] 未完成必访景点类型: {must_type}")
                    return True
        
        # 检查必访餐厅类型
        if self.must_visit_restaurant_type:
            # 收集已访问餐厅的类型
            for day_plan in plan:
                if isinstance(day_plan, dict) and "activities" in day_plan:
                    for act in day_plan["activities"]:
                        if act.get("type") in ["lunch", "dinner", "restaurant"]:
                            poi_name = act.get("position", "")
                            try:
                                restaurants_df = self.memory.get("restaurants")
                                if restaurants_df is not None and not restaurants_df.empty:
                                    rest_row = restaurants_df[restaurants_df["name"] == poi_name]
                                    if not rest_row.empty:
                                        cuisine = rest_row.iloc[0].get("cuisine", "")
                                        if cuisine:
                                            visited_rest_types.add(cuisine)
                            except Exception:
                                pass
            
            for must_cuisine in self.must_visit_restaurant_type:
                if must_cuisine not in visited_rest_types:
                    print(f"[约束检查] 未完成必访餐厅类型: {must_cuisine}")
                    return True
        
        # 所有必访都已完成
        return False

    def _can_catch_return_after_poi(self, query, current_time, current_position, poi_name, poi_position, return_transport):
        """
        🆕 预判机制：判断添加该POI后能否赶上返程交通
        
        参数:
            query: 查询信息
            current_time: 当前时间 (HH:MM格式)
            current_position: 当前位置
            poi_name: 景点名称
            poi_position: 景点位置（坐标或名称）
            return_transport: 返程交通信息
            
        返回:
            bool: True表示可以赶上，False表示赶不上
        """
        try:
            return_time = return_transport["BeginTime"]
            return_station = return_transport["From"]
            
            # 1. 估算从当前位置到景点的交通时间（分钟）
            # 使用快速估算：距离 / 平均速度
            try:
                dist_to_poi = self.calculate_distance(query, current_position, poi_name) or 0
                # 估算：出租车平均30km/h，地铁平均40km/h，步行5km/h
                # 保守估计：使用较慢的速度（25km/h）
                travel_to_poi_minutes = max(int(dist_to_poi / 25.0 * 60), 5)  # 至少5分钟
            except Exception:
                travel_to_poi_minutes = 20  # 默认20分钟
            
            # 2. 景点游览时间（固定90分钟）
            visit_time_minutes = 90
            
            # 3. 估算从景点到返程站点的交通时间
            try:
                dist_to_station = self.calculate_distance(query, poi_name, return_station) or 0
                # 同样使用保守估计
                travel_to_station_minutes = max(int(dist_to_station / 25.0 * 60), 10)  # 至少10分钟
            except Exception:
                travel_to_station_minutes = 60  # 默认60分钟
            
            # 4. 计算总时间
            total_minutes = travel_to_poi_minutes + visit_time_minutes + travel_to_station_minutes
            
            # 5. 计算预计到达返程站点的时间
            current_minutes = int(current_time.split(":")[0]) * 60 + int(current_time.split(":")[1])
            arrive_station_minutes = current_minutes + total_minutes
            
            # 6. 转换为时间字符串
            arrive_station_hour = arrive_station_minutes // 60
            arrive_station_min = arrive_station_minutes % 60
            if arrive_station_hour >= 24:
                arrive_station_hour = arrive_station_hour % 24
            arrive_station_time = f"{arrive_station_hour:02d}:{arrive_station_min:02d}"
            
            # 7. 判断能否赶上
            can_catch = time_compare_if_earlier_equal(arrive_station_time, return_time)
            
            return can_catch
            
        except Exception as e:
            # 预判失败时，保守处理：返回True（允许尝试）
            uid = self.query.get("uid", query.get("uid", ""))
            prefix = f"[UID {uid}] " if uid != "" else ""
            print(prefix + f"[预判] 预判失败({e})，保守处理：允许尝试")
            return True

    def dfs_poi(self, query, poi_plan, plan, current_time, current_position, current_day=0):
        uid = self.query.get("uid", query.get("uid", ""))
        prefix = f"[UID {uid}] " if uid != "" else ""
        print(prefix + "----------------------------------calling dfs_poi-----------------------------------------")
        # print(f"plan: {plan}")
        print(prefix + f"current_day: {current_day}")
        print(prefix + f"current_time: {current_time}")
        print(prefix + f"current_position: {current_position}")

        print(self.backtrack_count)
        # if self.backtrack_count > 5800 or time.time() - self.time_before_search + 20 > self.TIME_CUT + self.llm_inference_time_count:
        #     self.too_many_backtrack = True
        if time.time() - self.time_before_search + 20 > self.TIME_CUT + self.llm_inference_time_count:
            self.too_many_backtrack = True

        # 【修复】提前满足检查：只在回溯过多或接近超时时启用
        # 原逻辑：一旦满足约束就停止添加景点 → 导致后续天数空白
        # 新逻辑：只有在搜索困难时才提前满足
        if not self.all_satisfy_flag and self.too_many_backtrack:
            # 只有在回溯过多时才检查是否可以提前结束
            ok, backtrack = self.check_requirement(plan)
            if ok:
                self.all_satisfy_flag = True
                print("[优化] 约束已满足，但继续搜索以丰富行程...")
            if backtrack:
                self.backtrack_count += 1
                print("requirements can not be satisfied, backtrack...")
                return False, plan

        self.search_nodes += 1
        # 检查是否超时
        # 保护：超大回溯时提前返回默认方案，避免爆量尝试
        if self.backtrack_count > 3200:
            self.stop_search = True
        if self.stop_search:
            self.default_plan["backtrack_count"] = self.backtrack_count
            # 输出当前已构建的行程，避免空行程
            if isinstance(plan, list) and len(plan) > 0:
                self.default_plan["itinerary"] = plan
            return True, self.default_plan
        if time.time() - self.time_before_search > self.TIME_CUT + self.llm_inference_time_count:
            self.stop_search = True
            self.default_plan["backtrack_count"] = self.backtrack_count
            if isinstance(plan, list) and len(plan) > 0:
                self.default_plan["itinerary"] = plan
            return True, self.default_plan

        # 检查当前时间是否太晚，无法前往酒店或返程交通
        print(prefix + "check if too late")
        if not self.too_many_backtrack:
            if self.check_if_too_late(query, current_day, current_time, current_position, poi_plan,
                                       self.must_see_attraction, self.attraction_names_visiting):
                self.backtrack_count += 1
                print("The current time is too late to go hotel or back-transport, backtrack...")
                return False, plan

        # 处理第一天的去程城际交通
        if current_day == 0 and current_time == "":
            plan = [{"day": current_day + 1, "activities": []}]  # 初始化第一天的活动列表
            # 添加去程城际交通活动
            plan[current_day]["activities"] = self.add_intercity_transport(
                plan[current_day]["activities"],
                poi_plan["go_transport"],
                innercity_transports=[],
                tickets=self.query["people_number"],
            )

            print(plan)

            # 🔧 修复：根据Duration计算跨天，正确更新到达日期和时刻
            start_time = poi_plan["go_transport"]["BeginTime"]
            duration_hours = poi_plan["go_transport"]["Duration"]
            days_passed, calculated_time = self.calculate_arrival_day_and_time(start_time, duration_hours)
            
            new_time = calculated_time  # ✅ 使用计算出的准确到达时刻
            new_position = poi_plan["go_transport"]["To"]  # 更新当前位置为目的地（车站）
            new_day = current_day + days_passed  # ✅ 更新到达日期（考虑跨天）
            
            # 调试信息：输出时间计算结果
            print(f"{prefix}[去程交通时间计算] {start_time} + {duration_hours:.2f}小时 = 第{new_day}天 {new_time}")
            if days_passed > 0:
                print(f"{prefix}[跨天提醒] 去程交通跨越了{days_passed}天")

            # 递归调用 dfs_poi 进行后续规划（✅ 传入正确的到达日期）
            success, plan = self.dfs_poi(query, poi_plan, plan, new_time, new_position, new_day)

            if success:
                return True, plan
            else:
                self.backtrack_count += 1
                print("No solution for the given Go Transport, backtrack...")
                return False, plan

        # breakfast
        if (current_time == "00:00" and current_day != query["days"] - 1) or (current_time == "00:00" and current_day == query["days"] - 1 and time_compare_if_earlier_equal("11:30", poi_plan["back_transport"]["BeginTime"])):
            if len(plan) < current_day + 1:
                plan.append({"day": current_day + 1, "activities": []})  # 如果是新的一天，添加新的活动列表

            self.search_nodes += 1
            # 选择并添加早餐活动
            plan = self.select_and_add_breakfast(plan, poi_plan, current_day, current_time, current_position, [])

            new_time = plan[current_day]["activities"][-1]["end_time"]  # 更新当前时间为早餐结束时间
            new_position = current_position  # 位置不变

            # 递归调用 dfs_poi 进行后续规划
            success, plan = self.dfs_poi(
                query, poi_plan, plan, new_time, new_position, current_day
            )
            if success:
                return True, plan

            plan[current_day]["activities"].pop()  # 如果后续规划失败，移除早餐活动，进行回溯

            candidates_type = []
            if current_day == query["days"] - 1 and current_time != "":  # 如果是最后一天，考虑返程交通
                candidates_type.append("back-intercity-transport")
            else:
                self.backtrack_count += 1
                print("No solution for the given Breakfast, backtrack...")
                return False, plan
        elif current_time == "00:00" and current_day == query["days"] - 1 and time_compare_if_earlier_equal(poi_plan["back_transport"]["BeginTime"], "11:30"):
            # 🔧 关键修复：即使是早班返程，也必须先检查必访约束是否完成
            has_unfinished_must = self._has_unfinished_must_visit(plan)
            
            if has_unfinished_must:
                # 还有未完成的必访，继续添加早餐并游玩
                uid = self.query.get("uid", query.get("uid", ""))
                prefix = f"[UID {uid}] " if uid != "" else ""
                print(prefix + "[约束检查] 最后一天早班返程，但还有未完成的必访，继续游玩")
                # 走正常的早餐流程
                if len(plan) < current_day + 1:
                    plan.append({"day": current_day + 1, "activities": []})
                
                plan = self.select_and_add_breakfast(plan, poi_plan, current_day, current_time, current_position, [])
                new_time = plan[current_day]["activities"][-1]["end_time"]
                new_position = current_position
                
                success, plan = self.dfs_poi(query, poi_plan, plan, new_time, new_position, current_day)
                if success:
                    return True, plan
                
                plan[current_day]["activities"].pop()
                self.backtrack_count += 1
                return False, plan
            else:
                # 必访已完成。
                # 若早餐(默认至07:00)后依然能按时到达返程车站，则先安排早餐再返程；否则直接返程
                try:
                    breakfast_end_try = "07:00"
                    begin_time = poi_plan["back_transport"]["BeginTime"]
                    can_breakfast_then_return = False
                    selected_mode_trans = None
                    # 评估早餐后从酒店到返程站的可达性
                    transports_ranking = self.preferred_transports_ranking(
                        query, current_position, poi_plan["back_transport"]["From"], plan
                    )
                    for trans_type_sel in transports_ranking:
                        trans_after_breakfast = self.collect_innercity_transport(
                            query["target_city"],
                            current_position,
                            poi_plan["back_transport"]["From"],
                            breakfast_end_try,
                            trans_type_sel,
                        )
                        if isinstance(trans_after_breakfast, list) and len(trans_after_breakfast) >= 1:
                            arrived_time_try = trans_after_breakfast[-1]["end_time"]
                            if time_compare_if_earlier_equal(arrived_time_try, begin_time):
                                can_breakfast_then_return = True
                                selected_mode_trans = trans_after_breakfast
                                break

                    if can_breakfast_then_return:
                        # 插入早餐并将当前时间推进到早餐结束
                        if len(plan) < current_day + 1:
                            plan.append({"day": current_day + 1, "activities": []})
                        plan = self.select_and_add_breakfast(plan, poi_plan, current_day, current_time, current_position, [])
                        current_time = plan[current_day]["activities"][-1]["end_time"]
                        # 早餐后仅允许返程
                        candidates_type = ["back-intercity-transport"]
                    else:
                        # 无法在早餐后按时抵达，直接返程
                        candidates_type = ["back-intercity-transport"]
                except Exception:
                    # 任何异常下保守处理：直接返程
                    candidates_type = ["back-intercity-transport"]
        else:  # 如果当前时间不是 "00:00"，说明一天已经开始
            haved_lunch_today, haved_dinner_today = False, False

            # 🔧 修复：确保 plan[current_day] 存在（处理跨天到达的情况）
            # 例如：去程交通从第0天跨到第1天，此时 plan 只有 plan[0]，但 current_day=1
            while len(plan) <= current_day:
                plan.append({"day": len(plan) + 1, "activities": []})
                if self.debug:
                   print(f"{prefix}[跨天修复] 创建 plan[{len(plan)-1}] 对应第{len(plan)}天")

            for act_i in plan[current_day]["activities"]:
                if act_i["type"] == "lunch":
                    haved_lunch_today = True  # 更新午餐状态
                if act_i["type"] == "dinner":
                    haved_dinner_today = True  # 更新晚餐状态
            
            # 🔧 修改：使用酒店到达时间约束（如果有）替代硬编码的20:30
            latest_return_time = "20:30"  # 默认值
            if self.activities_arrive_time_dict is not None and "hotel" in self.activities_arrive_time_dict:
                hotel_arrive_info = self.activities_arrive_time_dict["hotel"]
                if isinstance(hotel_arrive_info, (list, tuple)) and len(hotel_arrive_info) == 2:
                    mode, time_str = hotel_arrive_info[0], hotel_arrive_info[1]
                    if mode == "early":  # "early"表示不晚于XX:00回酒店
                        latest_return_time = time_str
                        print(f"[酒店时间约束] 使用用户指定的最晚回酒店时间: {latest_return_time}")
            
            if time_compare_if_earlier_equal(latest_return_time, current_time):
                candidates_type = []
            else:
                candidates_type = ["attraction"]
            # 如果今天还没吃午餐，则考虑午餐
            if not haved_lunch_today:
                candidates_type.append("lunch")
            # 如果今天还没吃晚餐，则考虑晚餐
            if not haved_dinner_today:
                candidates_type.append("dinner")
            # 如果有住宿且不是最后一天，则考虑前往酒店（夜间半径约束：过远则优先收敛）
            if ("accommodation" in poi_plan) and (current_day < query["days"] - 1):
                # 19:30后若离酒店直线距离>3km，则不再新增景点，优先回酒店
                if time_compare_if_earlier_equal("19:30", current_time):
                    try:
                        dist2hotel = self.calculate_distance(query, current_position, poi_plan["accommodation"]["name"]) or 1e9
                    except Exception:
                        dist2hotel = 1e9
                    if dist2hotel > 3.0:
                        candidates_type = ["hotel"]
                    else:
                        candidates_type.append("hotel")
                else:
                    candidates_type.append("hotel")
            # 如果是最后一天且时间不为空，则考虑返程交通
            if current_day == query["days"] - 1 and current_time != "":
                # 🔧 关键修复：只有在必访约束都完成的情况下，才允许返程
                has_unfinished = self._has_unfinished_must_visit(plan)
                
                if has_unfinished:
                    # 还有未完成的必访，不允许返程（除非时间已晚）
                    if time_compare_if_earlier_equal("19:00", current_time):
                        # 时间已晚（≥19:00），强制返程
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "[约束检查] 时间已晚但还有未完成必访，强制返程（可能不满足约束）")
                        candidates_type.append("back-intercity-transport")
                    else:
                        # 时间还早，不添加返程选项，继续完成必访
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "[约束检查] 还有未完成的必访，不添加返程选项，继续游玩")
                else:
                    # 必访已完成，可以返程
                    candidates_type.append("back-intercity-transport")

        # 无条件晚间收束：19:30后优先收敛（最后一天只返程，其他天回酒店或fallback）
        if (current_time or "") != "":
            if time_compare_if_earlier_equal("19:30", current_time):
                if current_day == query["days"] - 1:
                    # 🔧 修复：即使是晚间，也要检查必访是否完成
                    has_unfinished = self._has_unfinished_must_visit(plan)
                    
                    if has_unfinished:
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "[晚间收束] 19:30但还有未完成必访，保留景点/餐厅选项")
                        # 保留原有的candidates_type（包含attraction/lunch/dinner）
                        # 同时添加返程选项（让DFS自己选择）
                        if "back-intercity-transport" not in candidates_type:
                            candidates_type.append("back-intercity-transport")
                    else:
                        # 必访已完成，可以强制返程
                        candidates_type = ["back-intercity-transport"]
                else:
                    if "accommodation" in poi_plan:
                        candidates_type = ["hotel"]
                    else:
                        succ, plan2 = self.emergency_nearby_hotel_fallback(
                            query, plan, current_day, current_time, current_position, poi_plan
                        )
                        if succ:
                            return True, plan2
                        candidates_type = []

        # 若存在市内出行预算，19:30后仅允许回酒店或返程（并触发fallback）
        if self.innercity_budget is not None and (current_time or "") != "":
            if time_compare_if_earlier_equal("19:30", current_time):
                if current_day == query["days"] - 1:
                    candidates_type = ["back-intercity-transport"]
                else:
                    if "accommodation" in poi_plan:
                        candidates_type = ["hotel"]
                    else:
                        # 无预选酒店则直接尝试附近酒店fallback
                        succ, plan2 = self.emergency_nearby_hotel_fallback(
                            query, plan, current_day, current_time, current_position, poi_plan
                        )
                        if succ:
                            return True, plan2
                        candidates_type = []

        # 🔧 预算模式提前返程策略：有市内预算时，最后一天按最晚火车时间提前返程
        if (self.innercity_budget is not None and 
            current_day == query["days"] - 1 and 
            current_time != ""):
            
            # 找最晚的火车返程时间（实时查询，不依赖缓存）
            latest_train_time = None
            try:
                # 实时查询所有返程火车
                target_city = query.get("target_city", "")
                source_city = query.get("start_city", "")
                all_trains = self.collect_intercity_transport(target_city, source_city, "train")
                
                if all_trains is not None and not all_trains.empty:
                    # 找最晚出发的火车（当天的）
                    latest_train_row = all_trains.loc[all_trains["BeginTime"].idxmax()]
                    latest_train_time = latest_train_row["BeginTime"]
                    
                    budget_per_person = self.innercity_budget / self.query["people_number"]
                    print(f"[预算返程] 人均{budget_per_person:.1f}元，最晚火车{latest_train_time}")
            except Exception as e:
                print(f"[预算返程] 查找最晚火车时出错: {e}")
            
            # 如果找到了最晚火车,计算提前返程阈值
            if latest_train_time:
                # 🔧 动态计算提前时间：基于总预算和已用预算
                current_spent = self.get_current_innercity_cost(plan)
                remaining = self.innercity_budget - current_spent
                budget_per_person = self.innercity_budget / self.query["people_number"]
                used_ratio = current_spent / self.innercity_budget if self.innercity_budget > 0 else 0
                
                # 🔧 关键修复：按"已用比例"决定提前时间（更激进）
                # 原因：前期已经用了很多，必须保证返程有足够时间找便宜方案
                if used_ratio >= 0.75 or remaining < 10.0:
                    # 已用≥75%或剩余<10元 → 提前2.5小时（保险）
                    advance_hours = 2.5
                    reason = f"已用{used_ratio*100:.0f}%或剩余{remaining:.1f}元<10元"
                elif used_ratio >= 0.5 or remaining < 20.0:
                    # 已用≥50%或剩余<20元 → 提前2小时
                    advance_hours = 2.0
                    reason = f"已用{used_ratio*100:.0f}%或剩余{remaining:.1f}元<20元"
                elif budget_per_person < 20.0:
                    # 人均<20元 → 提前1.5小时
                    advance_hours = 1.5
                    reason = f"人均{budget_per_person:.1f}元<20元"
                else:
                    # 其他 → 提前1小时（最小值）
                    advance_hours = 1.0
                    reason = f"预算充足(人均{budget_per_person:.1f}元)"
                
                # 计算提前返程的时间阈值
                hour, minute = int(latest_train_time.split(":")[0]), int(latest_train_time.split(":")[1])
                total_minutes = hour * 60 + minute - int(advance_hours * 60)
                if total_minutes < 0:
                    total_minutes = 0
                threshold_hour = total_minutes // 60
                threshold_minute = total_minutes % 60
                early_return_threshold = f"{threshold_hour:02d}:{threshold_minute:02d}"
                
                if time_compare_if_earlier_equal(early_return_threshold, current_time):
                    print(f"[预算返程] 当前{current_time} ≥ 阈值{early_return_threshold}(火车{latest_train_time}前{advance_hours}h)")
                    print(f"  → 触发原因: {reason}，已用{current_spent:.1f}元，剩余{remaining:.1f}元")
                    candidates_type = ["back-intercity-transport"]
        else:
            # 🔧 无预算约束的提前返程策略：最后一天提前1.5小时返程，避免赶不上
            if (current_day == query["days"] - 1 and 
                current_time != "" and
                "back_transport" in poi_plan):
                
                try:
                    # 获取返程班次时间
                    back_begin_time = poi_plan["back_transport"]["BeginTime"]
                    
                    # 计算提前返程阈值（提前1.5小时）
                    hour, minute = int(back_begin_time.split(":")[0]), int(back_begin_time.split(":")[1])
                    total_minutes = hour * 60 + minute - 90  # 提前1.5小时 = 90分钟
                    if total_minutes < 0:
                        total_minutes = 0
                    threshold_hour = total_minutes // 60
                    threshold_minute = total_minutes % 60
                    early_return_threshold = f"{threshold_hour:02d}:{threshold_minute:02d}"
                    
                    # 🔧 额外检查：如果当前位置距离返程站点很远（>20km），再提前30分钟
                    if current_position:
                        try:
                            dist_to_station = self.calculate_distance(
                                query, current_position, poi_plan["back_transport"]["From"]
                            ) or 0
                            if dist_to_station > 20.0:
                                # 再提前30分钟
                                total_minutes -= 30
                                if total_minutes < 0:
                                    total_minutes = 0
                                threshold_hour = total_minutes // 60
                                threshold_minute = total_minutes % 60
                                early_return_threshold = f"{threshold_hour:02d}:{threshold_minute:02d}"
                                uid = self.query.get("uid", query.get("uid", ""))
                                prefix = f"[UID {uid}] " if uid != "" else ""
                                print(prefix + f"[提前返程] 距离返程站{dist_to_station:.1f}km>20km，提前至{early_return_threshold}")
                        except Exception:
                            pass
                    
                    if time_compare_if_earlier_equal(early_return_threshold, current_time):
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + f"[提前返程] 当前{current_time} ≥ 阈值{early_return_threshold}(返程{back_begin_time}前1.5h+)，触发提前返程")
                        # 只有在必访已完成时才强制返程，否则只是添加选项
                        has_unfinished = self._has_unfinished_must_visit(plan)
                        if not has_unfinished:
                            candidates_type = ["back-intercity-transport"]
                        elif "back-intercity-transport" not in candidates_type:
                            candidates_type.append("back-intercity-transport")
                except Exception as e:
                    # 解析时间失败不影响正常流程
                    pass

        # 调用 critic 统一收敛策略
        dist_to_back = None
        if (current_day == self.query["days"] - 1) and ("back_transport" in poi_plan) and current_position != "":
            dist_to_back = self.calculate_distance(query, current_position, poi_plan["back_transport"]["From"]) or None
        critic_out = self.critic.decide({
            'current_day': current_day,
            'days': self.query["days"],
            'current_time': current_time or "",
            'has_back_transport': ("back_transport" in poi_plan),
            'distance_to_back_km': dist_to_back,
            'restaurant_budget': self.restaurant_budget,
            'meal_cost_used': self.get_current_meal_cost(plan),
            'people_number': self.query["people_number"],
            'back_begin_time': poi_plan.get("back_transport", {}).get("BeginTime") if "back_transport" in poi_plan else None,
            'backtrack_count': self.backtrack_count,
            'must_see_attraction': self.must_see_attraction,
            'attraction_names_visiting': self.attraction_names_visiting,
            'must_visit_restaurant': self.must_visit_restaurant,  # 🔧 新增
            'restaurant_names_visiting': self.restaurant_names_visiting,  # 🔧 新增
        })

        if critic_out.get('force_back_only'):
            if "back-intercity-transport" in candidates_type:
                candidates_type = ["back-intercity-transport"]

        uid = self.query.get("uid", query.get("uid", ""))
        prefix = f"[UID {uid}] " if uid != "" else ""
        print(prefix + "candidates_type: " + str(candidates_type))  # 当前可选择的 POI 类型

        # 已有更严格的19:30规则控制夜间行为，删除20:00重复规则
        # 🔧 新增：防止无限循环的最大迭代次数检查
        max_iterations = 100  # 单个POI位置的最大尝试次数
        iteration_count = 0
        
        # 当还有候选类型时
        while len(candidates_type) > 0:
            iteration_count += 1
            
            # 🔧 防护：超过最大迭代次数，强制退出
            if iteration_count > max_iterations:
                uid = self.query.get("uid", query.get("uid", ""))
                prefix = f"[UID {uid}] " if uid != "" else ""
                print(prefix + f"⚠️ 超过最大迭代次数({max_iterations})，可能陷入无限循环，强制回溯")
                self.backtrack_count += 1
                return False, plan
            poi_type, candidates_type = self.select_next_poi_type(
                candidates_type,
                plan,
                poi_plan,
                current_day,
                current_time,
                current_position,
            )

            uid = self.query.get("uid", query.get("uid", ""))
            prefix = f"[UID {uid}] " if uid != "" else ""
            print(prefix + "POI planning, day {} {}, {}, next-poi type: {}".format(current_day, current_time, current_position, poi_type))

            # 如果下一个 POI 类型是返程城际交通
            if poi_type == "back-intercity-transport":
                # 如果是新的一天，添加新的活动列表
                if len(plan) < current_day + 1:
                    plan.append({"day": current_day + 1, "activities": []})

                # 🔧 核心优化：动态选择最近的返程站点（类似酒店选择）
                if self.innercity_budget is not None:
                    # 预算模式：选择距离最近且可达的站点
                    best_back_transport = self._select_nearest_return_station(
                        query, current_position, current_time, plan, current_day
                    )
                    
                    if best_back_transport is None:
                        # 无法找到任何预算内可达的返程站点，回溯
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "[动态返程] 无预算内可达的返程站点，回溯")
                        self.backtrack_count += 1
                        candidates_type = [c for c in candidates_type if c != "back-intercity-transport"]
                        if not candidates_type:
                            return False, plan
                        break
                    
                    # 使用动态选择的返程交通（已包含去站交通段）
                    transports_sel = best_back_transport.get('_to_station_transports', [])
                    
                    # 检查距离规则
                    backtrack_flag = False
                    if self.transport_rules_by_distance is not None:
                        distance = sum(seg.get("distance", 0) for seg in transports_sel)
                        if len(transports_sel) == 3:
                            mode = transports_sel[1]["mode"]
                        elif len(transports_sel) == 1:
                            mode = transports_sel[0]["mode"]
                        else:
                            mode = None
                        
                        if mode:
                            for rule in self.transport_rules_by_distance:
                                if rule["min_distance"] is not None:
                                    if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                        backtrack_flag = True
                                if rule["max_distance"] is not None:
                                    if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                        backtrack_flag = True
                    
                    if backtrack_flag and not self.too_many_backtrack:
                        self.backtrack_count += 1
                        candidates_type = [c for c in candidates_type if c != "back-intercity-transport"]
                        if not candidates_type:
                            return False, plan
                        break
                    
                    # 添加返程城际交通活动
                    plan[current_day]["activities"] = self.add_intercity_transport(
                        plan[current_day]["activities"],
                        best_back_transport,
                        innercity_transports=transports_sel,
                        tickets=self.query["people_number"],
                    )
                    
                    # 预算模式下添加返程后，直接验证并返回
                    over_budget = self.check_budgets(plan)
                    if over_budget:
                        plan[current_day]["activities"].pop()
                        return False, plan

                    # 验证计划是否满足所有约束
                    res_bool, res_plan = self.constraints_validation(
                        query, plan, poi_plan
                    )
                    return True, res_plan
                else:
                    # 无预算约束：使用预先选定的返程交通（原有逻辑）
                    transports_ranking = self.preferred_transports_ranking(
                        query, current_position, poi_plan["back_transport"]["From"], plan
                    )
                    # 遍历市内交通类型
                    for trans_type_sel in transports_ranking:
                        self.search_nodes += 1
                        # 收集市内交通选项，从当前位置到返程交通的出发地
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "collecting innercity transport to back-transport")
                        transports_sel = self.collect_innercity_transport(
                            query["target_city"],
                            current_position,
                            poi_plan["back_transport"]["From"],
                            current_time,
                            trans_type_sel,
                        )
                        # 没找到则回溯
                        if not isinstance(transports_sel, list):
                            self.backtrack_count += 1
                            print("inner-city transport error, backtrack...")
                            continue
                        
                        # 🔧 成功找到交通方式，跳出循环
                        break
                    
                    # 🔧 安全检查：如果所有交通方式都失败，回溯
                    if not isinstance(transports_sel, list):
                        self.backtrack_count += 1
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "All transport modes failed, backtrack...")
                        # 🔧 修复：移除返程选项，避免无限循环
                        candidates_type = [c for c in candidates_type if c != "back-intercity-transport"]
                        if not candidates_type:
                            return False, plan
                        break

                    if len(transports_sel) == 0:
                        arrived_time = current_time
                    else:
                        arrived_time = transports_sel[-1]["end_time"]

                    if not self.too_many_backtrack:
                        if not time_compare_if_earlier_equal(arrived_time, poi_plan["back_transport"]["BeginTime"]):
                            self.backtrack_count += 1
                            uid = self.query.get("uid", query.get("uid", ""))
                            prefix = f"[UID {uid}] " if uid != "" else ""
                            print(prefix + f"Fail to catch the back transport (到达{arrived_time} > 发车{poi_plan['back_transport']['BeginTime']})")
                            # 🔧 修复：移除返程选项，避免无限循环
                            candidates_type = [c for c in candidates_type if c != "back-intercity-transport"]
                            if not candidates_type:
                                return False, plan
                            break

                    backtrack_flag = False
                    if self.transport_rules_by_distance is not None:
                        distance = 0
                        for transport in transports_sel:
                            if transport["mode"] is not None:
                                distance += transport.get("distance", 0)
                        if len(transports_sel) == 3:
                            mode = transports_sel[1]["mode"]
                        elif len(transports_sel) == 1:
                            mode = transports_sel[0]["mode"]
                        for rule in self.transport_rules_by_distance:
                            if rule["min_distance"] is not None:
                                if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                    print("backtrack")
                                    backtrack_flag = True
                            if rule["max_distance"] is not None:
                                if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                    print("backtrack")
                                    backtrack_flag = True
                    if backtrack_flag and not self.too_many_backtrack:
                        self.backtrack_count += 1
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "[距离规则] 返程交通违反距离规则，回溯")
                        # 🔧 修复：移除返程选项，避免无限循环
                        candidates_type = [c for c in candidates_type if c != "back-intercity-transport"]
                        if not candidates_type:
                            return False, plan
                        break


                    # 添加返程城际交通活动
                    plan[current_day]["activities"] = self.add_intercity_transport(
                        plan[current_day]["activities"],
                        poi_plan["back_transport"],
                        innercity_transports=transports_sel,
                        tickets=self.query["people_number"],
                    )

                    over_budget = self.check_budgets(plan)
                    if over_budget:
                        plan[current_day]["activities"].pop()
                        return False, plan

                    # 验证计划是否满足所有约束
                    res_bool, res_plan = self.constraints_validation(
                        query, plan, poi_plan
                    )
                    return True, res_plan
            # 如果下一个 POI 类型是酒店
            elif poi_type == "hotel":
                # 获取选定的酒店信息
                hotel_sel = poi_plan["accommodation"]
                
                # 🔧 新增：预算预检查 - 避免无效回溯
                if self.innercity_budget is not None and not self.too_many_backtrack:
                    reachable, min_cost, _ = self._check_hotel_reachable(
                        query, current_position, hotel_sel["name"], current_time, plan
                    )
                    
                    if not reachable:
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + f"[预算预检查] 无法在预算内到达酒店 {hotel_sel['name']}，跳过此酒店")
                        
                        # 从候选类型中移除hotel，触发更高层回溯
                        # 这会导致回溯到景点选择层面
                        candidates_type = [c for c in candidates_type if c != "hotel"]
                        if not candidates_type:
                            # 没有其他候选类型，需要回溯到更上层
                            print(prefix + "[预算预检查] 无其他候选，回溯到景点层面")
                            return False, plan
                        
                        # 继续尝试其他候选类型
                        break
                
                # 获取市内交通排名（距离启发/规则）
                transports_ranking = self.preferred_transports_ranking(
                    query, current_position, hotel_sel["name"], plan
                )
                # 遍历市内交通类型
                for trans_type_sel in transports_ranking:
                    self.search_nodes += 1
                    # 如果已经在酒店位置，则无需市内交通
                    if hotel_sel["name"] == current_position:
                        transports_sel = []
                        arrived_time = current_time
                    else:
                        # 收集市内交通选项，从当前位置到酒店
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + f"collecting innercity transport to hotel: {current_position} -> {hotel_sel['name']}, mode={trans_type_sel}")
                        transports_sel = self.collect_innercity_transport(
                            query["target_city"],
                            current_position,
                            hotel_sel["name"],
                            current_time,
                            trans_type_sel,
                        )
                        # 没找到则回溯
                        if not isinstance(transports_sel, list):
                            self.backtrack_count += 1
                            print(f"inner-city transport error (mode={trans_type_sel}), backtrack...")
                            # hotel分支所有交通模式均不可行时，触发就近酒店fallback
                            if trans_type_sel == transports_ranking[-1]:
                                print(prefix + f"[去酒店] 所有交通方式({transports_ranking})都失败，触发就近酒店fallback")
                                succ, plan2 = self.emergency_nearby_hotel_fallback(
                                    query, plan, current_day, current_time, current_position, poi_plan
                                )
                                if succ:
                                    return True, plan2
                                return False, plan
                            continue

                        # 严格预算检查：酒店交通也必须满足预算
                        if self.innercity_budget is not None:
                            added_cost = 0
                            for _seg in transports_sel:
                                added_cost += _seg.get("cost", 0)
                            curr_ic_cost = self.get_current_innercity_cost(plan)
                            
                            # 🔧 新增：详细日志
                            uid = self.query.get("uid", query.get("uid", ""))
                            prefix = f"[UID {uid}] " if uid != "" else ""
                            print(prefix + f"[去酒店预算] 已用{curr_ic_cost:.1f}元 + 本次{added_cost:.1f}元 = {curr_ic_cost + added_cost:.1f}元 (预算{self.innercity_budget:.1f}元)")
                            
                            if curr_ic_cost + added_cost > self.innercity_budget + 1e-6:
                                self.backtrack_count += 1
                                print(prefix + f"[budget] 去酒店超预算，skip mode={trans_type_sel}")
                                continue
                            else:
                                print(prefix + f"[去酒店预算] ✅ 预算内，使用{trans_type_sel}")


                        if len(transports_sel) == 0:
                            arrived_time = current_time
                        else:
                            arrived_time = transports_sel[-1]["end_time"]

                        backtrack_flag = False
                        if self.transport_rules_by_distance is not None:
                            distance = 0
                            for transport in transports_sel:
                                if transport["mode"] is not None:
                                    distance += transport.get("distance", 0)
                            if len(transports_sel) == 3:
                                mode = transports_sel[1]["mode"]
                            elif len(transports_sel) == 1:
                                mode = transports_sel[0]["mode"]
                            for rule in self.transport_rules_by_distance:
                                if rule["min_distance"] is not None:
                                    if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                        print("backtrack")
                                        backtrack_flag = True
                                if rule["max_distance"] is not None:
                                    if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                        print("backtrack")
                                        backtrack_flag = True
                        if backtrack_flag and not self.too_many_backtrack:
                            self.backtrack_count += 1
                            # 最后一种交通方式仍不满足规则，触发就近酒店fallback
                            if trans_type_sel == transports_ranking[-1]:
                                succ, plan2 = self.emergency_nearby_hotel_fallback(
                                    query, plan, current_day, current_time, current_position, poi_plan
                                )
                                if succ:
                                    return True, plan2
                                return False, plan
                            continue

                    # 【修复】优化酒店入住逻辑
                    # 凌晨到达（00:00-06:00）：直接入住，跳到第二天早上
                    # 白天到达（06:00-09:00）：可能吃早餐再入住
                    # 晚上到达（>=09:00）：直接入住
                    
                    hour = int(arrived_time.split(":")[0])
                    is_early_morning = (0 <= hour < 6)  # 凌晨到达
                    is_evening = (hour >= 19)  # 晚间到达
                    
                    if is_early_morning:
                        # 凌晨到达：入住休息，然后在同一天早上继续规划
                        plan = self.add_accommodation(
                            current_plan=plan,
                            hotel_sel=hotel_sel,
                            current_day=current_day,
                            arrived_time=arrived_time,
                            required_rooms=self.required_rooms,
                            transports_sel=transports_sel,
                        )
                        # 设置早上08:00起床，在同一天继续规划
                        new_time = "08:00"
                        new_position = hotel_sel["name"]
                        
                        success, plan = self.dfs_poi(
                            query, poi_plan, plan, new_time, new_position, current_day
                        )
                        if success:
                            return True, plan
                        
                        plan[current_day]["activities"].pop()
                        return False, plan
                        
                    elif is_evening:
                        # 晚间到达：直接入住，跳到第二天早上
                        plan = self.add_accommodation(
                            current_plan=plan,
                            hotel_sel=hotel_sel,
                            current_day=current_day,
                            arrived_time=arrived_time,
                            required_rooms=self.required_rooms,
                            transports_sel=transports_sel,
                        )
                        new_time = "00:00"
                        new_position = hotel_sel["name"]
                        
                        success, plan = self.dfs_poi(query, poi_plan, plan, new_time, new_position, current_day + 1)
                        if success:
                            return True, plan
                        
                        plan[current_day]["activities"].pop()
                        return False, plan
                    else:
                        # 白天到达（06:00-19:00）：先吃早餐（如果在早餐时间），然后继续同一天规划
                        if time_compare_if_earlier_equal(arrived_time, "07:00"):
                            plan = self.select_and_add_breakfast(plan, poi_plan, current_day, current_time, current_position, transports_sel)
                            new_time = plan[current_day]["activities"][-1]["end_time"]
                            new_position = hotel_sel["name"]
                            
                            success, plan = self.dfs_poi(
                                query, poi_plan, plan, new_time, new_position, current_day
                            )
                            if success:
                                return True, plan
                            
                            plan[current_day]["activities"].pop()
                            return False, plan
                        else:
                            # 早餐时间已过，直接添加酒店但继续同一天规划
                            plan = self.add_accommodation(
                                current_plan=plan,
                                hotel_sel=hotel_sel,
                                current_day=current_day,
                                arrived_time=arrived_time,
                                required_rooms=self.required_rooms,
                                transports_sel=transports_sel,
                            )
                            new_time = arrived_time
                            new_position = hotel_sel["name"]
                            
                            success, plan = self.dfs_poi(
                                query, poi_plan, plan, new_time, new_position, current_day
                            )
                            if success:
                                return True, plan
                            
                            plan[current_day]["activities"].pop()
                            return False, plan
            # 如果是午餐、晚餐或景点
            elif poi_type in ["lunch", "dinner", "attraction"]:
                # 如果是午餐或晚餐
                if poi_type in ["lunch", "dinner"]:
                    res_info = self.memory["restaurants"]
                    candidate_res_list = res_info.copy()

                    if self.must_not_visit_restaurant is not None:
                        candidate_res_list = candidate_res_list[
                            ~candidate_res_list["name"].isin(self.must_not_visit_restaurant)]

                    if self.must_not_visit_restaurant_type is not None:
                        candidate_res_list = candidate_res_list[
                            ~candidate_res_list["cuisine"].isin(self.must_not_visit_restaurant_type)]

                    if self.must_visit_restaurant is not None:
                        for must_name in self.must_visit_restaurant:
                            if must_name not in candidate_res_list["name"].values:
                                must_res = res_info[res_info["name"] == must_name]
                                if not must_res.empty:
                                    candidate_res_list = pd.concat([candidate_res_list, must_res]).drop_duplicates()

                    # 🔧 关键修复：must_visit_restaurant_type 也应该添加到候选列表
                    if self.must_visit_restaurant_type is not None:
                        for cuisine_type in self.must_visit_restaurant_type:
                            must_type_restaurants = res_info[res_info["cuisine"] == cuisine_type]
                            if not must_type_restaurants.empty:
                                # 将必访类型的餐厅也添加到候选列表
                                candidate_res_list = pd.concat([candidate_res_list, must_type_restaurants]).drop_duplicates()
                        
                        found_types = candidate_res_list["cuisine"].unique()
                        missing_types = [t for t in self.must_visit_restaurant_type if t not in found_types]
                        if missing_types:
                            print(f"[Warning] must visit restaurant type:{missing_types} is not in candidates")

                    # 过滤掉已经访问过的
                    candidate_res_list = candidate_res_list.drop(index=self.restaurants_visiting, errors="ignore")

                    # 根据开放时间过滤
                    candidate_res_filtered = candidate_res_list[
                        candidate_res_list.apply(
                            lambda row: (
                                    time_compare_if_earlier_equal(row["opentime"], current_time) and
                                    time_compare_if_earlier_equal(current_time, row["endtime"])
                            ),
                            axis=1
                        )
                    ].copy()

                    # [ABLATION] Pool-aware restaurant candidate ordering (A1: cheapest-first; C: median soft-target)
                    if ("restaurant" in self._pool_covered_types() or self.restaurant_budget is not None):
                        candidate_attr_ranked = self._rank_restaurants_ablation(candidate_res_filtered, query, current_position, plan)
                    elif (self.overall_budget is not None or self.attraction_budget is not None
                        or (self.all_satisfy is False and (self.or_has_overall_budget or self.or_has_attraction_budget))):
                        # 🔧 优化：有预算要求时，按"总成本"（门票+交通）排序，而不仅仅是门票价格
                        print(f"[预算模式] 按总成本(门票+交通)排序景点，当前位置: {current_position}")
                        
                        def calculate_total_cost(row):
                            """计算总成本 = 门票总价(单价×人数) + 交通总成本"""
                            try:
                                # 门票总成本 = 单价 × 人数
                                ticket_price = row["price"] if pd.notna(row["price"]) else 0
                                ticket_total = ticket_price * query.get("people_number", 1)
                                
                                # 交通总成本（已经是总成本，包含人数因素）
                                transport_total_cost = self.estimate_min_transport_cost(query, current_position, row["name"])
                                
                                return ticket_total + transport_total_cost
                            except Exception:
                                ticket_price = row["price"] if pd.notna(row["price"]) else 0
                                return ticket_price * query.get("people_number", 1)
                        
                        candidate_res_filtered["total_cost"] = candidate_res_filtered.apply(calculate_total_cost, axis=1)
                        candidate_attr_ranked = candidate_res_filtered.sort_values(by="total_cost").reset_index(drop=True)
                        
                        # 调试信息：显示前5个候选餐厅的成本
                        if len(candidate_attr_ranked) > 0 and self.debug:
                            print(f"  前5个候选餐厅（按总成本，{query.get('people_number', 1)}人）:")
                            for idx, row in candidate_attr_ranked.head(5).iterrows():
                                ticket_total = row['price'] * query.get("people_number", 1)
                                transport_total = row['total_cost'] - ticket_total
                                print(f"    {idx+1}. {row['name']}: 门票{ticket_total:.1f}元({row['price']:.1f}元×{query.get('people_number', 1)}人) + 交通{transport_total:.1f}元 = 总计{row['total_cost']:.1f}元")
                    else:
                        # 🔧 修复：确保calculate_distance返回标量值
                        def safe_distance(row):
                            try:
                                dist = self.calculate_distance(query, current_position, row["name"])
                                # 确保返回float而不是DataFrame
                                if dist is None:
                                    return 999.0
                                elif isinstance(dist, (int, float)):
                                    return float(dist)
                                else:
                                    return 999.0
                            except Exception:
                                return 999.0
                        
                        candidate_res_filtered["distance"] = candidate_res_filtered.apply(safe_distance, axis=1)
                        candidate_attr_ranked = candidate_res_filtered.sort_values(by="distance").reset_index(drop=True)

                    n = 30  # 选取前 n 个

                    # must see
                    must_candidates = pd.DataFrame()
                    if self.must_visit_restaurant is not None:
                        for must_name in self.must_visit_restaurant:
                            if must_name in self.restaurant_names_visiting:
                                continue
                            must_res = res_info[res_info["name"] == must_name]
                            if not must_res.empty:
                                must_candidates = pd.concat([must_candidates, must_res]).drop_duplicates()

                    # must cuisine - 🔧 修复：正确合并类型候选（不是合并到must_candidates）
                    must_type_candidates = pd.DataFrame()
                    if self.must_visit_restaurant_type is not None:
                        for cuisine in self.must_visit_restaurant_type:
                            if cuisine in self.food_type_visiting:
                                continue
                            must_type = res_info[res_info["cuisine"] == cuisine]
                            if not must_type.empty:
                                # 🔧 修复：应该concat到自己，不是合并到must_candidates
                                must_type_candidates = pd.concat([must_type_candidates, must_type]).drop_duplicates()
                        
                        # 🔧 关键优化：必访类型按价格排序，优先选择最便宜的（控制预算）
                        if not must_type_candidates.empty:
                            must_type_candidates = must_type_candidates.sort_values(by="price").reset_index(drop=True)
                            print(f"[必访类型] 找到{len(must_type_candidates)}个咖啡店候选，按价格排序（最便宜优先）")

                    top_candidates = candidate_attr_ranked.iloc[
                                     :min(n, len(candidate_attr_ranked))].copy()

                    flag = True
                    if self.must_visit_restaurant is not None:
                        temp_cons = {"must_visit_restaurant": self.must_visit_restaurant}
                        flag, _ = self.check_constraint(plan, temp_cons)
                    if not flag:
                        for _, poi_sel in must_candidates.iterrows():
                            if poi_sel["name"] in self.restaurant_names_visiting:
                                continue
                            # 临时添加至计划中，更新当前地点和时间
                            transports_ranking = self.preferred_transports_ranking(
                                query, current_position, poi_sel["name"], plan
                            )
                            # 遍历市内交通类型
                            for trans_type_sel in transports_ranking:
                                self.search_nodes += 1
                                # 收集市内交通选项，从当前位置到景点
                                transports_sel = self.collect_innercity_transport(
                                    query["target_city"],
                                    current_position,
                                    poi_sel["name"],
                                    current_time,
                                    trans_type_sel,
                                )
                                if not isinstance(transports_sel, list):
                                    self.backtrack_count += 1
                                    print("inner-city transport error, backtrack...")
                                    continue

                                if len(transports_sel) == 0:
                                    arrived_time = current_time
                                else:
                                    arrived_time = transports_sel[-1]["end_time"]

                                # 🆕 预判机制：最后一天添加景点前，预判能否赶上返程
                                if current_day == query["days"] - 1 and "back_transport" in poi_plan:
                                    can_catch = self._can_catch_return_after_poi(
                                        query, current_time, current_position, 
                                        poi_sel["name"], poi_sel.get("position", poi_sel["name"]),
                                        poi_plan["back_transport"]
                                    )
                                    if not can_catch:
                                        uid = self.query.get("uid", query.get("uid", ""))
                                        prefix = f"[UID {uid}] " if uid != "" else ""
                                        print(prefix + f"[预判] 添加景点'{poi_sel['name']}'后无法赶上返程{poi_plan['back_transport']['BeginTime']}，跳过")
                                        self.backtrack_count += 1
                                        continue  # 跳过这个景点，尝试下一个

                                opentime, endtime = (
                                    poi_sel["opentime"],
                                    poi_sel["endtime"],
                                )

                                # it is closed ...
                                if time_compare_if_earlier_equal(endtime, arrived_time):
                                    closed = True
                                    if time_compare_if_earlier_equal(endtime, opentime):  # 营业到第二天
                                        closed = False
                                    if closed:
                                        self.backtrack_count += 1
                                        print("The restaurant is closed now...")
                                        continue

                                backtrack_flag = False
                                if self.transport_rules_by_distance is not None:
                                    distance = 0
                                    for transport in transports_sel:
                                        if transport["mode"] is not None:
                                            distance += transport.get("distance", 0)
                                    if len(transports_sel) == 3:
                                        mode = transports_sel[1]["mode"]
                                    elif len(transports_sel) == 1:
                                        mode = transports_sel[0]["mode"]
                                    for rule in self.transport_rules_by_distance:
                                        if rule["min_distance"] is not None:
                                            if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                        if rule["max_distance"] is not None:
                                            if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                if backtrack_flag and not self.too_many_backtrack:
                                    self.backtrack_count += 1
                                    continue

                                # 🔧 时间段约束预检查：如果有visit_period要求，提前验证可行性
                                period_req = None
                                if getattr(self, 'activities_visit_period_dict', None):
                                    period_req = self.activities_visit_period_dict.get(poi_sel["name"]) if isinstance(self.activities_visit_period_dict, dict) else None

                                # 确定活动开始时间,如果到达早于开放时间，则从开放时间开始
                                if time_compare_if_earlier_equal(arrived_time, opentime):
                                    act_start_time = opentime
                                else:
                                    act_start_time = arrived_time
                                
                                # 🔧 如果有时间段约束，调整开始时间以满足约束
                                if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                    req_start, req_end = period_req[0], period_req[1]
                                    
                                    # 检查是否可能满足约束
                                    # 要求：start <= req_start, end >= req_end
                                    # 如果到达时间已经晚于req_start，则无法满足
                                    if not time_compare_if_earlier_equal(arrived_time, req_start):
                                        self.backtrack_count += 1
                                        print(f"[Constraint] 到达时间{arrived_time} > 要求开始时间{req_start}，无法满足时间段约束，skip")
                                        continue
                                    
                                    # 调整开始时间：最晚req_start开始（保证start<=req_start）
                                    # 但不能早于营业时间
                                    if time_compare_if_earlier_equal(opentime, req_start):
                                        # 营业时间 <= req_start，可以在req_start开始
                                        candidate_start = req_start
                                    else:
                                        # 营业时间 > req_start，只能等到营业时间
                                        candidate_start = opentime
                                    
                                    # 选择到达时间和候选开始时间中较晚的
                                    if time_compare_if_earlier_equal(candidate_start, arrived_time):
                                        act_start_time = arrived_time
                                    else:
                                        act_start_time = candidate_start
                                    
                                    # 再次检查：如果调整后的开始时间仍然>req_start，则跳过
                                    if not time_compare_if_earlier_equal(act_start_time, req_start):
                                        self.backtrack_count += 1
                                        print(f"[Constraint] 调整后开始时间{act_start_time} > {req_start}，无法满足，skip")
                                        continue

                                poi_time = 60
                                # 计算活动结束时间
                                act_end_time = add_time_delta(act_start_time, poi_time)
                                aet = act_end_time
                                # 如果结束时间超过景点关闭时间，则截断为关闭时间
                                if time_compare_if_earlier_equal(endtime, act_end_time):
                                    act_end_time = endtime
                                    if time_compare_if_earlier_equal(endtime, opentime):  # 营业到第二天
                                        act_end_time = aet
                                
                                # 🔧 如果有时间段约束，验证结束时间是否满足
                                if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                    req_start, req_end = period_req[0], period_req[1]
                                    # 检查结束时间是否>= req_end
                                    if not time_compare_if_earlier_equal(req_end, act_end_time):
                                        self.backtrack_count += 1
                                        print(f"[Constraint] 结束时间{act_end_time} < 要求结束时间{req_end}，无法满足，skip")
                                        continue

                                if not self.too_many_backtrack:
                                    # 到达时间约束
                                    if self.activities_arrive_time_dict is not None:
                                        arrive_info = self.activities_arrive_time_dict.get(poi_sel["name"])
                                        if arrive_info:
                                            arrive_type, arrive_time = arrive_info
                                            if arrive_type == "early":  # 要求早于某个时间
                                                if not time_compare_if_earlier_equal(act_start_time, arrive_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too late: {act_start_time} > {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif arrive_type == "late":  # 要求晚于某个时间
                                                if not time_compare_if_earlier_equal(arrive_time, act_start_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too early: {act_start_time} < {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                    # 离开时间约束
                                    if self.activities_leave_time_dict is not None:
                                        leave_info = self.activities_leave_time_dict.get(poi_sel["name"])
                                        if leave_info:
                                            leave_type, leave_time = leave_info
                                            if leave_type == "early":  # 要求早于某个时间离开
                                                if not time_compare_if_earlier_equal(act_end_time, leave_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too late: {act_end_time} > {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif leave_type == "late":  # 要求晚于某个时间离开
                                                if not time_compare_if_earlier_equal(leave_time, act_end_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too early: {act_end_time} < {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                    
                                # 🔧 修复：必访餐厅豁免预算限制
                                # 预算预筛（单次用餐上限）- 但这是必访餐厅分支，应该豁免
                                is_must_visit_name = (self.must_visit_restaurant is not None and 
                                                     poi_sel["name"] in self.must_visit_restaurant)
                                
                                # 先做人均单次价格上限筛选（不豁免），再做总餐饮预算筛选（非必访豁免）
                                if self.restaurant_price_per_person_max is not None:
                                    if poi_sel.get("price", 0) > self.restaurant_price_per_person_max + 1e-6:
                                        self.backtrack_count += 1
                                        print(f"[meal-pp] {poi_sel['name']} 人均{poi_sel.get('price',0)}元 > 限额{self.restaurant_price_per_person_max}元, skip")
                                        continue

                                # [ABLATION Safe LB] Never hard-prune on _estimated_restaurant_budget; only prune on provable safe LB
                                leg_cost_r1 = sum(t.get("cost", 0) for t in transports_sel) if isinstance(transports_sel, list) else 0
                                meal_cost_r1 = poi_sel["price"] * self.query["people_number"]
                                if self._violates_safe_lb(plan, {"restaurant": meal_cost_r1, "innercity": leg_cost_r1}, exclude_rest=poi_sel["name"]):
                                    self.backtrack_count += 1
                                    continue

                                # 最后一天返程可达性前瞻
                                if (current_day == self.query["days"] - 1) and ("back_transport" in poi_plan):
                                    feasible = False
                                    rank_bt = self.preferred_transports_ranking(
                                        query, poi_sel["name"], poi_plan["back_transport"]["From"], plan
                                    )
                                    for bt_mode in rank_bt:
                                        path_to_back = self.collect_innercity_transport(
                                            query["target_city"], poi_sel["name"], poi_plan["back_transport"]["From"], act_end_time, bt_mode
                                        )
                                        if isinstance(path_to_back, list):
                                            arr_bt = act_end_time if len(path_to_back) == 0 else path_to_back[-1]["end_time"]
                                            if time_compare_if_earlier_equal(arr_bt, poi_plan["back_transport"]["BeginTime"]):
                                                feasible = True
                                                break
                                    if not feasible and not self.too_many_backtrack:
                                        self.backtrack_count += 1
                                        print("[lookahead] lunch -> back-transport infeasible, skip")
                                        continue

                                try:
                                    # 添加餐厅活动
                                    plan = self.add_restaurant(
                                        plan,
                                        poi_type,
                                        poi_sel,
                                        current_day,
                                        arrived_time,
                                        transports_sel,
                                    )
                                    pn = poi_sel["name"]
                                    pc = poi_sel["cuisine"]
                                    print(f"add restaurant: {pn}, type: {pc}")
                                except:
                                    self.backtrack_count += 1
                                    print("add_restaurant failed, backtrack...")
                                    continue

                                new_time = plan[current_day]["activities"][-1]["end_time"]  # 更新当前时间为餐厅结束时间
                                new_position = poi_sel["name"]  # 更新当前位置为餐厅名称

                                res_idx = res_info[res_info["name"] == poi_sel["name"]].index

                                self.restaurants_visiting.append(res_idx)  # 记录已访问餐厅
                                self.food_type_visiting.append(poi_sel["cuisine"])  # 记录已访问食物类型
                                self.restaurant_names_visiting.append(poi_sel["name"])

                                success, plan = self.dfs_poi(
                                    query,
                                    poi_plan,
                                    plan,
                                    new_time,
                                    new_position,
                                    current_day,
                                )

                                if success:
                                    return True, plan
                                # 回溯
                                self.backtrack_count += 1
                                print("add_restaurant failed, backtrack...")

                                plan[current_day]["activities"].pop()
                                self.restaurants_visiting.pop()
                                self.food_type_visiting.pop()
                                self.restaurant_names_visiting.pop()

                    flag = True
                    if self.must_visit_restaurant_type is not None:
                        temp_cons = {"must_visit_restaurant_type": self.must_visit_restaurant_type}
                        flag, _ = self.check_constraint(plan, temp_cons)
                    if not flag:
                        for _, poi_sel in must_type_candidates.iterrows():
                            if poi_sel["name"] in self.restaurant_names_visiting:
                                continue
                            # 【修复】放宽餐厅类型去重限制
                            # if poi_sel["cuisine"] in self.food_type_visiting:
                            #     continue
                            # 临时添加至计划中，更新当前地点和时间
                            transports_ranking = self.preferred_transports_ranking(
                                query, current_position, poi_sel["name"], plan
                            )
                            # 遍历市内交通类型
                            for trans_type_sel in transports_ranking:
                                self.search_nodes += 1
                                # 收集市内交通选项，从当前位置到景点
                                transports_sel = self.collect_innercity_transport(
                                    query["target_city"],
                                    current_position,
                                    poi_sel["name"],
                                    current_time,
                                    trans_type_sel,
                                )
                                if not isinstance(transports_sel, list):
                                    self.backtrack_count += 1
                                    print("inner-city transport error, backtrack...")
                                    continue

                                if len(transports_sel) == 0:
                                    arrived_time = current_time
                                else:
                                    arrived_time = transports_sel[-1]["end_time"]

                                # 🆕 预判机制：最后一天添加景点前，预判能否赶上返程
                                if current_day == query["days"] - 1 and "back_transport" in poi_plan:
                                    can_catch = self._can_catch_return_after_poi(
                                        query, current_time, current_position, 
                                        poi_sel["name"], poi_sel.get("position", poi_sel["name"]),
                                        poi_plan["back_transport"]
                                    )
                                    if not can_catch:
                                        uid = self.query.get("uid", query.get("uid", ""))
                                        prefix = f"[UID {uid}] " if uid != "" else ""
                                        print(prefix + f"[预判] 添加景点'{poi_sel['name']}'后无法赶上返程{poi_plan['back_transport']['BeginTime']}，跳过")
                                        self.backtrack_count += 1
                                        continue  # 跳过这个景点，尝试下一个

                                opentime, endtime = (
                                    poi_sel["opentime"],
                                    poi_sel["endtime"],
                                )

                                # it is closed ...
                                if time_compare_if_earlier_equal(endtime, arrived_time):
                                    closed = True
                                    if time_compare_if_earlier_equal(endtime, opentime):  # 营业到第二天
                                        closed = False
                                    if closed:
                                        self.backtrack_count += 1
                                        print("The restaurant is closed now...")
                                        continue

                                backtrack_flag = False
                                if self.transport_rules_by_distance is not None:
                                    distance = 0
                                    for transport in transports_sel:
                                        if transport["mode"] is not None:
                                            distance += transport.get("distance", 0)
                                    if len(transports_sel) == 3:
                                        mode = transports_sel[1]["mode"]
                                    elif len(transports_sel) == 1:
                                        mode = transports_sel[0]["mode"]
                                    for rule in self.transport_rules_by_distance:
                                        if rule["min_distance"] is not None:
                                            if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                        if rule["max_distance"] is not None:
                                            if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                if backtrack_flag and not self.too_many_backtrack:
                                    self.backtrack_count += 1
                                    continue
                                
                                # 🔧 时间段约束预检查：如果有visit_period要求，提前验证可行性
                                period_req = None
                                if getattr(self, 'activities_visit_period_dict', None):
                                    period_req = self.activities_visit_period_dict.get(poi_sel["name"]) if isinstance(self.activities_visit_period_dict, dict) else None
                                
                                # 确定活动开始时间,如果到达早于开放时间，则从开放时间开始
                                if time_compare_if_earlier_equal(arrived_time, opentime):
                                    act_start_time = opentime
                                else:
                                    act_start_time = arrived_time
                                
                                # 🔧 如果有时间段约束，调整开始时间以满足约束
                                if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                    req_start, req_end = period_req[0], period_req[1]
                                    
                                    # 检查是否可能满足约束
                                    if not time_compare_if_earlier_equal(arrived_time, req_start):
                                        self.backtrack_count += 1
                                        print(f"[Constraint] 到达时间{arrived_time} > 要求开始时间{req_start}，无法满足时间段约束，skip")
                                        continue
                                    
                                    # 调整开始时间
                                    if time_compare_if_earlier_equal(opentime, req_start):
                                        candidate_start = req_start
                                    else:
                                        candidate_start = opentime
                                    
                                    if time_compare_if_earlier_equal(candidate_start, arrived_time):
                                        act_start_time = arrived_time
                                    else:
                                        act_start_time = candidate_start
                                    
                                    if not time_compare_if_earlier_equal(act_start_time, req_start):
                                        self.backtrack_count += 1
                                        print(f"[Constraint] 调整后开始时间{act_start_time} > {req_start}，无法满足，skip")
                                        continue

                                poi_time = 60
                                # 计算活动结束时间
                                act_end_time = add_time_delta(act_start_time, poi_time)
                                aet = act_end_time
                                # 如果结束时间超过景点关闭时间，则截断为关闭时间
                                if time_compare_if_earlier_equal(endtime, act_end_time):
                                    act_end_time = endtime
                                    if time_compare_if_earlier_equal(endtime, opentime):  # 营业到第二天
                                        act_end_time = aet
                                
                                # 🔧 如果有时间段约束，验证结束时间是否满足
                                if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                    req_start, req_end = period_req[0], period_req[1]
                                    if not time_compare_if_earlier_equal(req_end, act_end_time):
                                        self.backtrack_count += 1
                                        print(f"[Constraint] 结束时间{act_end_time} < 要求结束时间{req_end}，无法满足，skip")
                                        continue

                                # 到达时间约束
                                if not self.too_many_backtrack:
                                    if self.activities_arrive_time_dict is not None:
                                        arrive_info = self.activities_arrive_time_dict.get(poi_sel["name"])
                                        if arrive_info:
                                            arrive_type, arrive_time = arrive_info
                                            if arrive_type == "early":  # 要求早于某个时间
                                                if not time_compare_if_earlier_equal(act_start_time, arrive_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too late: {act_start_time} > {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif arrive_type == "late":  # 要求晚于某个时间
                                                if not time_compare_if_earlier_equal(arrive_time, act_start_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too early: {act_start_time} < {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                    # 离开时间约束
                                    if self.activities_leave_time_dict is not None:
                                        leave_info = self.activities_leave_time_dict.get(poi_sel["name"])
                                        if leave_info:
                                            leave_type, leave_time = leave_info
                                            if leave_type == "early":  # 要求早于某个时间离开
                                                if not time_compare_if_earlier_equal(act_end_time, leave_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too late: {act_end_time} > {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif leave_type == "late":  # 要求晚于某个时间离开
                                                if not time_compare_if_earlier_equal(leave_time, act_end_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too early: {act_end_time} < {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                # 🔧 必访类型餐厅豁免预算限制（这是must_type_candidates分支）
                                # [ABLATION Safe LB] Only prune if provably violating true pool / hard budget
                                leg_cost_mt = sum(t.get("cost", 0) for t in transports_sel) if isinstance(transports_sel, list) else 0
                                meal_cost_mt = poi_sel["price"] * self.query["people_number"]
                                if self._violates_safe_lb(plan, {"restaurant": meal_cost_mt, "innercity": leg_cost_mt}, exclude_rest=poi_sel["name"]):
                                    self.backtrack_count += 1
                                    continue

                                # 最后一天返程可达性前瞻
                                if (current_day == self.query["days"] - 1) and ("back_transport" in poi_plan):
                                    feasible = False
                                    rank_bt = self.preferred_transports_ranking(
                                        query, poi_sel["name"], poi_plan["back_transport"]["From"], plan
                                    )
                                    for bt_mode in rank_bt:
                                        path_to_back = self.collect_innercity_transport(
                                            query["target_city"], poi_sel["name"], poi_plan["back_transport"]["From"], act_end_time, bt_mode
                                        )
                                        if isinstance(path_to_back, list):
                                            arr_bt = act_end_time if len(path_to_back) == 0 else path_to_back[-1]["end_time"]
                                            if time_compare_if_earlier_equal(arr_bt, poi_plan["back_transport"]["BeginTime"]):
                                                feasible = True
                                                break
                                    if not feasible and not self.too_many_backtrack:
                                        self.backtrack_count += 1
                                        print("[lookahead] meal -> back-transport infeasible, skip")
                                        continue

                                try:
                                    # 添加餐厅活动
                                    plan = self.add_restaurant(
                                        plan,
                                        poi_type,
                                        poi_sel,
                                        current_day,
                                        arrived_time,
                                        transports_sel,
                                    )
                                    pn = poi_sel["name"]
                                    pc = poi_sel["cuisine"]
                                    print(f"add restaurant: {pn}, type: {pc}")
                                except:
                                    self.backtrack_count += 1
                                    print("add_restaurant failed, backtrack...")
                                    continue

                                new_time = plan[current_day]["activities"][-1]["end_time"]  # 更新当前时间为餐厅结束时间
                                new_position = poi_sel["name"]  # 更新当前位置为餐厅名称

                                res_idx = res_info[res_info["name"] == poi_sel["name"]].index

                                self.restaurants_visiting.append(res_idx)  # 记录已访问餐厅
                                self.food_type_visiting.append(poi_sel["cuisine"])  # 记录已访问食物类型
                                self.restaurant_names_visiting.append(poi_sel["name"])

                                success, plan = self.dfs_poi(
                                    query,
                                    poi_plan,
                                    plan,
                                    new_time,
                                    new_position,
                                    current_day,
                                )

                                if success:
                                    return True, plan
                                # 回溯
                                self.backtrack_count += 1
                                print("add_restaurant failed, backtrack...")

                                plan[current_day]["activities"].pop()
                                self.restaurants_visiting.pop()
                                self.food_type_visiting.pop()
                                self.restaurant_names_visiting.pop()
                    for _, poi_sel in top_candidates.iterrows():
                        if poi_sel["name"] in self.restaurant_names_visiting:
                            continue
                        # 【修复】放宽餐厅类型去重限制，允许吃多个同类型餐厅
                        # 原逻辑：吃过一次"江浙菜"后不再吃任何江浙菜
                        # 新逻辑：允许吃不同的同类型餐厅（只去重餐厅名）
                        # if poi_sel["cuisine"] in self.food_type_visiting:
                        #     continue
                        # 临时添加至计划中，更新当前地点和时间
                        transports_ranking = self.preferred_transports_ranking(
                            query, current_position, poi_sel["name"], plan
                        )
                        # 遍历市内交通类型
                        for trans_type_sel in transports_ranking:
                            self.search_nodes += 1
                            # 收集市内交通选项，从当前位置到景点
                            transports_sel = self.collect_innercity_transport(
                                query["target_city"],
                                current_position,
                                poi_sel["name"],
                                current_time,
                                trans_type_sel,
                            )
                            if not isinstance(transports_sel, list):
                                self.backtrack_count += 1
                                print("inner-city transport error, backtrack...")
                                continue

                            if len(transports_sel) == 0:
                                arrived_time = current_time
                            else:
                                arrived_time = transports_sel[-1]["end_time"]

                            opentime, endtime = (
                                poi_sel["opentime"],
                                poi_sel["endtime"],
                            )

                            # it is closed ...
                            if time_compare_if_earlier_equal(endtime, arrived_time):
                                closed = True
                                if time_compare_if_earlier_equal(endtime, opentime): # 营业到第二天
                                    closed = False
                                if closed:
                                    self.backtrack_count += 1
                                    print("The restaurant is closed now...")
                                    continue

                            backtrack_flag = False
                            if self.transport_rules_by_distance is not None:
                                distance = 0
                                for transport in transports_sel:
                                    if transport["mode"] is not None:
                                        distance += transport.get("distance", 0)
                                    if len(transports_sel) == 3:
                                        mode = transports_sel[1]["mode"]
                                    elif len(transports_sel) == 1:
                                        mode = transports_sel[0]["mode"]
                                    for rule in self.transport_rules_by_distance:
                                        if rule["min_distance"] is not None:
                                            if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                        if rule["max_distance"] is not None:
                                            if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                            if backtrack_flag and not self.too_many_backtrack:
                                self.backtrack_count += 1
                                continue

                            # 🔧 时间段约束预检查：如果有visit_period要求，提前验证可行性
                            period_req = None
                            if getattr(self, 'activities_visit_period_dict', None):
                                period_req = self.activities_visit_period_dict.get(poi_sel["name"]) if isinstance(self.activities_visit_period_dict, dict) else None

                            # 确定活动开始时间,如果到达早于开放时间，则从开放时间开始
                            if time_compare_if_earlier_equal(arrived_time, opentime):
                                act_start_time = opentime
                            else:
                                act_start_time = arrived_time
                            
                            # 🔧 如果有时间段约束，调整开始时间以满足约束
                            if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                req_start, req_end = period_req[0], period_req[1]
                                
                                # 检查是否可能满足约束
                                if not time_compare_if_earlier_equal(arrived_time, req_start):
                                    self.backtrack_count += 1
                                    print(f"[Constraint] 到达时间{arrived_time} > 要求开始时间{req_start}，无法满足时间段约束，skip")
                                    continue
                                
                                # 调整开始时间
                                if time_compare_if_earlier_equal(opentime, req_start):
                                    candidate_start = req_start
                                else:
                                    candidate_start = opentime
                                
                                if time_compare_if_earlier_equal(candidate_start, arrived_time):
                                    act_start_time = arrived_time
                                else:
                                    act_start_time = candidate_start
                                
                                if not time_compare_if_earlier_equal(act_start_time, req_start):
                                    self.backtrack_count += 1
                                    print(f"[Constraint] 调整后开始时间{act_start_time} > {req_start}，无法满足，skip")
                                    continue

                            poi_time = 60
                            # 计算活动结束时间
                            act_end_time = add_time_delta(act_start_time, poi_time)
                            aet = act_end_time
                            # 如果结束时间超过景点关闭时间，则截断为关闭时间
                            if time_compare_if_earlier_equal(endtime, act_end_time):
                                act_end_time = endtime
                                if time_compare_if_earlier_equal(endtime, opentime):  # 营业到第二天
                                    act_end_time = aet
                            
                            # 🔧 如果有时间段约束，验证结束时间是否满足
                            if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                req_start, req_end = period_req[0], period_req[1]
                                if not time_compare_if_earlier_equal(req_end, act_end_time):
                                    self.backtrack_count += 1
                                    print(f"[Constraint] 结束时间{act_end_time} < 要求结束时间{req_end}，无法满足，skip")
                                    continue

                            # 🔧 关键修复：检查是否为必访类型（豁免预算限制）
                            is_must_visit_type = (self.must_visit_restaurant_type is not None and 
                                                 poi_sel["cuisine"] in self.must_visit_restaurant_type)
                            
                            # 🔧 普通餐厅预算限制（必访类型豁免）
                            # 先做人均单次价格上限筛选（不豁免），再做总餐饮预算筛选（非必访类型豁免）
                            if self.restaurant_price_per_person_max is not None:
                                if poi_sel.get("price", 0) > self.restaurant_price_per_person_max + 1e-6:
                                    self.backtrack_count += 1
                                    print(f"[meal-pp] {poi_sel['name']} 人均{poi_sel.get('price',0)}元 > 限额{self.restaurant_price_per_person_max}元, skip")
                                    continue

                            # [ABLATION Safe LB] Never hard-prune on _estimated_restaurant_budget; only prune on provable safe LB
                            leg_cost_r2 = sum(t.get("cost", 0) for t in transports_sel) if isinstance(transports_sel, list) else 0
                            meal_cost_r2 = poi_sel["price"] * self.query["people_number"]
                            if self._violates_safe_lb(plan, {"restaurant": meal_cost_r2, "innercity": leg_cost_r2}, exclude_rest=poi_sel["name"]):
                                self.backtrack_count += 1
                                continue

                            if not self.too_many_backtrack:
                                # 到达时间约束
                                if self.activities_arrive_time_dict is not None:
                                    arrive_info = self.activities_arrive_time_dict.get(poi_sel["name"])
                                    if arrive_info:
                                        arrive_type, arrive_time = arrive_info
                                        if arrive_type == "early":  # 要求早于某个时间
                                            if not time_compare_if_earlier_equal(act_start_time, arrive_time):
                                                print(
                                                    f"[Constraint] Arrival for {poi_sel['name']} too late: {act_start_time} > {arrive_time}")
                                                self.backtrack_count += 1
                                                continue
                                        elif arrive_type == "late":  # 要求晚于某个时间
                                            if not time_compare_if_earlier_equal(arrive_time, act_start_time):
                                                print(
                                                    f"[Constraint] Arrival for {poi_sel['name']} too early: {act_start_time} < {arrive_time}")
                                                self.backtrack_count += 1
                                                continue

                            # 离开时间约束
                            if self.activities_leave_time_dict is not None:
                                leave_info = self.activities_leave_time_dict.get(poi_sel["name"])
                                if leave_info:
                                    leave_type, leave_time = leave_info
                                    if leave_type == "early":  # 要求早于某个时间离开
                                        if not time_compare_if_earlier_equal(act_end_time, leave_time):
                                            print(
                                                f"[Constraint] Leaving {poi_sel['name']} too late: {act_end_time} > {leave_time}")
                                            self.backtrack_count += 1
                                            continue
                                    elif leave_type == "late":  # 要求晚于某个时间离开
                                        if not time_compare_if_earlier_equal(leave_time, act_end_time):
                                            print(
                                                f"[Constraint] Leaving {poi_sel['name']} too early: {act_end_time} < {leave_time}")
                                            self.backtrack_count += 1
                                            continue
                            
                                # 🔧 修复：必访餐厅类型也豁免预算限制
                                # 预算预筛（单次用餐上限）- 但这是必访餐厅类型分支，应该放宽
                                is_must_visit_type = (self.must_visit_restaurant_type is not None and 
                                                     poi_sel["cuisine"] in self.must_visit_restaurant_type)
                                
                            # [ABLATION Safe LB] Duplicate meal-filter block removed (already checked above via safe LB)

                            # 最后一天返程可达性前瞻
                            if (current_day == self.query["days"] - 1) and ("back_transport" in poi_plan):
                                feasible = False
                                rank_bt = self.preferred_transports_ranking(
                                        query, poi_sel["name"], poi_plan["back_transport"]["From"], plan
                                )
                                for bt_mode in rank_bt:
                                    path_to_back = self.collect_innercity_transport(
                                        query["target_city"], poi_sel["name"], poi_plan["back_transport"]["From"], act_end_time, bt_mode
                                    )
                                    if isinstance(path_to_back, list):
                                        arr_bt = act_end_time if len(path_to_back) == 0 else path_to_back[-1]["end_time"]
                                        if time_compare_if_earlier_equal(arr_bt, poi_plan["back_transport"]["BeginTime"]):
                                            feasible = True
                                            break
                                if not feasible and not self.too_many_backtrack:
                                    self.backtrack_count += 1
                                    print("[lookahead] meal -> back-transport infeasible, skip")
                                    continue

                            try:
                                # 添加餐厅活动
                                plan = self.add_restaurant(
                                    plan,
                                    poi_type,
                                    poi_sel,
                                    current_day,
                                    arrived_time,
                                    transports_sel,
                                )
                                pn = poi_sel["name"]
                                pc = poi_sel["cuisine"]
                                print(f"add restaurant: {pn}, type: {pc}")
                            except:
                                self.backtrack_count += 1
                                print("add_restaurant failed, backtrack...")
                                continue

                            new_time = plan[current_day]["activities"][-1]["end_time"]  # 更新当前时间为餐厅结束时间
                            new_position = poi_sel["name"]  # 更新当前位置为餐厅名称

                            res_idx = res_info[res_info["name"] == poi_sel["name"]].index

                            self.restaurants_visiting.append(res_idx)  # 记录已访问餐厅
                            self.food_type_visiting.append(poi_sel["cuisine"])  # 记录已访问食物类型
                            self.restaurant_names_visiting.append(poi_sel["name"])

                            success, plan = self.dfs_poi(
                                query,
                                poi_plan,
                                plan,
                                new_time,
                                new_position,
                                current_day,
                            )

                            if success:
                                return True, plan

                            self.backtrack_count += 1
                            print("add_restaurant failed, backtrack...")

                            if plan[current_day]["activities"]:
                                plan[current_day]["activities"].pop()
                            if self.restaurants_visiting:
                                self.restaurants_visiting.pop()
                            if self.food_type_visiting:
                                self.food_type_visiting.pop()
                            if self.restaurant_names_visiting:
                                self.restaurant_names_visiting.pop()

                # 如果是景点
                elif poi_type == "attraction":
                    attr_info = self.memory["attractions"]
                    candidate_attr_list = attr_info.copy()

                    # 仅选择免费的景点
                    if self.only_free_attractions is not None and self.only_free_attractions:
                        candidate_attr_list = candidate_attr_list[candidate_attr_list["price"] == 0]

                    # 删除不想游览的景点
                    if self.must_not_see_attraction is not None:
                        candidate_attr_list = candidate_attr_list[
                            ~candidate_attr_list["name"].isin(self.must_not_see_attraction)]

                    # 删除不想游览的景点类型
                    if self.must_not_see_attraction_type is not None:
                        candidate_attr_list = candidate_attr_list[
                            ~candidate_attr_list["type"].isin(self.must_not_see_attraction_type)]

                    # 确保必须游览的景点在候选集中（free-only 时仅补齐免费项）
                    if self.must_see_attraction is not None:
                        for must_name in self.must_see_attraction:
                            if must_name not in candidate_attr_list["name"].values:
                                must_attr = attr_info[attr_info["name"] == must_name]
                                if not must_attr.empty:
                                    if self.only_free_attractions is not None and self.only_free_attractions:
                                        must_attr = must_attr[must_attr["price"] == 0]
                                    if not must_attr.empty:
                                        candidate_attr_list = pd.concat([candidate_attr_list, must_attr]).drop_duplicates()

                    # 确保必须游览的类型景点存在
                    if self.must_see_attraction_type is not None:
                        found_types = candidate_attr_list["type"].unique()
                        missing_types = [t for t in self.must_see_attraction_type if t not in found_types]
                        if missing_types:
                            print(f"[Warning] must see attraction type:{missing_types} is not in attraction candidates")

                    # 过滤掉已经访问过的景点
                    candidate_attr_list = candidate_attr_list.drop(index=self.attractions_visiting, errors="ignore")

                    # 根据开放时间过滤
                    candidate_attr_filtered = candidate_attr_list[
                        candidate_attr_list.apply(
                            lambda row: (
                                    time_compare_if_earlier_equal(row["opentime"], current_time) and
                                    time_compare_if_earlier_equal(current_time, row["endtime"])
                            ),
                            axis=1
                        )
                    ].copy()

                    # [ABLATION] Pool-aware attraction candidate ordering (A1: cheapest-first; C: median soft-target)
                    if "attraction" in self._pool_covered_types():
                        candidate_attr_ranked = self._rank_attractions_ablation(candidate_attr_filtered, query, current_position, plan)
                    elif (self.overall_budget is not None or self.attraction_budget is not None
                        or (self.all_satisfy is False and (self.or_has_overall_budget or self.or_has_attraction_budget))):
                        print(f"[预算模式] 按总成本(门票+交通)排序景点，当前位置: {current_position}")
                        
                        # 🔧 优化：计算总成本 = 门票总价(单价×人数) + 交通总成本
                        def calculate_total_cost(row):
                            """计算总成本 = 门票总价 + 交通总成本"""
                            try:
                                # 门票总成本 = 单价 × 人数
                                ticket_price = row["price"] if pd.notna(row["price"]) else 0
                                ticket_total = ticket_price * query.get("people_number", 1)
                                
                                # 交通总成本（已经是总成本，包含人数因素）
                                transport_total_cost = self.estimate_min_transport_cost(query, current_position, row["name"])
                                
                                return ticket_total + transport_total_cost
                            except Exception:
                                ticket_price = row["price"] if pd.notna(row["price"]) else 0
                                return ticket_price * query.get("people_number", 1)
                        
                        def safe_distance(row):
                            try:
                                dist = self.calculate_distance(query, current_position, row["name"])
                                if dist is None:
                                    return 999.0
                                elif isinstance(dist, (int, float)):
                                    return float(dist)
                                else:
                                    return 999.0
                            except Exception:
                                return 999.0
                        
                        # 计算总成本和距离
                        candidate_attr_filtered["total_cost"] = candidate_attr_filtered.apply(calculate_total_cost, axis=1)
                        candidate_attr_filtered["distance"] = candidate_attr_filtered.apply(safe_distance, axis=1)
                        
                        # 🔧 过滤>30km的超远景点（避免taxi费用过高）
                        MAX_REASONABLE_DISTANCE = 30.0
                        far_count = len(candidate_attr_filtered[candidate_attr_filtered["distance"] > MAX_REASONABLE_DISTANCE])
                        if far_count > 0:
                            print(f"[距离过滤] 过滤{far_count}个超远景点(>{MAX_REASONABLE_DISTANCE}km)，避免taxi费用失控")
                            candidate_attr_filtered_by_dist = candidate_attr_filtered[candidate_attr_filtered["distance"] <= MAX_REASONABLE_DISTANCE].copy()
                        else:
                            candidate_attr_filtered_by_dist = candidate_attr_filtered.copy()
                        
                        if candidate_attr_filtered_by_dist.empty:
                            print("[距离过滤] 警告：所有景点都>30km，保留最近的3个")
                            candidate_attr_ranked = candidate_attr_filtered.nsmallest(3, "distance").reset_index(drop=True)
                        else:
                            # 🔧 关键改进：按总成本排序，而不是只看门票价格
                            candidate_attr_ranked = candidate_attr_filtered_by_dist.sort_values(by="total_cost").reset_index(drop=True)
                        
                        # 调试信息：显示前5个候选景点的成本（{query.get('people_number', 1)}人）
                        if len(candidate_attr_ranked) > 0 and self.debug:
                            people_num = query.get('people_number', 1)
                            print(f"  前5个候选景点（按总成本，{people_num}人）:")
                            for idx, row in candidate_attr_ranked.head(5).iterrows():
                                ticket_total = row['price'] * people_num
                                transport_total = row['total_cost'] - ticket_total
                                print(f"    {idx+1}. {row['name']}: 门票{ticket_total:.1f}元({row['price']:.1f}×{people_num}) + 交通{transport_total:.1f}元 = 总计{row['total_cost']:.1f}元 (距离{row['distance']:.1f}km)")
                    else:
                        print("sorted by distance")
                        # 根据current_position计算距离景点的距离并排序
                        # 🔧 修复：确保calculate_distance返回标量值
                        def safe_distance(row):
                            try:
                                dist = self.calculate_distance(query, current_position, row["name"])
                                if dist is None:
                                    return 999.0
                                elif isinstance(dist, (int, float)):
                                    return float(dist)
                                else:
                                    return 999.0
                            except Exception:
                                return 999.0
                        
                        candidate_attr_filtered["distance"] = candidate_attr_filtered.apply(safe_distance, axis=1)
                        
                        # 🔧 机场/车站特殊处理：如果从交通枢纽出发且预算紧张，优先选择近距离景点
                        if self.innercity_budget is not None and ("机场" in current_position or "站" in current_position):
                            # 检测是否是第一次从交通枢纽出发
                            if len(self.attraction_names_visiting) == 0:
                                print(f"[机场/车站] 从{current_position}出发，预算紧张，优先选择<10km景点")
                                # 优先选择10km内的景点
                                near_candidates = candidate_attr_filtered[candidate_attr_filtered["distance"] <= 10.0]
                                if not near_candidates.empty:
                                    candidate_attr_ranked = near_candidates.sort_values(by="distance").reset_index(drop=True)
                                    print(f"  → 找到{len(near_candidates)}个10km内景点")
                                else:
                                    # 如果10km内没有景点，仍然按距离排序，但会给出警告
                                    print(f"  → 警告：10km内无景点，可能导致预算耗尽")
                                    candidate_attr_ranked = candidate_attr_filtered.sort_values(by="distance").reset_index(drop=True)
                            else:
                                candidate_attr_ranked = candidate_attr_filtered.sort_values(by="distance").reset_index(drop=True)
                        else:
                            candidate_attr_ranked = candidate_attr_filtered.sort_values(by="distance").reset_index(
                                drop=True)
                        
                        # 🔧 新增：预算紧张时，限制景点选择范围
                        if self.innercity_budget is not None:
                            current_cost = self.get_current_innercity_cost(plan)
                            remaining_budget = self.innercity_budget - current_cost
                            people_count = self.query["people_number"]
                            
                            # 如果剩余预算不足，只选择非常近的景点
                            if remaining_budget < 20.0 * people_count:  # 不足20元/人
                                print(f"[预算限制] 剩余预算{remaining_budget:.1f}元不足，只选择<3km景点")
                                close_candidates = candidate_attr_ranked[candidate_attr_ranked["distance"] <= 3.0]
                                if not close_candidates.empty:
                                    candidate_attr_ranked = close_candidates.reset_index(drop=True)
                                    print(f"  → 限制为{len(close_candidates)}个3km内景点")
                                else:
                                    print(f"  → 警告：3km内无景点，可能无法继续")

                    # 检查时间段
                    stage = 0
                    
                    # 🔧 优先必访景点：如果还有未完成的必访景点，优先安排景点而非吃饭
                    has_unfinished_must_attraction = False
                    if self.must_see_attraction is not None:
                        unvisited = [a for a in self.must_see_attraction if a not in self.attraction_names_visiting]
                        has_unfinished_must_attraction = len(unvisited) > 0
                    
                    # 第一天晚到（14:00后）的情况
                    if current_day == 0 and time_compare_if_earlier_equal("14:00", current_time) and "dinner" in candidates_type:
                        if has_unfinished_must_attraction:
                            stage = 0  # 有必访景点未完成，优先景点
                        else:
                            stage = 2  # 否则优先吃饭
                    elif "lunch" in candidates_type and "dinner" in candidates_type:
                        stage = 1
                    elif "lunch" not in candidates_type and "dinner" in candidates_type:
                        if has_unfinished_must_attraction:
                            stage = 0  # 有必访景点未完成，优先景点
                        else:
                            stage = 2
                    # elif "lunch" not in candidates_type and "dinner" not in candidates_type:
                    #     stage = 3

                    n = 30  # 选取前 n 个景点

                    must_candidates = pd.DataFrame()
                    if self.must_see_attraction is not None:
                        for must_name in self.must_see_attraction:
                            if must_name in self.attractions_visiting:
                                continue
                            must_attr = attr_info[attr_info["name"] == must_name]
                            if not must_attr.empty:
                                must_candidates = pd.concat([must_candidates, must_attr]).drop_duplicates()

                    if not must_candidates.empty:
                        must_candidates = must_candidates.copy()
                        must_candidates["open_duration"] = must_candidates.apply(
                            lambda row: get_time_delta(row["opentime"], row["endtime"]),
                            axis=1
                        )
                        must_candidates = must_candidates.sort_values(by="open_duration", ascending=True).reset_index(drop=True)

                    must_type_candidates = pd.DataFrame()
                    if self.must_see_attraction_type is not None:
                        for must_type in self.must_see_attraction_type:
                            if must_type in self.spot_type_visiting:
                                continue
                            # 🔧 修复：从已筛选的候选中选择，而不是从全部景点
                            must_attr = candidate_attr_ranked[candidate_attr_ranked["type"] == must_type]
                            if not must_attr.empty:
                                must_type_candidates = pd.concat([must_type_candidates, must_attr]).drop_duplicates()

                    top_candidates = candidate_attr_ranked.iloc[
                                     :min(n, len(candidate_attr_ranked))].copy()


                    flag = True
                    if self.must_see_attraction is not None:
                        temp_cons = {"must_see_attraction": self.must_see_attraction}
                        flag, _ = self.check_constraint(plan, temp_cons)
                    if not flag:
                        for _, poi_sel in must_candidates.iterrows():
                            # free-only: 跳过收费景点
                            if getattr(self, "only_free_attractions", None) and int(poi_sel.get("price", 0)) > 0:
                                continue
                            if poi_sel["name"] in self.attraction_names_visiting:
                                continue
                            # 顺序约束前置过滤：若候选是顺序中的后项，且前项尚未完成，则跳过该候选
                            try:
                                ordered = getattr(self, 'attraction_visit_order', None)
                                if isinstance(ordered, list) and len(ordered) >= 2 and poi_sel["name"] in ordered:
                                    done_names = set()
                                    for d in plan:
                                        for act in d.get("activities", []):
                                            if act.get("type") in {"attraction", "lunch", "dinner"}:
                                                nm = act.get("position")
                                                if isinstance(nm, str):
                                                    done_names.add(nm)
                                    idx = ordered.index(poi_sel["name"])
                                    prior = set(ordered[:idx])
                                    if not prior.issubset(done_names):
                                        # 尚未完成前序目标，跳过该候选
                                        continue
                            except Exception:
                                pass
                            print(f"lookahead to add attraction, candidate: {poi_sel['name']}")
                            # 临时添加至计划中，更新当前地点和时间
                            transports_ranking = self.innercity_transports_ranking
                            if self.transport_rules_by_distance is not None:
                                temp_distance = self.calculate_distance(query, current_position, poi_sel["name"])
                                transports_ranking = self.get_transport_by_distance(temp_distance)
                            # 遍历市内交通类型
                            for trans_type_sel in transports_ranking:
                                self.search_nodes += 1
                                # 收集市内交通选项，从当前位置到景点
                                transports_sel = self.collect_innercity_transport(
                                    query["target_city"],
                                    current_position,
                                    poi_sel["name"],
                                    current_time,
                                    trans_type_sel,
                                )
                                if not isinstance(transports_sel, list):
                                    self.backtrack_count += 1
                                    print("inner-city transport error, backtrack...")
                                    continue

                                if len(transports_sel) == 0:
                                    arrived_time = current_time
                                else:
                                    arrived_time = transports_sel[-1]["end_time"]

                                # 🆕 预判机制：最后一天添加景点前，预判能否赶上返程
                                if current_day == query["days"] - 1 and "back_transport" in poi_plan:
                                    can_catch = self._can_catch_return_after_poi(
                                        query, current_time, current_position, 
                                        poi_sel["name"], poi_sel.get("position", poi_sel["name"]),
                                        poi_plan["back_transport"]
                                    )
                                    if not can_catch:
                                        uid = self.query.get("uid", query.get("uid", ""))
                                        prefix = f"[UID {uid}] " if uid != "" else ""
                                        print(prefix + f"[预判] 添加景点'{poi_sel['name']}'后无法赶上返程{poi_plan['back_transport']['BeginTime']}，跳过")
                                        self.backtrack_count += 1
                                        continue  # 跳过这个景点，尝试下一个

                                opentime, endtime = (
                                    poi_sel["opentime"],
                                    poi_sel["endtime"],
                                )

                                # it is closed ...
                                if time_compare_if_earlier_equal(endtime, arrived_time):
                                    self.backtrack_count += 1
                                    print(
                                        f"{poi_sel['name']} closed at {endtime}, start time: {current_time}, arrival time: {arrived_time}, backtrack...")
                                    continue

                                backtrack_flag = False
                                if self.transport_rules_by_distance is not None:
                                    distance = 0
                                    for transport in transports_sel:
                                        if transport["mode"] is not None:
                                            distance += transport.get("distance", 0)
                                    if len(transports_sel) == 3:
                                        mode = transports_sel[1]["mode"]
                                    elif len(transports_sel) == 1:
                                        mode = transports_sel[0]["mode"]
                                    for rule in self.transport_rules_by_distance:
                                        if rule["min_distance"] is not None:
                                            if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                        if rule["max_distance"] is not None:
                                            if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                if backtrack_flag and not self.too_many_backtrack:
                                    self.backtrack_count += 1
                                    continue

                                # 确定活动开始时间,如果到达早于开放时间，则从开放时间开始
                                if time_compare_if_earlier_equal(arrived_time, opentime):
                                    act_start_time = opentime
                                else:
                                    act_start_time = arrived_time

                                # 选择景点游览时间
                                poi_time = 90
                                # 计算活动结束时间
                                act_end_time = add_time_delta(act_start_time, poi_time)
                                # 如果结束时间超过景点关闭时间，则截断为关闭时间
                                if time_compare_if_earlier_equal(endtime, act_end_time):
                                    act_end_time = endtime

                                if not self.too_many_backtrack:
                                    # 到达时间约束
                                    if self.activities_arrive_time_dict is not None:
                                        arrive_info = self.activities_arrive_time_dict.get(poi_sel["name"])
                                        if arrive_info:
                                            arrive_type, arrive_time = arrive_info
                                            if arrive_type == "early":  # 要求早于某个时间
                                                if not time_compare_if_earlier_equal(act_start_time, arrive_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too late: {act_start_time} > {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif arrive_type == "late":  # 要求晚于某个时间
                                                if not time_compare_if_earlier_equal(arrive_time, act_start_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too early: {act_start_time} < {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                    # 离开时间约束
                                    if self.activities_leave_time_dict is not None:
                                        leave_info = self.activities_leave_time_dict.get(poi_sel["name"])
                                        if leave_info:
                                            leave_type, leave_time = leave_info
                                            if leave_type == "early":  # 要求早于某个时间离开
                                                if not time_compare_if_earlier_equal(act_end_time, leave_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too late: {act_end_time} > {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif leave_type == "late":  # 要求晚于某个时间离开
                                                if not time_compare_if_earlier_equal(leave_time, act_end_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too early: {act_end_time} < {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                flag = False
                                if stage == 1:
                                    if time_compare_if_earlier_equal(act_end_time, "12:00"):
                                        flag = True

                                if stage == 2:
                                    if time_compare_if_earlier_equal(act_end_time, "19:00"):
                                        flag = True

                                if stage == 0 or stage == 3:
                                    flag = True

                                if not flag:
                                    continue

                                try:
                                    # visit-period enforcement (must candidates)
                                    try:
                                        period_req = None
                                        if getattr(self, 'activities_visit_period_dict', None):
                                            period_req = self.activities_visit_period_dict.get(poi_sel["name"]) if isinstance(self.activities_visit_period_dict, dict) else None
                                        if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                            req_start, req_end = period_req[0], period_req[1]
                                            if not time_compare_if_earlier_equal(act_start_time, req_start):
                                                raise Exception("visit period start too late")
                                            if time_compare_if_earlier_equal(act_end_time, req_end):
                                                if time_compare_if_earlier_equal(req_end, endtime):
                                                    act_end_time = req_end
                                                else:
                                                    raise Exception("visit period end beyond closing")
                                    except Exception:
                                        raise
                                    plan[current_day]["activities"] = self.add_poi(
                                        activities=plan[current_day]["activities"],
                                        position=poi_sel["name"],
                                        poi_type=poi_type,
                                        price=int(poi_sel["price"]),
                                        cost=int(poi_sel["price"]) * self.query["people_number"],
                                        start_time=act_start_time,
                                        end_time=act_end_time,
                                        innercity_transports=transports_sel,
                                    )
                                    # 设置门票数量
                                    plan[current_day]["activities"][-1]["tickets"] = (
                                        self.query["people_number"]
                                    )
                                except Exception:
                                    self.backtrack_count += 1
                                    print("only_free_attractions: skip paid attraction (lookahead must)")
                                    continue

                                pn = poi_sel["name"]
                                pc = poi_sel["type"]
                                if transports_sel:
                                    for seg in transports_sel:
                                        print(f"[innercity] {seg.get('mode')} {seg.get('start')} -> {seg.get('end')}  {seg.get('start_time')}~{seg.get('end_time')}  cost={seg.get('cost')}")
                                print(f"add attraction: {pn}, type: {pc}")

                                new_time = act_end_time  # 更新当前时间为活动结束时间
                                new_position = poi_sel["name"]  # 更新当前位置为景点名称

                                attr_idx = attr_info[attr_info["name"] == poi_sel["name"]].index

                                self.attractions_visiting.append(attr_idx)  # 记录已访问景点
                                self.spot_type_visiting.append(poi_sel["type"])  # 记录已访问景点类型
                                self.attraction_names_visiting.append(poi_sel["name"])  # 记录已访问景点名称

                                success, plan = self.dfs_poi(
                                    query,
                                    poi_plan,
                                    plan,
                                    new_time,
                                    new_position,
                                    current_day,
                                )

                                if success:
                                    return True, plan

                                self.backtrack_count += 1
                                print("add_attraction failed, backtrack...")

                                if plan[current_day]["activities"]:
                                    plan[current_day]["activities"].pop()
                                if self.attractions_visiting:
                                    self.attractions_visiting.pop()
                                if self.spot_type_visiting:
                                    self.spot_type_visiting.pop()
                                if self.attraction_names_visiting:
                                    self.attraction_names_visiting.pop()

                    flag = True
                    if self.must_see_attraction_type is not None:
                        temp_cons = {"must_see_attraction_type": self.must_see_attraction_type}
                        flag, _ = self.check_constraint(plan, temp_cons)
                    if not flag:
                        for _, poi_sel in must_type_candidates.iterrows():
                            if poi_sel["name"] in self.attraction_names_visiting:
                                continue
                            # 顺序约束前置过滤
                            try:
                                ordered = getattr(self, 'attraction_visit_order', None)
                                if isinstance(ordered, list) and len(ordered) >= 2 and poi_sel["name"] in ordered:
                                    done_names = set()
                                    for d in plan:
                                        for act in d.get("activities", []):
                                            if act.get("type") in {"attraction", "lunch", "dinner"}:
                                                nm = act.get("position")
                                                if isinstance(nm, str):
                                                    done_names.add(nm)
                                    idx = ordered.index(poi_sel["name"])
                                    prior = set(ordered[:idx])
                                    if not prior.issubset(done_names):
                                        continue
                            except Exception:
                                pass
                            # 【修复】放宽类型去重限制
                            # if poi_sel["type"] in self.spot_type_visiting:
                            #     continue
                            print(f"lookahead to add attraction, candidate: {poi_sel['name']}")
                            # 临时添加至计划中，更新当前地点和时间
                            transports_ranking = self.innercity_transports_ranking
                            if self.transport_rules_by_distance is not None:
                                temp_distance = self.calculate_distance(query, current_position, poi_sel["name"])
                                transports_ranking = self.get_transport_by_distance(temp_distance)
                            # 遍历市内交通类型
                            for trans_type_sel in transports_ranking:
                                self.search_nodes += 1
                                # 收集市内交通选项，从当前位置到景点
                                transports_sel = self.collect_innercity_transport(
                                    query["target_city"],
                                    current_position,
                                    poi_sel["name"],
                                    current_time,
                                    trans_type_sel,
                                )
                                if not isinstance(transports_sel, list):
                                    self.backtrack_count += 1
                                    print("inner-city transport error, backtrack...")
                                    continue

                                if len(transports_sel) == 0:
                                    arrived_time = current_time
                                else:
                                    arrived_time = transports_sel[-1]["end_time"]

                                # 🆕 预判机制：最后一天添加景点前，预判能否赶上返程
                                if current_day == query["days"] - 1 and "back_transport" in poi_plan:
                                    can_catch = self._can_catch_return_after_poi(
                                        query, current_time, current_position, 
                                        poi_sel["name"], poi_sel.get("position", poi_sel["name"]),
                                        poi_plan["back_transport"]
                                    )
                                    if not can_catch:
                                        uid = self.query.get("uid", query.get("uid", ""))
                                        prefix = f"[UID {uid}] " if uid != "" else ""
                                        print(prefix + f"[预判] 添加景点'{poi_sel['name']}'后无法赶上返程{poi_plan['back_transport']['BeginTime']}，跳过")
                                        self.backtrack_count += 1
                                        continue  # 跳过这个景点，尝试下一个

                                opentime, endtime = (
                                    poi_sel["opentime"],
                                    poi_sel["endtime"],
                                )

                                # it is closed ...
                                if time_compare_if_earlier_equal(endtime, arrived_time):
                                    self.backtrack_count += 1
                                    print(
                                        f"{poi_sel['name']} closed at {endtime}, start time: {current_time}, arrival time: {arrived_time}, backtrack...")
                                    continue

                                backtrack_flag = False
                                if self.transport_rules_by_distance is not None:
                                    distance = 0
                                    for transport in transports_sel:
                                        if transport["mode"] is not None:
                                            distance += transport.get("distance", 0)
                                    if len(transports_sel) == 3:
                                        mode = transports_sel[1]["mode"]
                                    elif len(transports_sel) == 1:
                                        mode = transports_sel[0]["mode"]
                                    for rule in self.transport_rules_by_distance:
                                        if rule["min_distance"] is not None:
                                            if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                        if rule["max_distance"] is not None:
                                            if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                if backtrack_flag and not self.too_many_backtrack:
                                    self.backtrack_count += 1
                                    continue

                                # 确定活动开始时间,如果到达早于开放时间，则从开放时间开始
                                if time_compare_if_earlier_equal(arrived_time, opentime):
                                    act_start_time = opentime
                                else:
                                    act_start_time = arrived_time

                                # 选择景点游览时间
                                poi_time = 90
                                # 计算活动结束时间
                                act_end_time = add_time_delta(act_start_time, poi_time)
                                # 如果结束时间超过景点关闭时间，则截断为关闭时间
                                if time_compare_if_earlier_equal(endtime, act_end_time):
                                    act_end_time = endtime

                                if not self.too_many_backtrack:
                                    # 到达时间约束
                                    if self.activities_arrive_time_dict is not None:
                                        arrive_info = self.activities_arrive_time_dict.get(poi_sel["name"])
                                        if arrive_info:
                                            arrive_type, arrive_time = arrive_info
                                            if arrive_type == "early":  # 要求早于某个时间
                                                if not time_compare_if_earlier_equal(act_start_time, arrive_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too late: {act_start_time} > {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif arrive_type == "late":  # 要求晚于某个时间
                                                if not time_compare_if_earlier_equal(arrive_time, act_start_time):
                                                    print(
                                                        f"[Constraint] Arrival for {poi_sel['name']} too early: {act_start_time} < {arrive_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                    # 离开时间约束
                                    if self.activities_leave_time_dict is not None:
                                        leave_info = self.activities_leave_time_dict.get(poi_sel["name"])
                                        if leave_info:
                                            leave_type, leave_time = leave_info
                                            if leave_type == "early":  # 要求早于某个时间离开
                                                if not time_compare_if_earlier_equal(act_end_time, leave_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too late: {act_end_time} > {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue
                                            elif leave_type == "late":  # 要求晚于某个时间离开
                                                if not time_compare_if_earlier_equal(leave_time, act_end_time):
                                                    print(
                                                        f"[Constraint] Leaving {poi_sel['name']} too early: {act_end_time} < {leave_time}")
                                                    self.backtrack_count += 1
                                                    continue

                                flag = False
                                if stage == 1:
                                    if time_compare_if_earlier_equal(act_end_time, "12:00"):
                                        flag = True

                                if stage == 2:
                                    if time_compare_if_earlier_equal(act_end_time, "19:00"):
                                        flag = True

                                if stage == 0 or stage == 3:
                                    flag = True

                                if not flag:
                                    continue

                                try:
                                    # visit-period enforcement (top candidates)
                                    try:
                                        period_req = None
                                        if getattr(self, 'activities_visit_period_dict', None):
                                            period_req = self.activities_visit_period_dict.get(poi_sel["name"]) if isinstance(self.activities_visit_period_dict, dict) else None
                                        if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                                            req_start, req_end = period_req[0], period_req[1]
                                            if not time_compare_if_earlier_equal(act_start_time, req_start):
                                                raise Exception("visit period start too late")
                                            if time_compare_if_earlier_equal(act_end_time, req_end):
                                                if time_compare_if_earlier_equal(req_end, endtime):
                                                    act_end_time = req_end
                                                else:
                                                    raise Exception("visit period end beyond closing")
                                    except Exception:
                                        raise
                                    plan[current_day]["activities"] = self.add_poi(
                                        activities=plan[current_day]["activities"],
                                        position=poi_sel["name"],
                                        poi_type=poi_type,
                                        price=int(poi_sel["price"]),
                                        cost=int(poi_sel["price"]) * self.query["people_number"],
                                        start_time=act_start_time,
                                        end_time=act_end_time,
                                        innercity_transports=transports_sel,
                                    )
                                    # 设置门票数量
                                    plan[current_day]["activities"][-1]["tickets"] = (
                                        self.query["people_number"]
                                    )
                                except Exception:
                                    self.backtrack_count += 1
                                    print("only_free_attractions: skip paid attraction (lookahead top)")
                                    continue

                                pn = poi_sel["name"]
                                pc = poi_sel["type"]
                                print(f"add attraction: {pn}, type: {pc}")

                                new_time = act_end_time  # 更新当前时间为活动结束时间
                                new_position = poi_sel["name"]  # 更新当前位置为景点名称

                                attr_idx = attr_info[attr_info["name"] == poi_sel["name"]].index

                                self.attractions_visiting.append(attr_idx)  # 记录已访问景点
                                self.spot_type_visiting.append(poi_sel["type"])  # 记录已访问景点类型
                                self.attraction_names_visiting.append(poi_sel["name"])  # 记录已访问景点名称

                                success, plan = self.dfs_poi(
                                    query,
                                    poi_plan,
                                    plan,
                                    new_time,
                                    new_position,
                                    current_day,
                                )

                                if success:
                                    return True, plan

                                self.backtrack_count += 1
                                print("add_attraction failed, backtrack...")

                                plan[current_day]["activities"].pop()
                                self.attractions_visiting.pop()
                                self.spot_type_visiting.pop()
                                self.attraction_names_visiting.pop()

                    for _, poi_sel in top_candidates.iterrows():
                        # free-only: 跳过收费景点
                        if getattr(self, "only_free_attractions", None) and int(poi_sel.get("price", 0)) > 0:
                            continue
                        if poi_sel["name"] in self.attraction_names_visiting:
                            continue
                        # 顺序约束前置过滤
                        try:
                            ordered = getattr(self, 'attraction_visit_order', None)
                            if isinstance(ordered, list) and len(ordered) >= 2 and poi_sel["name"] in ordered:
                                done_names = set()
                                for d in plan:
                                    for act in d.get("activities", []):
                                        if act.get("type") in {"attraction", "lunch", "dinner"}:
                                            nm = act.get("position")
                                            if isinstance(nm, str):
                                                done_names.add(nm)
                                idx = ordered.index(poi_sel["name"])
                                prior = set(ordered[:idx])
                                if not prior.issubset(done_names):
                                    continue
                        except Exception:
                            pass
                        # 【修复】放宽类型去重限制，允许访问多个同类型景点
                        # 原逻辑：访问过"商业街区"后不再访问任何商业街区
                        # 新逻辑：允许访问不同的同类型景点（只去重名称）
                        # if poi_sel["type"] in self.spot_type_visiting:
                        #     continue
                        # 夜间禁用lookahead，避免继续扩展夜景导致回不去酒店
                        if self.innercity_budget is not None and time_compare_if_earlier_equal("19:30", current_time):
                            continue
                        print(f"lookahead to add attraction, candidate: {poi_sel['name']}")
                        # 临时添加至计划中，更新当前地点和时间
                        # 有市内预算时，优先步行，其次地铁，最后出租；否则用距离规则
                        if self.innercity_budget is not None:
                            transports_ranking = ["walk", "metro", "taxi"]
                        else:
                            transports_ranking = self.innercity_transports_ranking
                            if self.transport_rules_by_distance is not None:
                                temp_distance = self.calculate_distance(query, current_position, poi_sel["name"])
                                transports_ranking = self.get_transport_by_distance(temp_distance)
                        if self.innercity_budget is not None:
                            transports_ranking = ["walk", "metro", "taxi"]
                        else:
                            transports_ranking = self.innercity_transports_ranking
                            if self.transport_rules_by_distance is not None:
                                temp_distance = self.calculate_distance(query, current_position, poi_sel["name"])
                                transports_ranking = self.get_transport_by_distance(temp_distance)
                        if self.innercity_budget is not None:
                            transports_ranking = ["walk", "metro", "taxi"]
                        else:
                            transports_ranking = self.innercity_transports_ranking
                            if self.transport_rules_by_distance is not None:
                                temp_distance = self.calculate_distance(query, current_position, poi_sel["name"])
                                transports_ranking = self.get_transport_by_distance(temp_distance)
                        # 遍历市内交通类型
                        for trans_type_sel in transports_ranking:
                            self.search_nodes += 1
                            # 收集市内交通选项，从当前位置到景点
                            transports_sel = self.collect_innercity_transport(
                                query["target_city"],
                                current_position,
                                poi_sel["name"],
                                current_time,
                                trans_type_sel,
                            )
                            if not isinstance(transports_sel, list):
                                self.backtrack_count += 1
                                print("inner-city transport error, backtrack...")
                                continue

                            if len(transports_sel) == 0:
                                arrived_time = current_time
                            else:
                                arrived_time = transports_sel[-1]["end_time"]

                            opentime, endtime = (
                                poi_sel["opentime"],
                                poi_sel["endtime"],
                            )

                            # it is closed ...
                            if time_compare_if_earlier_equal(endtime, arrived_time):
                                self.backtrack_count += 1
                                print(
                                    f"{poi_sel['name']} closed at {endtime}, start time: {current_time}, arrival time: {arrived_time}, backtrack...")
                                continue

                            backtrack_flag = False
                            if self.transport_rules_by_distance is not None:
                                distance = 0
                                for transport in transports_sel:
                                    if transport["mode"] is not None:
                                        distance += transport.get("distance", 0)
                                    if len(transports_sel) == 3:
                                        mode = transports_sel[1]["mode"]
                                    elif len(transports_sel) == 1:
                                        mode = transports_sel[0]["mode"]
                                    for rule in self.transport_rules_by_distance:
                                        if rule["min_distance"] is not None:
                                            if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                                        if rule["max_distance"] is not None:
                                            if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                                print("backtrack")
                                                backtrack_flag = True
                            if backtrack_flag and not self.too_many_backtrack:
                                self.backtrack_count += 1
                                continue

                            # 确定活动开始时间,如果到达早于开放时间，则从开放时间开始
                            if time_compare_if_earlier_equal(arrived_time, opentime):
                                act_start_time = opentime
                            else:
                                act_start_time = arrived_time

                            # 选择景点游览时间
                            poi_time = 90
                            # 计算活动结束时间
                            act_end_time = add_time_delta(act_start_time, poi_time)
                            # 如果结束时间超过景点关闭时间，则截断为关闭时间
                            if time_compare_if_earlier_equal(endtime, act_end_time):
                                act_end_time = endtime

                            if not self.too_many_backtrack:
                                # 到达时间约束
                                if self.activities_arrive_time_dict is not None:
                                    arrive_info = self.activities_arrive_time_dict.get(poi_sel["name"])
                                    if arrive_info:
                                        arrive_type, arrive_time = arrive_info
                                        if arrive_type == "early":  # 要求早于某个时间
                                            if not time_compare_if_earlier_equal(act_start_time, arrive_time):
                                                print(
                                                    f"[Constraint] Arrival for {poi_sel['name']} too late: {act_start_time} > {arrive_time}")
                                                self.backtrack_count += 1
                                                continue
                                        elif arrive_type == "late":  # 要求晚于某个时间
                                            if not time_compare_if_earlier_equal(arrive_time, act_start_time):
                                                print(
                                                    f"[Constraint] Arrival for {poi_sel['name']} too early: {act_start_time} < {arrive_time}")
                                                self.backtrack_count += 1
                                                continue

                                # 离开时间约束
                                if self.activities_leave_time_dict is not None:
                                    leave_info = self.activities_leave_time_dict.get(poi_sel["name"])
                                    if leave_info:
                                        leave_type, leave_time = leave_info
                                        if leave_type == "early":  # 要求早于某个时间离开
                                            if not time_compare_if_earlier_equal(act_end_time, leave_time):
                                                print(
                                                    f"[Constraint] Leaving {poi_sel['name']} too late: {act_end_time} > {leave_time}")
                                                self.backtrack_count += 1
                                                continue
                                        elif leave_type == "late":  # 要求晚于某个时间离开
                                            if not time_compare_if_earlier_equal(leave_time, act_end_time):
                                                print(
                                                    f"[Constraint] Leaving {poi_sel['name']} too early: {act_end_time} < {leave_time}")
                                                self.backtrack_count += 1
                                                continue

                            flag = False
                            if stage == 1:
                                if time_compare_if_earlier_equal(act_end_time, "12:00"):
                                    flag = True

                            if stage == 2:
                                if time_compare_if_earlier_equal(act_end_time, "19:00"):
                                    flag = True

                            if stage == 0 or stage == 3:
                                flag = True

                            if not flag:
                                continue

                            # [ABLATION Safe LB] Prune attraction if provably exceeding any pool/budget
                            leg_cost_a3 = sum(t.get("cost", 0) for t in transports_sel) if isinstance(transports_sel, list) else 0
                            attr_cost_a3 = int(poi_sel["price"]) * self.query["people_number"]
                            if self._violates_safe_lb(plan, {"attraction": attr_cost_a3, "innercity": leg_cost_a3}, exclude_attr=poi_sel["name"]):
                                self.backtrack_count += 1
                                continue

                            plan[current_day]["activities"] = self.add_poi(
                                activities=plan[current_day]["activities"],
                                position=poi_sel["name"],
                                poi_type=poi_type,
                                price=int(poi_sel["price"]),
                                cost=int(poi_sel["price"])
                                     * self.query["people_number"],
                                start_time=act_start_time,
                                end_time=act_end_time,
                                innercity_transports=transports_sel,
                            )
                            # 设置门票数量
                            plan[current_day]["activities"][-1]["tickets"] = (
                                self.query["people_number"]
                            )

                            pn = poi_sel["name"]
                            pc = poi_sel["type"]
                            # 打印市内交通段，便于排障
                            if transports_sel:
                                for seg in transports_sel:
                                    print(f"[innercity] {seg.get('mode')} {seg.get('start')} -> {seg.get('end')}  {seg.get('start_time')}~{seg.get('end_time')}  cost={seg.get('cost')}")
                            print(f"add attraction: {pn}, type: {pc}")

                            new_time = act_end_time  # 更新当前时间为活动结束时间
                            new_position = poi_sel["name"]  # 更新当前位置为景点名称

                            attr_idx = attr_info[attr_info["name"] == poi_sel["name"]].index

                            self.attractions_visiting.append(attr_idx)  # 记录已访问景点
                            self.spot_type_visiting.append(poi_sel["type"])  # 记录已访问景点类型
                            self.attraction_names_visiting.append(poi_sel["name"])  # 记录已访问景点名称

                            success, plan = self.dfs_poi(
                                query,
                                poi_plan,
                                plan,
                                new_time,
                                new_position,
                                current_day,
                            )

                            if success:
                                return True, plan

                            self.backtrack_count += 1
                            print("add_attraction failed, backtrack...")

                            plan[current_day]["activities"].pop()
                            self.attractions_visiting.pop()
                            self.spot_type_visiting.pop()
                            self.attraction_names_visiting.pop()

                # 如果是旅行的最后一天
                if current_day == query["days"] - 1:

                    # go back

                    if len(plan) < current_day + 1:
                        plan.append({"day": current_day + 1, "activities": []})
                    self.search_nodes += 1
                    # 获取市内交通排名（距离启发/规则）
                    transports_ranking = self.preferred_transports_ranking(
                        query, current_position, poi_plan["back_transport"]["From"], plan
                    )
                    # 遍历市内交通类型
                    transport_found = False  # 🔧 新增：标记是否找到可行交通方式
                    for trans_type_sel in transports_ranking:
                        self.search_nodes += 1
                        # 收集市内交通选项，从当前位置到返程交通的出发地
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "last day, collecting innercity transport to back-transport")
                        transports_sel = self.collect_innercity_transport(
                            query["target_city"],
                            current_position,
                            poi_plan["back_transport"]["From"],
                            current_time,
                            trans_type_sel,
                        )
                        if not isinstance(transports_sel, list):
                            self.backtrack_count += 1
                            print("inner-city transport error, backtrack...")
                            continue

                        if len(transports_sel) == 0:
                            arrived_time = current_time
                        else:
                            arrived_time = transports_sel[-1]["end_time"]

                        if not self.too_many_backtrack:
                            if not time_compare_if_earlier_equal(arrived_time, poi_plan["back_transport"]["BeginTime"]):
                                self.backtrack_count += 1
                                uid = self.query.get("uid", query.get("uid", ""))
                                prefix = f"[UID {uid}] " if uid != "" else ""
                                print(prefix + f"Fail to catch the back transport (到达{arrived_time} > 发车{poi_plan['back_transport']['BeginTime']})")
                                continue

                        backtrack_flag = False
                        if self.transport_rules_by_distance is not None:
                            distance = 0
                            for transport in transports_sel:
                                if transport["mode"] is not None:
                                    distance += transport.get("distance", 0)
                            if len(transports_sel) == 3:
                                mode = transports_sel[1]["mode"]
                            elif len(transports_sel) == 1:
                                mode = transports_sel[0]["mode"]
                            for rule in self.transport_rules_by_distance:
                                if rule["min_distance"] is not None:
                                    if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                        print("backtrack")
                                        backtrack_flag = True
                                if rule["max_distance"] is not None:
                                    if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                        print("backtrack")
                                        backtrack_flag = True
                        if backtrack_flag and not self.too_many_backtrack:
                            self.backtrack_count += 1
                            continue
                        
                        # 🔧 找到可行交通方式，标记成功并跳出循环
                        transport_found = True
                        break
                    
                    # 🔧 新增：检查是否找到可行交通方式
                    if not transport_found:
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "All transport modes failed to catch back transport, backtrack...")
                        self.backtrack_count += 1
                        return False, plan

                    # 添加返程城际交通活动
                    plan[current_day]["activities"] = self.add_intercity_transport(
                        plan[current_day]["activities"],
                        poi_plan["back_transport"],
                        innercity_transports=transports_sel,
                        tickets=self.query["people_number"],
                    )

                    over_budget = self.check_budgets(plan)
                    if over_budget:
                        plan[current_day]["activities"].pop()
                        return False, plan

                    # 验证计划是否满足所有约束
                    res_bool, res_plan = self.constraints_validation(
                        query, plan, poi_plan
                    )

                    return True, res_plan

                # 如果不是最后一天且天数大于 1
                elif self.query["days"] > 1:
                    # go to hotel
                    hotel_sel = poi_plan["accommodation"]  # 获取选定的酒店信息
                    self.search_nodes += 1
                    # 获取市内交通排名
                    transports_ranking = self.preferred_transports_ranking(
                        query, current_position, hotel_sel["name"], plan
                    )
                    for trans_type_sel in transports_ranking:
                        self.search_nodes += 1
                        # 收集市内交通选项，从当前位置到酒店
                        uid = self.query.get("uid", query.get("uid", ""))
                        prefix = f"[UID {uid}] " if uid != "" else ""
                        print(prefix + "not last day, but last event, collecting innercity transport to hotel")
                        transports_sel = self.collect_innercity_transport(
                            query["target_city"],
                            current_position,
                            hotel_sel["name"],
                            current_time,
                            trans_type_sel,
                        )
                        print(f"from: {current_position} to {hotel_sel['name']}")
                        if not isinstance(transports_sel, list):
                            self.backtrack_count += 1
                            print("inner-city transport error, backtrack...")
                            continue

                        if len(transports_sel) == 0:
                            arrived_time = current_time
                        else:
                            arrived_time = transports_sel[-1]["end_time"]

                        backtrack_flag = False
                        if self.transport_rules_by_distance is not None:
                            distance = 0
                            for transport in transports_sel:
                                if transport["mode"] is not None:
                                    distance += transport.get("distance", 0)
                            if len(transports_sel) == 3:
                                mode = transports_sel[1]["mode"]
                            elif len(transports_sel) == 1:
                                mode = transports_sel[0]["mode"]
                            for rule in self.transport_rules_by_distance:
                                if rule["min_distance"] is not None:
                                    if distance > rule["min_distance"] and mode not in rule["transport_type"]:
                                        print("backtrack")
                                        backtrack_flag = True
                                if rule["max_distance"] is not None:
                                    if distance < rule["max_distance"] and mode not in rule["transport_type"]:
                                        print("backtrack")
                                        backtrack_flag = True
                        if backtrack_flag and not self.too_many_backtrack:
                            self.backtrack_count += 1
                            continue

                        # 添加住宿活动
                        plan = self.add_accommodation(
                            current_plan=plan,
                            hotel_sel=hotel_sel,
                            current_day=current_day,
                            arrived_time=arrived_time,
                            required_rooms=self.required_rooms,
                            transports_sel=transports_sel,
                        )

                        new_time = "00:00"  # 新的一天开始
                        new_position = hotel_sel["name"]  # 新位置为酒店名称

                        # 递归调用 dfs_poi 进行后续规划
                        success, plan = self.dfs_poi(
                            query,
                            poi_plan,
                            plan,
                            new_time,
                            new_position,
                            current_day + 1,
                        )

                        if success:
                            return True, plan
                        else:
                            self.backtrack_count += 1
                            print("Try the go back hotel, failed, backtrack...")

                            plan[current_day]["activities"].pop()
                            # 添加：酒店分支失败后，立即触发就近酒店fallback
                            succ, plan2 = self.emergency_nearby_hotel_fallback(
                                query, plan, current_day, current_time, current_position, poi_plan
                            )
                            if succ:
                                return True, plan2
                            return False, plan
            else:
                # raise Exception("Not Implemented.")
                print("incorrect poi type: {}".format(poi_type))
                continue

            candidates_type.remove(poi_type)
            print(f"remove: {poi_type}, candidate type: {candidates_type}")
            print("try another poi type, backtrack...")


        return False, plan

    def emergency_nearby_hotel_fallback(self, query, plan, current_day, current_time, current_position, poi_plan):
        try:
            hotels = self.memory["accommodations"].copy()
        except Exception:
            return False, plan

        # 选择步行可达的最近酒店（≤1.5km）
        uid = self.query.get("uid", query.get("uid", ""))
        prefix = f"[UID {uid}] " if uid != "" else ""

        def try_add_hotel(hotel_row, walk_minutes):
            transports_sel = [{
                "start": current_position,
                "end": hotel_row["name"],
                "mode": "walk",
                "start_time": current_time,
                "end_time": add_time_delta(current_time, walk_minutes),
                "cost": 0,
                "distance": self.calculate_distance(query, current_position, hotel_row["name"]) or 0,
                "price": 0,
            }]
            plan2 = self.add_accommodation(
                current_plan=plan,
                hotel_sel=hotel_row,
                current_day=current_day,
                arrived_time=transports_sel[-1]["end_time"],
                required_rooms=self.required_rooms if hasattr(self, 'required_rooms') else 1,
                transports_sel=transports_sel,
            )
            # 进入次日
            return self.dfs_poi(query, poi_plan, plan2, "00:00", hotel_row["name"], current_day + 1)

        # 计算距离并按距离升序
        hotels["_dist"] = hotels.apply(lambda r: self.calculate_distance(query, current_position, r["name"]) or 1e9, axis=1)
        hotels = hotels.sort_values(by="_dist")

        # 尝试步行≤6.0km的酒店（步行约 <= 72min），确保不越过24:00
        for _, h in hotels.iterrows():
            if h["_dist"] <= 6.0:
                # 估算步行速度 5km/h → 12 min/km
                walk_min = int(max(1, round(h["_dist"] * 12)))
                if time_compare_if_earlier_equal(add_time_delta(current_time, walk_min), "24:00"):
                    print(prefix + f"[fallback] try nearby hotel by walk: {h['name']} ({h['_dist']:.2f}km)")
                    succ, plan2 = try_add_hotel(h, walk_min)
                    if succ:
                        return True, plan2

        # 未找到步行可达酒店，尝试短程出租兜底（≤3km，预算允许，且不跨24:00）
        print(prefix + "[fallback] no nearby-walkable hotel within 6.0km, try short-taxi (≤3km) if budget allows")
        curr_ic_cost = self.get_current_innercity_cost(plan)
        for _, h in hotels.iterrows():
            if h["_dist"] <= 3.0:
                path = self.collect_innercity_transport(
                    query["target_city"], current_position, h["name"], current_time, "taxi"
                )
                if not isinstance(path, list):
                    continue
                added_cost = 0
                for seg in path:
                    added_cost += seg.get("cost", 0)
                if self.innercity_budget is not None and curr_ic_cost + added_cost > self.innercity_budget + 1e-6:
                    continue
                arrived_time = current_time if len(path) == 0 else path[-1]["end_time"]
                if not time_compare_if_earlier_equal(arrived_time, "24:00"):
                    continue
                print(prefix + f"[fallback] short-taxi to hotel: {h['name']} ({h['_dist']:.2f}km, +{added_cost} RMB)")
                plan2 = self.add_accommodation(
                    current_plan=plan,
                    hotel_sel=h,
                    current_day=current_day,
                    arrived_time=arrived_time,
                    required_rooms=self.required_rooms if hasattr(self, 'required_rooms') else 1,
                    transports_sel=path,
                )
                return self.dfs_poi(query, poi_plan, plan2, "00:00", h["name"], current_day + 1)

        return False, plan
