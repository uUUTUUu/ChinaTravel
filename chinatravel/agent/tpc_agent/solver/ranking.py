"""Stateful solver component; shares original solver state via facade."""
import pandas as pd
import numpy as np
from chinatravel.agent.tpc_agent.solver.utils import (
    time_compare_if_earlier_equal,
    calc_cost_from_itinerary_wo_intercity,
    add_time_delta,
    get_time_delta,
    TimeOutError,
    extract_user_constraints_by_DSL,
)

class RankingMixin:
    def preferred_transports_ranking(self, query, start, end, plan=None, is_critical_move=False):
        """
        Heuristic transport ranking by distance, with rule override.
        
        动态交通模式降级策略：
        - 阶段1（预算充足 <40%）：距离优先，可用地铁/出租
        - 阶段2（预算紧张 40-70%）：优先步行，必要时地铁
        - 阶段3（预算告急 >70%）：仅步行
        
        步行距离硬上限：
        - 正常情况：3km
        - 预算告急且无其他选择：5km
        
        关键移动（返程/去酒店）：
        - 即使预算告急也必须保障，优先地铁
        
        must_innercity_transport 约束：
        - 若用户强制指定市内交通方式，所有返回结果都会被过滤为只包含允许的方式
        """
        # 🔧 内部辅助函数：强制应用 must_innercity_transport 和 must_not_innercity_transport 过滤
        def apply_must_filter(result_list):
            """对返回的交通方式列表应用 must_innercity_transport 和 must_not_innercity_transport 过滤"""
            filtered = result_list
            
            # 第一步：应用 must_innercity_transport 过滤（如果存在）
            if getattr(self, 'must_innercity_transport', None):
                filtered = [t for t in filtered if t in self.must_innercity_transport]
                if not filtered:
                    # 如果过滤后为空（启发式与约束完全不兼容），返回 must 列表本身
                    filtered = list(self.must_innercity_transport)
            
            # 第二步：排除 must_not_innercity_transport（如果存在）
            if getattr(self, 'must_not_innercity_transport', None):
                filtered = [t for t in filtered if t not in self.must_not_innercity_transport]
            
            return filtered
        # 步行距离硬上限（km）
        MAX_WALK_DISTANCE_NORMAL = 3.0  # 正常情况下的步行上限
        MAX_WALK_DISTANCE_EMERGENCY = 5.0  # 紧急情况下的步行上限
        
        # 🔧 识别关键移动：返程车站、去酒店
        if not is_critical_move and end is not None:
            is_back_station = "站" in end and plan is not None and len(plan) > 0
            is_hotel = "酒店" in end or "客栈" in end or "旅馆" in end or "公寓" in end
            is_critical_move = is_back_station or is_hotel
        
        try:
            dist = self.calculate_distance(query, start, end)
        except Exception:
            dist = None
        
        # 如果有基于距离的规则，优先使用
        if self.transport_rules_by_distance is not None and dist is not None:
            return apply_must_filter(self.get_transport_by_distance(dist))
        
        # 若存在市内出行预算，使用动态降级策略
        if self.innercity_budget is not None:
            # 计算当前预算消耗比例
            if plan is not None:
                current_cost = self.get_current_innercity_cost(plan)
                used_ratio = current_cost / self.innercity_budget
                remaining_budget = self.innercity_budget - current_cost
                
                # 🔧 动态预算预留：根据剩余天数预留返程成本
                remaining_days = max(1, self.query["days"] - 0) if hasattr(self, 'query') else 1  # 暂时简化，后续可以从参数传入
                people_count = self.query["people_number"] if hasattr(self, 'query') else 1
                
                # 🔧 修复：预算预留不应按人数倍数计算，而是一组人的基础成本
                # 单人预留固定金额，多人按组预留（交通是共享的）
                if remaining_days <= 1:
                    # 最后一天，预留充足返程成本（固定10-20元，不因人数而变化）
                    raw_reserve = 10.0 if people_count <= 2 else 15.0
                else:
                    # 非最后一天，预留基础返程成本
                    raw_reserve = 5.0 if people_count <= 2 else 10.0
                
                # 🔧 智能调整：预留不应超过总预算的60%，避免有效预算变负
                max_reserve_ratio = 0.6  # 最多预留60%
                reserved_for_return = min(raw_reserve, self.innercity_budget * max_reserve_ratio)
                
                effective_budget = self.innercity_budget - reserved_for_return
                effective_used_ratio = current_cost / effective_budget if effective_budget > 0 else 1.0
                
                print(f"[预算监控] 市内交通: 已用{current_cost:.1f}元/{self.innercity_budget:.1f}元 ({used_ratio*100:.1f}%), 剩余{remaining_budget:.1f}元")
                print(f"[预算预留] 预留返程{reserved_for_return:.1f}元, 有效预算{effective_budget:.1f}元, 有效使用率{effective_used_ratio*100:.1f}%")
                
                # 使用有效预算比例进行阶段判断
                used_ratio = effective_used_ratio
            else:
                used_ratio = 0.0
            
            # 检查是否还有未完成的必访景点
            has_unfinished_must = False
            must_see = getattr(self, 'must_see_attraction', None)
            visiting = getattr(self, 'attraction_names_visiting', [])
            if must_see is not None and visiting is not None:
                unvisited = [a for a in must_see if a not in visiting]
                has_unfinished_must = len(unvisited) > 0
            
            if dist is None:
                dist = 5.0  # 默认假设中等距离
            
            # 🔧 小预算场景：调整阶段阈值
            # 预算<30元时，更激进的降级策略
            if self.innercity_budget < 30:
                stage1_threshold = 0.2  # 20%就开始紧张
                stage2_threshold = 0.5  # 50%就告急
                print(f"[小预算模式] 预算<30元，使用激进阈值: 20%/50%")
            else:
                stage1_threshold = 0.4  # 40%
                stage2_threshold = 0.7  # 70%
            
            # 阶段1：预算充足（<阈值1）
            if used_ratio < stage1_threshold:
                print(f"[阶段1-充足] 距离{dist:.2f}km, 策略: 距离优先")
                if dist <= 1.0:
                    return apply_must_filter(["walk"])
                elif dist <= 5.0:
                    # 检查步行距离上限
                    if dist <= MAX_WALK_DISTANCE_NORMAL:
                        # 🔧 关键修复：即使是关键移动，也优先步行（省预算）
                        # 理由：
                        # 1. 预算模式下，酒店已按距离排序，最近的酒店应该步行可达
                        # 2. 返程站点也会动态选择最近的，步行优先
                        # 3. 步行失败会自动尝试地铁（列表中有兜底）
                        # 🔧 非关键移动不使用taxi（避免预算消耗过快）
                        if is_critical_move:
                            return apply_must_filter(["walk", "metro", "taxi"])  # 关键移动保留taxi兜底
                        else:
                            return apply_must_filter(["walk", "metro"])  # 非关键移动不用taxi
                    else:
                        # 3-5km范围
                        if is_critical_move:
                            return apply_must_filter(["metro", "taxi"])  # 关键移动保留taxi兜底
                        else:
                            return apply_must_filter(["metro"])  # 非关键移动只用地铁
                else:
                    # 🔧 预算模式下，远距离（>5km）也优先metro
                    # 只有关键移动才保留taxi兜底
                    if is_critical_move:
                        return apply_must_filter(["metro", "taxi"])  # 关键移动保留taxi兜底
                    else:
                        return apply_must_filter(["metro"])  # 非关键移动只用地铁
            
            # 阶段2：预算紧张（阈值1-阈值2）
            elif used_ratio < stage2_threshold:
                print(f"[阶段2-紧张] 距离{dist:.2f}km, 有必访景点: {has_unfinished_must}")
                if dist <= 2.5 and dist <= MAX_WALK_DISTANCE_NORMAL:
                    print(f"  → 距离近，步行")
                    return apply_must_filter(["walk"])
                elif has_unfinished_must:
                    # 有必访景点未完成，允许使用地铁
                    print(f"  → 有必访景点，允许地铁")
                    if dist <= MAX_WALK_DISTANCE_NORMAL:
                        return apply_must_filter(["metro", "walk"])
                    else:
                        return apply_must_filter(["metro"])  # 超过步行上限
                else:
                    # 无必访景点，优先步行
                    if dist <= MAX_WALK_DISTANCE_NORMAL:
                        print(f"  → 无必访景点，优先步行")
                        return apply_must_filter(["walk", "metro"])
                    else:
                        print(f"  → 距离超过步行上限，仅地铁")
                        return apply_must_filter(["metro"])
            
            # 阶段3：预算告急（>70%消耗）
            else:
                print(f"[阶段3-告急] 距离{dist:.2f}km, 剩余预算比例: {(1-used_ratio)*100:.1f}%")
                
                # 🔧 关键修复：预算告急时，步行距离内强制步行（即使是关键移动）
                is_back_station = end and isinstance(end, str) and ("站" in end or "机场" in end)
                is_hotel = end and isinstance(end, str) and ("酒店" in end or "客栈" in end or "宾馆" in end)
                
                # 预算告急优先策略：步行能到就步行
                if dist <= MAX_WALK_DISTANCE_NORMAL:  # 3km内
                    print(f"  → [预算告急-步行优先] 距离{dist:.2f}km≤3km，强制步行")
                    return apply_must_filter(["walk"])
                elif dist <= MAX_WALK_DISTANCE_EMERGENCY and (is_back_station or is_hotel):
                    # 3-5km且是关键移动：步行优先，允许地铁兜底
                    print(f"  → [关键移动] 距离{dist:.2f}km≤5km，步行优先")
                    return apply_must_filter(["walk", "metro"])
                elif dist > MAX_WALK_DISTANCE_EMERGENCY and (is_back_station or is_hotel):
                    # 超过5km的关键移动：地铁/出租（保障到达）
                    print(f"  → [强制保障] 距离{dist:.2f}km>5km，返程/酒店必须尝试地铁/出租")
                    return apply_must_filter(["metro", "taxi"])
                elif dist <= MAX_WALK_DISTANCE_EMERGENCY:
                    # 普通移动，5km内步行
                    print(f"  → 距离在紧急步行范围内，仅步行")
                    return apply_must_filter(["walk"])
                elif has_unfinished_must:
                    # 即使告急，必访景点也要想办法到达
                    print(f"  → 有必访景点但距离超{MAX_WALK_DISTANCE_EMERGENCY}km，尝试地铁（风险高）")
                    return apply_must_filter(["metro"])
                else:
                    # 距离太远且无必访景点，无解
                    print(f"  → 距离超{MAX_WALK_DISTANCE_EMERGENCY}km且无必访景点，无可行交通方式")
                    return apply_must_filter([])  # 返回空列表，触发回溯

        # [ABLATION] Pool-aware innercity transport ranking when innercity is in a merged budget pool
        if self.innercity_budget is None and "innercity" in self._pool_covered_types():
            if dist is None:
                return apply_must_filter(["metro", "walk", "taxi"])
            if self.ablation_mode == "A1":
                if dist <= 3.0:
                    return apply_must_filter(["walk", "metro", "taxi"])
                return apply_must_filter(["metro", "taxi"])
            elif self.ablation_mode in ("E_rule", "E_rule_D"):
                rem_ic = self._dynamic_rem_soft("innercity", plan, query)
                people = max(int(query.get("people_number", 1)), 1)
                gamma = max(0.0, 1.0 - 0.25 * (getattr(self, "_hotel_budget_bt", 0) // 6))
                if (rem_ic is not None and rem_ic <= 35.0 * people) or gamma < 0.75:
                    if dist <= 3.0:
                        return apply_must_filter(["walk", "metro", "taxi"])
                    return apply_must_filter(["metro", "taxi"])
                if dist <= 1.5:
                    return apply_must_filter(["walk", "metro", "taxi"])
                return apply_must_filter(["metro", "walk", "taxi"] if dist <= 5.0 else ["metro", "taxi"])
            else:
                est_ic = self._soft_est("innercity")
                curr_ic = self.get_current_innercity_cost(plan) if plan is not None else 0.0
                ratio = (curr_ic / est_ic) if (est_ic and est_ic > 0) else 1.0
                if dist <= 1.5 or (ratio >= 0.6 and dist <= 3.5):
                    return apply_must_filter(["walk", "metro", "taxi"])
                return apply_must_filter(["metro", "walk", "taxi"] if dist <= 5.0 else ["metro", "taxi"])

        # 🔧 无innercity_budget约束时，使用距离启发式（但优先地铁，避免taxi费用失控）
        # 注意：即使有overall_budget，也应控制单次交通成本
        if dist is None:
            return apply_must_filter(self.innercity_transports_ranking)
        
        if dist <= 1.0:
            # ≤1km：步行优先
            return apply_must_filter(["walk", "metro", "taxi"])
        elif dist <= 5.0:
            # 1-5km：地铁优先（省钱），taxi兜底
            if is_critical_move:
                return apply_must_filter(["metro", "taxi"])  # 关键移动保留taxi兜底
            else:
                return apply_must_filter(["metro", "walk"])  # 非关键移动不用taxi
        elif dist <= 15.0:
            # 5-15km：必须地铁或taxi
            if is_critical_move:
                return apply_must_filter(["metro", "taxi"])  # 关键移动保留taxi兜底
            else:
                return apply_must_filter(["metro"])  # 非关键移动只用地铁
        else:
            # >15km：优先地铁，taxi兜底（避免单次taxi过高）
            return apply_must_filter(["metro", "taxi"])

    def _filter_by_time_constraints(self, transport_info, query, direction="depart"):
        """
        根据时间约束过滤交通选项（出发时间）
        
        Args:
            transport_info: DataFrame，包含交通选项
            query: 查询字典
            direction: "depart"（去程）或 "return"（返程）
        
        Returns:
            过滤后的 DataFrame（如果过滤后为空，降级返回原始数据）
        """
        # 获取时间约束配置
        time_range_key = f"must_{direction}_time_range"
        time_ranges = getattr(self, time_range_key, None)
        
        if not time_ranges or not isinstance(time_ranges, dict) or len(time_ranges) == 0:
            # 没有时间约束，直接返回原始数据
            print(f"[{direction}时间过滤] 无时间约束，保留所有{len(transport_info)}个选项")
            return transport_info
        
        # 备份原始数据
        original_info = transport_info.copy()
        original_count = len(original_info)
        
        # 识别交通方式（防御性检查：列可能不存在）
        is_airplane = transport_info["FlightID"].notna() if "FlightID" in transport_info.columns else pd.Series([False] * len(transport_info), index=transport_info.index)
        is_train = transport_info["TrainID"].notna() if "TrainID" in transport_info.columns else pd.Series([False] * len(transport_info), index=transport_info.index)
        
        # 统计原始数据中的交通方式分布
        total_flights = is_airplane.sum()
        total_trains = is_train.sum()
        print(f"[{direction}时间过滤] 原始数据: {total_flights}个航班 + {total_trains}个列车 = {original_count}个选项")
        
        # 初始化保留标记（全False）
        keep_mask = pd.Series([False] * len(transport_info), index=transport_info.index)
        
        # 检查是否对各交通方式有约束
        has_airplane_constraint = "airplane" in time_ranges
        has_train_constraint = "train" in time_ranges
        
        # 打印时间约束配置
        if has_airplane_constraint:
            min_t = time_ranges["airplane"].get("min", "00:00")
            max_t = time_ranges["airplane"].get("max", "23:59")
            print(f"[{direction}时间过滤] airplane约束: [{min_t}, {max_t}]")
        else:
            if total_flights > 0:
                print(f"[{direction}时间过滤] airplane无约束: 全部保留")
        
        if has_train_constraint:
            min_t = time_ranges["train"].get("min", "00:00")
            max_t = time_ranges["train"].get("max", "23:59")
            print(f"[{direction}时间过滤] train约束: [{min_t}, {max_t}]")
        else:
            if total_trains > 0:
                print(f"[{direction}时间过滤] train无约束: 全部保留")
        
        # 对有约束的交通方式进行过滤
        if has_airplane_constraint:
            time_range = time_ranges["airplane"]
            min_time = time_range.get("min", "00:00")
            max_time = time_range.get("max", "23:59")
            
            # 时间范围判断：min <= BeginTime <= max
            in_time_range = (
                (transport_info["BeginTime"] >= min_time) & 
                (transport_info["BeginTime"] <= max_time)
            )
            
            # 飞机且在时间范围内的保留
            keep_mask |= (is_airplane & in_time_range)
            
            # 统计过滤情况
            total_flights = is_airplane.sum()
            filtered_flights = (is_airplane & ~in_time_range).sum()
            
            if filtered_flights > 0:
                print(
                    f"[{direction}时间过滤-airplane] "
                    f"过滤{filtered_flights}个不在[{min_time}, {max_time}]范围的航班 "
                    f"(保留{total_flights - filtered_flights}/{total_flights})"
                )
                # 显示少量被过滤的航班示例（不超过3个）
                filtered_flights_df = transport_info[is_airplane & ~in_time_range]
                if len(filtered_flights_df) > 0 and len(filtered_flights_df) <= 3:
                    for idx, row in filtered_flights_df.iterrows():
                        print(f"    过滤: {row.get('FlightID')} {row.get('BeginTime')}")
        else:
            # 飞机没有时间约束，全部保留
            keep_mask |= is_airplane
        
        if has_train_constraint:
            time_range = time_ranges["train"]
            min_time = time_range.get("min", "00:00")
            max_time = time_range.get("max", "23:59")
            
            # 时间范围判断
            in_time_range = (
                (transport_info["BeginTime"] >= min_time) & 
                (transport_info["BeginTime"] <= max_time)
            )
            
            # 火车且在时间范围内的保留
            keep_mask |= (is_train & in_time_range)
            
            # 统计
            total_trains = is_train.sum()
            filtered_trains = (is_train & ~in_time_range).sum()
            
            if filtered_trains > 0:
                print(
                    f"[{direction}时间过滤-train] "
                    f"过滤{filtered_trains}个不在[{min_time}, {max_time}]范围的列车 "
                    f"(保留{total_trains - filtered_trains}/{total_trains})"
                )
                # 显示少量被过滤的列车示例
                filtered_trains_df = transport_info[is_train & ~in_time_range]
                if len(filtered_trains_df) > 0 and len(filtered_trains_df) <= 3:
                    for idx, row in filtered_trains_df.iterrows():
                        print(f"    过滤: {row.get('TrainID')} {row.get('BeginTime')}")
        else:
            # 火车没有时间约束，全部保留
            keep_mask |= is_train
        
        # 应用过滤
        filtered_info = transport_info[keep_mask].copy()
        
        # 降级策略：如果过滤后为空，保留所有选项
        if filtered_info.empty and original_count > 0:
            print(
                f"⚠️ [{direction}时间过滤] 所有{original_count}个选项都不满足时间约束，"
                f"降级：保留所有选项（忽略时间限制）"
            )
            return original_info
        elif not filtered_info.empty:
            # 统计保留的选项分布（防御性检查：列可能不存在）
            kept_flights = filtered_info["FlightID"].notna().sum() if "FlightID" in filtered_info.columns else 0
            kept_trains = filtered_info["TrainID"].notna().sum() if "TrainID" in filtered_info.columns else 0
            kept_count = len(filtered_info)
            
            print(
                f"✓ [{direction}时间过滤] "
                f"保留{kept_count}/{original_count}个符合时间要求的选项 "
                f"({kept_flights}个航班 + {kept_trains}个列车)"
            )
            
            # 显示保留选项的时间范围摘要
            try:
                if kept_flights > 0 and "FlightID" in filtered_info.columns:
                    flights_df = filtered_info[filtered_info["FlightID"].notna()]
                    earliest_flight = flights_df["BeginTime"].min()
                    latest_flight = flights_df["BeginTime"].max()
                    print(f"  → 航班时间范围: {earliest_flight} ~ {latest_flight}")
                
                if kept_trains > 0 and "TrainID" in filtered_info.columns:
                    trains_df = filtered_info[filtered_info["TrainID"].notna()]
                    earliest_train = trains_df["BeginTime"].min()
                    latest_train = trains_df["BeginTime"].max()
                    print(f"  → 列车时间范围: {earliest_train} ~ {latest_train}")
            except Exception:
                pass  # 时间范围显示失败不影响主流程
            
            return filtered_info
        else:
            # 原始数据就是空的
            return original_info

    def ranking_intercity_transport_go(self, transport_info, query):
        # 🔧 防御性检查：如果交通数据为空，直接返回空列表
        if transport_info is None or transport_info.empty:
            print(f"[Ranking] 交通数据为空，返回空排序列表")
            return []
        
        # 🔧 新增：时间约束过滤（在所有其他逻辑之前）
        transport_info = self._filter_by_time_constraints(transport_info, query, direction="depart")
        
        # 🔧 再次检查：过滤后可能为空
        if transport_info.empty:
            print(f"[Ranking] 时间过滤后无可用选项")
            return []
        
        # 🔧 新增：优先匹配特定班次（最高优先级）
        if self.must_depart_train_id is not None:
            # 查找匹配的列车班次
            train_matches = []
            for pos in range(len(transport_info)):
                train_id = transport_info.iloc[pos].get("TrainID")
                if pd.notna(train_id) and str(train_id).strip() == str(self.must_depart_train_id).strip():
                    train_matches.append(pos)
            
            if train_matches:
                print(f"[班次匹配] 找到指定班次 {self.must_depart_train_id}，优先选择（{len(train_matches)}个匹配）")
                # 将匹配的班次排在最前面，其他保持原排序
                other_positions = [i for i in range(len(transport_info)) if i not in train_matches]
                return train_matches + other_positions
            else:
                print(f"[班次匹配] ❌ 未找到指定班次 {self.must_depart_train_id}，返回空列表（强制回溯）")
                return []  # 强制回溯，因为必须的班次不存在
        
        if self.must_depart_flight_id is not None:
            # 查找匹配的航班号
            flight_matches = []
            for pos in range(len(transport_info)):
                flight_id = transport_info.iloc[pos].get("FlightID")
                if pd.notna(flight_id) and str(flight_id).strip() == str(self.must_depart_flight_id).strip():
                    flight_matches.append(pos)
            
            if flight_matches:
                print(f"[班次匹配] 找到指定航班 {self.must_depart_flight_id}，优先选择（{len(flight_matches)}个匹配）")
                # 将匹配的航班排在最前面，其他保持原排序
                other_positions = [i for i in range(len(transport_info)) if i not in flight_matches]
                return flight_matches + other_positions
            else:
                print(f"[班次匹配] ❌ 未找到指定航班 {self.must_depart_flight_id}，返回空列表（强制回溯）")
                return []  # 强制回溯
        
        # === 新增：枢纽中心度评分 ===
        city = query.get('target_city', "")
        station_centrality = {}
        
        try:
            attractions_df = self.collect_poi_info_all(city, 'attraction')
            top_attractions = []
            if attractions_df is not None and not attractions_df.empty:
                if 'rating' in attractions_df.columns:
                    top_attractions = attractions_df.sort_values('rating', ascending=False).head(10)['name'].tolist()
                else:
                    top_attractions = attractions_df.head(10)['name'].tolist()
            
            if top_attractions:
                station_names = transport_info['To'].unique()
                for station in station_names:
                    distances = [self.calculate_distance(query, station, attr) for attr in top_attractions]
                    valid_distances = [d for d in distances if d is not None]
                    if valid_distances:
                        station_centrality[station] = sum(valid_distances) / len(valid_distances)
                    else:
                        station_centrality[station] = 999.0 # Default large distance
        except Exception as e:
            print(f"[Ranking] 计算枢纽中心度失败: {e}")

        centrality_list = [station_centrality.get(station, 999.0) for station in transport_info['To']]
        # === 中心度评分结束 ===

        time_list = transport_info["BeginTime"].tolist()
        price_list = transport_info["Cost"].tolist()
        end_time_list = transport_info["EndTime"].tolist()

        has_flight = "FlightID" in transport_info.columns and transport_info["FlightID"].notna().any()
        
        # 🔧 关键优化：如果有市内交通预算限制，优先选择火车（车站通常在市区，机场在郊区）
        if self.innercity_budget is not None and has_flight:
            print(f"[城际交通优化] 检测到市内预算限制({self.innercity_budget}元)，优先选择火车（车站离市区近）")
            
            # 优先火车：TrainID非空的排前面
            flight_positions = []
            train_positions = []
            for pos in range(len(transport_info)):
                if pd.notna(transport_info.iloc[pos].get("FlightID")):
                    flight_positions.append(pos)
                else:
                    train_positions.append(pos)
            
            # 🔧 核心优化：预算紧张时(<50元)，按车站中心性排序（优先到达市区附近、景点密集的车站）
            if self.innercity_budget < 50:
                print(f"  → [预算紧张<50元] 火车按车站中心性排序（优先景点密集的车站）")
                
                # 计算每个火车站3km内的景点数量
                def station_centrality_func(pos):
                    """车站中心性评分: 3km内景点数量(主要) + 到达时间(次要)"""
                    station_name = transport_info.iloc[pos].get("To", "")
                    arrival_time = transport_info.iloc[pos].get("EndTime", "23:59")
                    
                    # 统计3km内的景点数量
                    attractions_nearby = 0
                    try:
                        attr_info = self.memory.get("attractions")
                        if attr_info is not None:
                            for _, attr in attr_info.iterrows():
                                dist = self.calculate_distance(query, station_name, attr["name"])
                                if dist is not None and dist <= 3.0:
                                    attractions_nearby += 1
                    except Exception:
                        pass
                    
                    # 返回排序key: 景点数越多越好(负数=越小=越优先), 到达时间越早越好
                    return (-attractions_nearby, arrival_time)
                
                train_sorted = sorted(train_positions, key=station_centrality_func)
            else:
                # 火车按出发时间排序（预算充足时）
                train_sorted = sorted(train_positions, key=lambda i: time_list[i])
            
            # 飞机按出发时间排序（备选）
            flight_sorted = sorted(flight_positions, key=lambda i: time_list[i])
            
            # 火车在前，飞机在后
            sorted_indices = train_sorted + flight_sorted
            print(f"  → 火车{len(train_sorted)}个选项优先，飞机{len(flight_sorted)}个选项备选")
            
            # 🔧 关键修复：去程时，有市内预算限制，火车优先后直接返回
            # 避免后续综合排序（time + price）打乱火车优先顺序
            # 原因：去程选火车可以最小化到市区的交通成本
            print(f"  → [去程优化] 严格火车优先，直接返回，不进行综合排序")
            return sorted_indices
        
        # [ABLATION] Pool-aware intercity go ranking
        if "intercity" in self._pool_covered_types():
            all_pos = list(range(len(transport_info)))
            if self.ablation_mode == "A1":
                return sorted(all_pos, key=lambda i: (price_list[i], time_list[i]))
            else:
                est_inter = self._soft_est("intercity")
                if est_inter is not None:
                    half_pp = (est_inter * 0.5) / max(query["people_number"], 1)
                    in_b = [i for i in all_pos if price_list[i] <= half_pp + 1e-6]
                    over_b = [i for i in all_pos if price_list[i] > half_pp + 1e-6]
                    return sorted(in_b, key=lambda i: (time_list[i], price_list[i])) + sorted(over_b, key=lambda i: (price_list[i], time_list[i]))
                return sorted(all_pos, key=lambda i: (price_list[i], time_list[i]))

        # 🔧 重构：同时检查城际预算和总预算，取最严格的约束
        budget_thresholds = []
        has_budget_constraint = False
        
        # 检查城际预算约束
        if self.intercity_budget is not None:
            # intercity_budget是往返总预算（所有人），需要除以2（往返）再除以人数
            threshold_intercity = self.intercity_budget * 0.5 / query["people_number"]
            budget_thresholds.append(("城际预算", threshold_intercity, self.intercity_budget))
            has_budget_constraint = True
        
        # 检查总预算约束
        if self.overall_budget is not None:
            # overall_budget是全部费用，单人票价阈值 = 0.4 * overall_budget / people_number
            threshold_overall = self.overall_budget * 0.4 / query["people_number"]
            budget_thresholds.append(("总预算", threshold_overall, self.overall_budget))
            has_budget_constraint = True
        
        # 如果有预算约束，执行过滤（无论飞机还是火车）
        if has_budget_constraint:
            # 按飞机/火车分类
            flight_positions = []
            train_positions = []
            for pos in range(len(transport_info)):
                if pd.notna(transport_info.iloc[pos].get("FlightID")):
                    flight_positions.append(pos)
                else:
                    train_positions.append(pos)
            
            # 根据must_depart_transport约束决定优先级
            if self.must_depart_transport is not None:
                if "airplane" in self.must_depart_transport and "train" not in self.must_depart_transport:
                    # 只允许飞机
                    sorted_indices = sorted(flight_positions, key=lambda i: time_list[i])
                    print(f"[去程-交通约束] 只允许飞机，{len(flight_positions)}个选项")
                elif "train" in self.must_depart_transport and "airplane" not in self.must_depart_transport:
                    # 只允许火车
                    sorted_indices = sorted(train_positions, key=lambda i: time_list[i])
                    print(f"[去程-交通约束] 只允许火车，{len(train_positions)}个选项")
                else:
                    # 两者都允许，飞机优先（成本控制）
                    flight_sorted = sorted(flight_positions, key=lambda i: time_list[i])
                    train_sorted = sorted(train_positions, key=lambda i: time_list[i])
                    sorted_indices = flight_sorted + train_sorted
                    print(f"[去程-交通约束] 飞机+火车都允许，飞机优先: {len(flight_sorted)}个飞机 + {len(train_sorted)}个火车")
            else:
                # 无交通方式约束，飞机优先（成本控制）
                flight_sorted = sorted(flight_positions, key=lambda i: time_list[i])
                train_sorted = sorted(train_positions, key=lambda i: time_list[i])
                sorted_indices = flight_sorted + train_sorted
                print(f"[去程-无交通约束] 飞机优先（成本控制）: {len(flight_sorted)}个飞机 + {len(train_sorted)}个火车")
            
            # 打印预算约束信息
            print(f"[去程-预算过滤] 检测到{len(budget_thresholds)}个预算约束")
            for budget_name, threshold, total in budget_thresholds:
                print(f"  → 约束({budget_name}): 单人单程≤{threshold:.2f}元（来源: {total}元）")
            
            # 取最严格的阈值（最小值）
            final_threshold = min(t[1] for t in budget_thresholds)
            strictest_name = [t[0] for t in budget_thresholds if t[1] == final_threshold][0]
            print(f"  → 最终阈值: {final_threshold:.2f}元（取最严格: {strictest_name}）")
            
            # 按最严格阈值过滤
            filtered_indices = [idx for idx in sorted_indices if price_list[idx] <= final_threshold]
            
            if filtered_indices:
                print(f"  → 过滤单人单程>{final_threshold:.2f}元的选项")
                print(f"  → 保留{len(filtered_indices)}/{len(sorted_indices)}个选项")
                return filtered_indices
            else:
                print(f"  → 所有选项都超阈值，保留全部{len(sorted_indices)}个")
                return sorted_indices
        
        # 🔧 无预算限制：飞机优先（时间优先）
        elif has_flight:
            # 优先飞机：FlightID非空的排前面，然后按出发时间排序
            # 使用位置索引而非DataFrame索引
            flight_positions = []
            train_positions = []
            for pos in range(len(transport_info)):
                if pd.notna(transport_info.iloc[pos].get("FlightID")):
                    flight_positions.append(pos)
                else:
                    train_positions.append(pos)
            
            # 飞机按出发时间排序
            flight_sorted = sorted(flight_positions, key=lambda i: time_list[i])
            # 火车按出发时间排序
            train_sorted = sorted(train_positions, key=lambda i: time_list[i])
            
            sorted_indices = flight_sorted + train_sorted
            print(f"  → [无预算限制] 飞机优先（时间优先），{len(flight_sorted)}个飞机 + {len(train_sorted)}个火车")
            return sorted_indices
        else:
            # 兜底：按时间排序
            sorted_indices = sorted(range(len(time_list)), key=lambda i: time_list[i])
            return sorted_indices

    def ranking_intercity_transport_back(self, transport_info, query, selected_go):
        # 🔧 防御性检查：如果交通数据为空，直接返回空列表
        if transport_info is None or transport_info.empty:
            print(f"[Ranking] 返程交通数据为空，返回空排序列表")
            return []
        
        # 🔧 新增：时间约束过滤（在所有其他逻辑之前）
        transport_info = self._filter_by_time_constraints(transport_info, query, direction="return")
        
        # 🔧 再次检查：过滤后可能为空
        if transport_info.empty:
            print(f"[Ranking] 时间过滤后无可用返程选项")
            return []
        
        # 🔧 新增：优先匹配特定班次（最高优先级）
        if self.must_return_train_id is not None:
            # 查找匹配的列车班次
            train_matches = []
            for pos in range(len(transport_info)):
                train_id = transport_info.iloc[pos].get("TrainID")
                if pd.notna(train_id) and str(train_id).strip() == str(self.must_return_train_id).strip():
                    train_matches.append(pos)
            
            if train_matches:
                print(f"[班次匹配-返程] 找到指定班次 {self.must_return_train_id}，优先选择（{len(train_matches)}个匹配）")
                # 将匹配的班次排在最前面，其他保持原排序
                other_positions = [i for i in range(len(transport_info)) if i not in train_matches]
                return train_matches + other_positions
            else:
                print(f"[班次匹配-返程] ❌ 未找到指定班次 {self.must_return_train_id}，返回空列表（强制回溯）")
                return []  # 强制回溯
        
        if self.must_return_flight_id is not None:
            # 查找匹配的航班号
            flight_matches = []
            for pos in range(len(transport_info)):
                flight_id = transport_info.iloc[pos].get("FlightID")
                if pd.notna(flight_id) and str(flight_id).strip() == str(self.must_return_flight_id).strip():
                    flight_matches.append(pos)
            
            if flight_matches:
                print(f"[班次匹配-返程] 找到指定航班 {self.must_return_flight_id}，优先选择（{len(flight_matches)}个匹配）")
                # 将匹配的航班排在最前面，其他保持原排序
                other_positions = [i for i in range(len(transport_info)) if i not in flight_matches]
                return flight_matches + other_positions
            else:
                print(f"[班次匹配-返程] ❌ 未找到指定航班 {self.must_return_flight_id}，返回空列表（强制回溯）")
                return []  # 强制回溯
        
        # 🔧 关键修复：添加预算过滤逻辑（与去程对齐）
        # 确保返程交通也受到总预算约束，避免选择超预算的返程班次
        price_list = transport_info["Cost"].tolist()
        time_list = transport_info["BeginTime"].tolist()
        
        # [ABLATION] Pool-aware intercity back ranking
        if "intercity" in self._pool_covered_types():
            all_pos = list(range(len(transport_info)))
            if self.ablation_mode == "A1":
                return sorted(all_pos, key=lambda i: (price_list[i], -int(str(time_list[i]).split(":")[0]) * 60 - int(str(time_list[i]).split(":")[1]) if ":" in str(time_list[i]) else 0))
            else:
                est_inter = self._soft_est("intercity")
                if est_inter is not None:
                    go_total = float(selected_go["Cost"]) * query["people_number"]
                    rem_pp = (est_inter - go_total) / max(query["people_number"], 1)
                    in_b = [i for i in all_pos if price_list[i] <= rem_pp + 1e-6]
                    over_b = [i for i in all_pos if price_list[i] > rem_pp + 1e-6]
                    return sorted(in_b, key=lambda i: time_list[i], reverse=True) + sorted(over_b, key=lambda i: (price_list[i], time_list[i]))
                return sorted(all_pos, key=lambda i: price_list[i])

        # 检查是否有城际交通预算约束
        has_flight = any(pd.notna(transport_info.iloc[i].get("FlightID")) 
                        for i in range(len(transport_info)))
        
        # [ABLATION] Pool-aware intercity go ranking
        if "intercity" in self._pool_covered_types():
            all_pos = list(range(len(transport_info)))
            if self.ablation_mode == "A1":
                return sorted(all_pos, key=lambda i: (price_list[i], time_list[i]))
            else:
                est_inter = self._soft_est("intercity")
                if est_inter is not None:
                    half_pp = (est_inter * 0.5) / max(query["people_number"], 1)
                    in_b = [i for i in all_pos if price_list[i] <= half_pp + 1e-6]
                    over_b = [i for i in all_pos if price_list[i] > half_pp + 1e-6]
                    return sorted(in_b, key=lambda i: (time_list[i], price_list[i])) + sorted(over_b, key=lambda i: (price_list[i], time_list[i]))
                return sorted(all_pos, key=lambda i: (price_list[i], time_list[i]))

        # 🔧 重构：同时检查城际预算和总预算，取最严格的约束
        budget_thresholds = []
        has_budget_constraint = False
        
        # 检查城际预算约束
        if self.intercity_budget is not None:
            # intercity_budget是往返总预算（所有人），需要除以2（往返）再除以人数
            threshold_intercity = self.intercity_budget * 0.5 / query["people_number"]
            budget_thresholds.append(("城际预算", threshold_intercity, self.intercity_budget))
            has_budget_constraint = True
        
        # 检查总预算约束
        if self.overall_budget is not None:
            # overall_budget是全部费用，单人票价阈值 = 0.4 * overall_budget / people_number
            threshold_overall = self.overall_budget * 0.4 / query["people_number"]
            budget_thresholds.append(("总预算", threshold_overall, self.overall_budget))
            has_budget_constraint = True
        
        # 如果有预算约束，执行过滤（无论飞机还是火车）
        if has_budget_constraint:
            # 按飞机/火车分类
            flight_positions = []
            train_positions = []
            for pos in range(len(transport_info)):
                if pd.notna(transport_info.iloc[pos].get("FlightID")):
                    flight_positions.append(pos)
                else:
                    train_positions.append(pos)
            
            # 根据must_return_transport约束决定优先级
            if self.must_return_transport is not None:
                if "airplane" in self.must_return_transport and "train" not in self.must_return_transport:
                    # 只允许飞机
                    sorted_indices = sorted(flight_positions, key=lambda i: time_list[i], reverse=True)
                    print(f"[返程-交通约束] 只允许飞机，{len(flight_positions)}个选项")
                elif "train" in self.must_return_transport and "airplane" not in self.must_return_transport:
                    # 只允许火车
                    sorted_indices = sorted(train_positions, key=lambda i: time_list[i], reverse=True)
                    print(f"[返程-交通约束] 只允许火车，{len(train_positions)}个选项")
                else:
                    # 两者都允许，飞机优先（成本控制）
                    flight_sorted = sorted(flight_positions, key=lambda i: time_list[i], reverse=True)
                    train_sorted = sorted(train_positions, key=lambda i: time_list[i], reverse=True)
                    sorted_indices = flight_sorted + train_sorted
                    print(f"[返程-交通约束] 飞机+火车都允许，飞机优先: {len(flight_sorted)}个飞机 + {len(train_sorted)}个火车")
            else:
                # 无交通方式约束，飞机优先（成本控制）
                flight_sorted = sorted(flight_positions, key=lambda i: time_list[i], reverse=True)
                train_sorted = sorted(train_positions, key=lambda i: time_list[i], reverse=True)
                sorted_indices = flight_sorted + train_sorted
                print(f"[返程-无交通约束] 飞机优先（成本控制）: {len(flight_sorted)}个飞机 + {len(train_sorted)}个火车")
            
            # 打印预算约束信息
            print(f"[返程-预算过滤] 检测到{len(budget_thresholds)}个预算约束")
            for budget_name, threshold, total in budget_thresholds:
                print(f"  → 约束({budget_name}): 单人单程≤{threshold:.2f}元（来源: {total}元）")
            
            # 取最严格的阈值（最小值）
            final_threshold = min(t[1] for t in budget_thresholds)
            strictest_name = [t[0] for t in budget_thresholds if t[1] == final_threshold][0]
            print(f"  → 最终阈值: {final_threshold:.2f}元（取最严格: {strictest_name}）")
            
            # 按最严格阈值过滤
            filtered_indices = [idx for idx in sorted_indices if price_list[idx] <= final_threshold]
            
            if filtered_indices:
                print(f"  → 过滤单人单程>{final_threshold:.2f}元的选项")
                print(f"  → 保留{len(filtered_indices)}/{len(sorted_indices)}个选项")
                return filtered_indices
            else:
                print(f"  → 所有选项都超阈值，保留全部{len(sorted_indices)}个")
                return sorted_indices
        
        # 无预算限制：按时间倒序排序（越晚的班次越优先）
        sorted_lst = sorted(enumerate(time_list), key=lambda x: x[1], reverse=True)
        sorted_indices = [index for index, value in sorted_lst]
        time_ranking = np.zeros_like(sorted_indices)
        for i, idx in enumerate(sorted_indices):
            time_ranking[idx] = i + 1

        ranking_idx = np.argsort(time_ranking)

        return ranking_idx

    def _select_nearest_return_station(self, query, current_position, current_time, plan, current_day):
        """
        动态选择距离当前位置最近且时间可达的返程站点
        
        🔧 核心策略（实际可达性优先）：
        1. 收集所有返程班次（不预先过滤）
        2. **最后一天过滤**：只保留当天剩余班次（BeginTime >= current_time），过滤掉第二天班次
        3. 火车优先：优先尝试火车站（离市区近，交通成本低）
        4. 实际计算：对每个站点，调用 collect_innercity_transport 计算实际到达时间
        5. 可达性判断：到达时间+15分钟 <= 班次发车时间
        6. 距离排序：在可达的站点中选择最近的
        
        返回：最优返程交通记录 或 None
        """
        target_city = query.get("target_city", "")
        source_city = query.get("start_city", "")
        
        # 收集所有返程交通
        train_back = self.collect_intercity_transport(target_city, source_city, "train")
        flight_back = self.collect_intercity_transport(target_city, source_city, "airplane")
        
        uid = self.query.get("uid", query.get("uid", ""))
        prefix = f"[UID {uid}] " if uid != "" else ""
        
        from .utils import add_time_delta, get_time_delta
        import pandas as pd
        
        print(prefix + f"[动态返程] 当前第{current_day+1}天{current_time}，位置{current_position}")
        
        # 统计班次数量
        train_count = len(train_back) if train_back is not None and not train_back.empty else 0
        flight_count = len(flight_back) if flight_back is not None and not flight_back.empty else 0
        print(prefix + f"[动态返程] 火车班次{train_count}个, 飞机班次{flight_count}个")
        
        # 🔧 关键修复：最后一天当天班次过滤（防止跨天到第3天）
        # 最后一天：不允许跨天（即不考虑第二天凌晨/早上的班次）
        is_last_day = (current_day == query["days"] - 1)
        
        if is_last_day:
            print(prefix + f"[动态返程] 最后一天，只考虑当天剩余班次（BeginTime>={current_time}，过滤第二天）")
            
            # 过滤火车：只保留时间>=current_time的（即当天晚上的）
            # 关键：BeginTime < current_time 的班次认为是第二天，要过滤掉
            if train_back is not None and not train_back.empty:
                # 保留 BeginTime >= current_time 的班次（当天剩余）
                original_count = len(train_back)
                train_back = train_back[train_back["BeginTime"] >= current_time].copy()
                filtered_count = len(train_back)
                print(prefix + f"  → 火车: {original_count}班 → 当天剩余{filtered_count}班（过滤{original_count - filtered_count}班第二天）")
            
            # 过滤飞机：同理
            if flight_back is not None and not flight_back.empty:
                original_count = len(flight_back)
                flight_back = flight_back[flight_back["BeginTime"] >= current_time].copy()
                filtered_count = len(flight_back)
                print(prefix + f"  → 飞机: {original_count}班 → 当天剩余{filtered_count}班（过滤{original_count - filtered_count}班第二天）")
        
        # 🔧 Step 1: 火车优先策略（不预先过滤时间）
        candidate_list = []
        
        # 优先尝试火车
        if train_back is not None and not train_back.empty:
            for idx, row in train_back.iterrows():
                candidate_list.append({
                    'row': row,
                    'station': row["From"],
                    'begin_time': row["BeginTime"],
                    'transport_type': '火车',
                    'priority': 1  # 火车优先级高
                })
        
        # 再尝试飞机
        if flight_back is not None and not flight_back.empty:
            for idx, row in flight_back.iterrows():
                candidate_list.append({
                    'row': row,
                    'station': row["From"],
                    'begin_time': row["BeginTime"],
                    'transport_type': '飞机',
                    'priority': 2  # 飞机优先级低
                })
        
        if not candidate_list:
            print(prefix + f"[动态返程] ❌ 无任何返程班次")
            return None
        
        # 🔧 Step 2: 计算每个候选的距离
        for candidate in candidate_list:
            try:
                dist = self.calculate_distance(query, current_position, candidate['station']) or 999.0
            except Exception:
                dist = 999.0
            candidate['distance'] = dist
        
        # 🔧 Step 3: 排序策略 - 优先级>距离>发车时间
        candidate_list.sort(key=lambda x: (x['priority'], x['distance'], x['begin_time']))
        
        # 🔧 Step 4: 逐个尝试，实际计算交通时间
        current_spent = self.get_current_innercity_cost(plan)
        remaining = self.innercity_budget - current_spent if self.innercity_budget else float('inf')
        
        # 🔧 关键修复：严格使用剩余预算（预算绝对不能超）
        # 前期的"预留"是启发式策略，最终验证时总额必须≤innercity_budget
        print(prefix + f"[动态返程-预算] 剩余预算{remaining:.1f}元 (已用{current_spent:.1f}/{self.innercity_budget:.1f})")
        
        # 🔧 交通方式选择：根据剩余预算决定
        if remaining <= 0:
            # 预算耗尽，只能步行
            base_transports_ranking = ['walk']
            print(prefix + f"[动态返程] 预算耗尽，只尝试步行（可能赶不上晚班）")
        elif remaining < 5.0:
            # 剩余<5元，步行优先（地铁可能超预算）
            base_transports_ranking = ['walk']
            print(prefix + f"[动态返程] 剩余{remaining:.1f}元<5元，只尝试步行")
        elif remaining < 20.0:
            # 剩余<20元，步行+地铁（taxi肯定超）
            base_transports_ranking = ['walk', 'metro']
            print(prefix + f"[动态返程] 剩余{remaining:.1f}元<20元，步行+地铁")
        else:
            # 剩余充足，正常尝试
            base_transports_ranking = ['walk', 'metro', 'taxi']
            print(prefix + f"[动态返程] 剩余{remaining:.1f}元充足，正常尝试")
        
        print(prefix + f"[动态返程] 开始尝试{len(candidate_list)}个候选站点...")
        
        for i, candidate in enumerate(candidate_list):
            station_name = candidate['station']
            row = candidate['row']
            begin_time = candidate['begin_time']
            transport_type = candidate['transport_type']
            dist = candidate['distance']
            
            # 打印进度
            if i < 5 or (i+1) % 5 == 0:  # 只打印前5个和每5个
                print(prefix + f"[尝试{i+1}/{len(candidate_list)}] {station_name}({transport_type}), 距离{dist:.2f}km, 班次{begin_time}")
            
            # 尝试各种交通方式
            for mode in base_transports_ranking:
                try:
                    # 🔧 关键：实际调用交通查询，计算真实到达时间
                    segments = self.collect_innercity_transport(
                        target_city, current_position, station_name, current_time, mode
                    )
                    
                    if not isinstance(segments, list):
                        continue
                    
                    # 计算交通成本
                    transport_cost = sum(seg.get('cost', 0) for seg in segments)
                    
                    # 🔧 预算检查：严格使用剩余预算（不虚增）
                    if self.innercity_budget is not None:
                        if transport_cost > remaining + 1e-6:
                            if i < 5:  # 只在前5个打印预算信息
                                print(prefix + f"  [{mode}] 超预算({transport_cost:.1f}元 > 剩余{remaining:.1f}元)")
                            continue
                        else:
                            if i < 5:
                                print(prefix + f"  [{mode}] 预算OK({transport_cost:.1f}元 ≤ 剩余{remaining:.1f}元)")
                    
                    # 🔧 关键：计算实际到达时间
                    if len(segments) > 0:
                        arrival_at_station = segments[-1]['end_time']
                    else:
                        arrival_at_station = current_time
                    
                    # 🔧 关键：检查是否能赶上（提前15分钟安全余量）
                    required_arrival = add_time_delta(arrival_at_station, 15)
                    
                    if not time_compare_if_earlier_equal(required_arrival, begin_time):
                        if i < 5:
                            print(prefix + f"  [{mode}] 时间不足(到站{arrival_at_station}+15min={required_arrival} > 发车{begin_time})")
                        continue
                    
                    # 🎉 找到可行的返程！
                    print(prefix + f"[动态返程] ✅ 成功: {station_name}({transport_type}), {mode} {transport_cost:.1f}元")
                    print(prefix + f"  → 到站{arrival_at_station}, 发车{begin_time}, 余量{get_time_delta(arrival_at_station, begin_time)}分钟")
                    
                    # 构造返程记录
                    result = row.to_dict() if hasattr(row, 'to_dict') else dict(row)
                    result['_to_station_transports'] = segments
                    result['_to_station_cost'] = transport_cost
                    
                    return result
                    
                except Exception as e:
                    if i < 5:
                        print(prefix + f"  [{mode}] 查询失败: {e}")
                    continue
        
        # 所有候选都不可达
        print(prefix + f"[动态返程] ❌ 尝试了{len(candidate_list)}个站点，均不可达")
        return None

    def _check_hotel_reachable(self, query, current_position, hotel_name, current_time, plan):
        """
        检查酒店是否在预算内可达
        
        参数：
        - current_position: 当前位置
        - hotel_name: 目标酒店名称
        - current_time: 当前时间
        - plan: 当前行程计划
        
        返回：(是否可达, 最小交通成本, 最优交通段)
        """
        if self.innercity_budget is None:
            return True, 0, []  # 无预算约束，一定可达
        
        current_spent = self.get_current_innercity_cost(plan)
        remaining = self.innercity_budget - current_spent
        
        # 如果剩余预算<=0，不可达
        if remaining <= 0:
            return False, float('inf'), []
        
        # 获取交通方式排序（优先步行/地铁）
        try:
            transports_ranking = self.preferred_transports_ranking(
                query, current_position, hotel_name, plan
            )
        except Exception:
            transports_ranking = ['walk', 'metro', 'taxi']
        
        # 尝试各种交通方式，找到最经济可行的
        for mode in transports_ranking:
            try:
                segments = self.collect_innercity_transport(
                    query["target_city"], 
                    current_position, 
                    hotel_name, 
                    current_time,
                    mode
                )
                
                if isinstance(segments, list):
                    cost = sum(seg.get('cost', 0) for seg in segments)
                    
                    # 如果成本在预算内，返回可达
                    if cost <= remaining + 1e-6:
                        return True, cost, segments
            except Exception:
                continue
        
        # 所有交通方式都不可达或超预算
        return False, float('inf'), []

    def ranking_hotel(self, hotel_info, query, current_position=None):
        """
        酒店排序策略：
        - 有innercity_budget且提供current_position → 按距离排序（最小化交通成本）
        - 无预算约束或无位置信息 → 按价格排序（最小化住宿成本）
        """
        # 🔧 防御性检查：如果酒店数据为空，直接返回空列表
        if hotel_info is None or hotel_info.empty:
            print(f"[Ranking] 酒店数据为空，返回空排序列表")
            return []
        
        candidate_idx = set(range(len(hotel_info)))
        price_list = hotel_info["price"].tolist()

        # ---------- must_live_hotel ----------
        must_live_hotel = self.must_live_hotel
        if must_live_hotel is not None:
            must_idx = set(
                hotel_info[hotel_info["name"].isin(must_live_hotel)].index.tolist()
            )
            if must_idx:
                return list(must_idx)
        
        # ---------- must_not_live_hotel ----------
        if self.must_not_live_hotel is not None:
            not_idx = set(
                hotel_info[hotel_info["name"].isin(self.must_not_live_hotel)].index.tolist()
            )
            candidate_idx = candidate_idx - not_idx

        # ---------- bed_number 过滤 ----------
        # 🔧 修复：从 self.bed_number 获取床位数要求（而不是从query字典，因为query中没有这个键）
        query_room_numbed = self.bed_number  # 🔧 关键修复：直接从self获取
        if query_room_numbed is not None:
            bed_match_mask = hotel_info["numbed"] == query_room_numbed
            bed_match_idx = set(hotel_info[bed_match_mask].index.tolist())
            candidate_idx = candidate_idx.intersection(bed_match_idx)
            print(f"[床号过滤] 要求bed_number={query_room_numbed}，保留{len(candidate_idx)}家酒店")
        
        # [ABLATION] Enforce hotel_price_per_room_night_max if provided
        if getattr(self, "hotel_price_per_room_night_max", None) is not None:
            rn_mask = hotel_info["price"] <= float(self.hotel_price_per_room_night_max) + 1e-6
            rn_idx = set(hotel_info[rn_mask].index.tolist())
            candidate_idx = candidate_idx.intersection(rn_idx)

        # ---------- must_live_hotel_price_per_person_per_night 过滤 ----------
        # 🔧 修正：根据人均每晚价格上限过滤酒店
        # 关键修复：人均价格 = (room_number × 酒店价格) / 实际入住人数
        price_filter_applied = False
        candidate_idx_before_price = candidate_idx.copy()  # 保存价格过滤前的候选列表
        
        if self.must_live_hotel_price_per_person_per_night is not None:
            price_filter_applied = True
            people_number = query.get("people_number", 2)
            room_number = query.get("room_number", 1)
            # 🔧 修正公式：(room_number × 酒店价格) / 实际入住人数
            # 例如：4人住2间200元大床房，人均 = (2×200)/4 = 100元
            # 例如：2人住1间319元双床房，人均 = (1×319)/2 = 159.5元
            # 注意：hotel_info["price"] 是每间房每晚的价格
            price_per_person_mask = hotel_info.apply(
                lambda row: (room_number * row["price"] / people_number) <= self.must_live_hotel_price_per_person_per_night,
                axis=1
            )
            price_match_idx = set(hotel_info[price_per_person_mask].index.tolist())
            candidate_idx = candidate_idx.intersection(price_match_idx)
            print(f"[人均价格过滤] 要求人均每晚≤{self.must_live_hotel_price_per_person_per_night}元（{people_number}人，{room_number}间房），保留{len(candidate_idx)}家酒店")
            
            # 🔧 降级处理：如果价格筛选后没有酒店了，回退到只按bed_number筛选，选择价格最低的
            if len(candidate_idx) == 0 and len(candidate_idx_before_price) > 0:
                print(f"[价格降级] 价格筛选后无符合条件的酒店，回退到按bed_number筛选并选择价格最低的酒店")
                candidate_idx = candidate_idx_before_price
                # 标记使用了降级策略（后续会按价格排序选择最便宜的）

        # ---------- must_not_live_hotel_feature ----------
        if self.must_not_live_hotel_feature is not None:
            exclude_idx = set()
            for feature in self.must_not_live_hotel_feature:
                try:
                    # 🔧 精确匹配：排除具有指定特征的酒店
                    feature_mask = hotel_info.apply(
                        lambda row: feature in [f.strip() for f in str(row.get('featurehoteltype', '')).split(',')], 
                        axis=1
                    )
                    exclude_idx.update(hotel_info[feature_mask].index.tolist())
                    print(f"[酒店特征排除] '{feature}': 排除 {len(hotel_info[feature_mask])} 家酒店")
                except Exception as e:
                    print(f"[酒店特征排除] '{feature}' 过滤失败: {e}")
            
            candidate_idx = candidate_idx - exclude_idx
            print(f"[酒店特征排除] 排除后候选酒店数: {len(candidate_idx)}")

        # ---------- must_live_hotel_feature ----------
        priority_idx = []
        if self.must_live_hotel_feature is not None:
            feature_idx = set()
            for feature in self.must_live_hotel_feature:
                try:
                    # 🔧 修复：精确匹配，避免"泳池"匹配到"网红泳池"
                    # 将 featurehoteltype 按逗号分割成列表，再进行精确匹配
                    feature_mask = hotel_info.apply(
                        lambda row: feature in [f.strip() for f in str(row.get('featurehoteltype', '')).split(',')], 
                        axis=1
                    )
                    feature_idx.update(hotel_info[feature_mask].index.tolist())
                    print(f"[酒店特征过滤] '{feature}': 找到 {len(hotel_info[feature_mask])} 家酒店")
                except Exception as e:
                    print(f"[酒店特征过滤] '{feature}' 过滤失败: {e}")

            candidate_idx = candidate_idx.intersection(feature_idx)
            print(f"[酒店特征过滤] 最终候选酒店数: {len(candidate_idx)}")

            if len(candidate_idx) > 0:
                price_ranking = np.argsort([price_list[i] for i in candidate_idx])
                priority_idx = [list(candidate_idx)[i] for i in price_ranking]

        remaining_idx = list(candidate_idx - set(priority_idx))
        
        # [ABLATION] Pool-aware hotel ranking (A1: cheapest-first; C: within-estimate spatial/convenience, over-estimate cheapest-first)
        if "hotel" in self._pool_covered_types():
            nights = max(query.get("days", 2) - 1, 1)
            people = max(query.get("people_number", 1), 1)
            req_rooms = self.room_number
            def _hotel_total_cost(idx):
                row = hotel_info.iloc[idx]
                rm = req_rooms if req_rooms is not None else (int((people - 1) / max(int(row["numbed"]), 1)) + 1)
                return float(row["price"]) * rm * nights
            if self.ablation_mode == "A1":
                remaining_idx = sorted(remaining_idx, key=lambda i: _hotel_total_cost(i))
                priority_idx = sorted(priority_idx, key=lambda i: _hotel_total_cost(i))
            else:
                est_h = self._soft_est("hotel")
                if est_h is not None:
                    ref_pos = current_position
                    if ref_pos is None and self.memory.get("attractions") is not None and not self.memory["attractions"].empty:
                        ref_pos = self.memory["attractions"].iloc[0]["name"]
                    def _h_key(i):
                        tot = _hotel_total_cost(i)
                        if tot <= est_h + 1e-6:
                            d = self.calculate_distance(query, ref_pos, hotel_info.iloc[i]["name"]) if ref_pos else 0.0
                            return (0, float(d) if isinstance(d, (int, float)) else 999.0, tot)
                        return (1, tot, 0.0)
                    remaining_idx = sorted(remaining_idx, key=_h_key)
                    priority_idx = sorted(priority_idx, key=_h_key)
                else:
                    remaining_idx = sorted(remaining_idx, key=lambda i: _hotel_total_cost(i))
                    priority_idx = sorted(priority_idx, key=lambda i: _hotel_total_cost(i))
            return priority_idx + remaining_idx

        # 🔧 核心优化：根据预算模式选择排序策略
        # 🔧 修改：只要有总预算约束，就优先选择价格最低的酒店（避免频繁回溯）
        if self.overall_budget is not None:
            # 预算优先模式：价格绝对优先（控制总成本，减少回溯）
            price_constraint_info = f"总预算={self.overall_budget}元"
            if self.must_live_hotel_price_per_person_per_night is not None:
                price_constraint_info += f", 人均价格≤{self.must_live_hotel_price_per_person_per_night}元"
            print(f"[酒店排序-预算优先模式] {price_constraint_info}，按价格排序")
            
            price_ranking = np.argsort([price_list[i] for i in remaining_idx])
            remaining_idx = [remaining_idx[i] for i in price_ranking]
            
            # 优先级酒店也按价格排序
            if priority_idx:
                priority_price_ranking = np.argsort([price_list[i] for i in priority_idx])
                priority_idx = [priority_idx[i] for i in priority_price_ranking]
        elif self.innercity_budget is not None and current_position is not None:
            # 市内交通预算模式：距离优先（最小化交通成本）
            print(f"[酒店排序-交通预算模式] innercity_budget={self.innercity_budget}元，按距离排序")
            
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
            
            # 对剩余候选酒店计算距离
            hotel_info_filtered = hotel_info.iloc[remaining_idx].copy()
            hotel_info_filtered['distance'] = hotel_info_filtered.apply(safe_distance, axis=1)
            
            # 按距离升序排序
            distance_ranking = hotel_info_filtered.sort_values('distance').index.tolist()
            remaining_idx = distance_ranking
            
            # 对优先级酒店（特征匹配的）也按距离排序
            if priority_idx:
                hotel_priority_filtered = hotel_info.iloc[priority_idx].copy()
                hotel_priority_filtered['distance'] = hotel_priority_filtered.apply(safe_distance, axis=1)
                priority_distance_ranking = hotel_priority_filtered.sort_values('distance').index.tolist()
                priority_idx = priority_distance_ranking
        else:
            # 正常模式：价格优先
            price_ranking = np.argsort([price_list[i] for i in remaining_idx])
            remaining_idx = [remaining_idx[i] for i in price_ranking]

        final_ranking = priority_idx + remaining_idx
        return final_ranking

    def select_and_add_breakfast(self, plan, poi_plan, current_day, current_time, current_position, transports_sel):
        # 动态计算早餐时间：默认06:30-07:00，但需要考虑多种约束
        breakfast_start = "06:30"
        breakfast_end = "07:00"
        
        # 🆕 优先检查酒店离开时间约束
        try:
            if getattr(self, 'activities_leave_time_dict', None):
                if "hotel" in self.activities_leave_time_dict:
                    hotel_leave_info = self.activities_leave_time_dict["hotel"]
                    if isinstance(hotel_leave_info, (list, tuple)) and len(hotel_leave_info) == 2:
                        mode, time_str = hotel_leave_info[0], hotel_leave_info[1]
                        if mode == "late":  # "late"表示不早于XX:00离开酒店
                            # 早餐结束时间不能早于指定时间
                            if time_compare_if_earlier_equal(breakfast_end, time_str):
                                breakfast_end = time_str
                                from .utils import time_to_minutes, minutes_to_time
                                # 早餐开始时间 = 结束时间 - 30分钟
                                end_minutes = time_to_minutes(breakfast_end)
                                breakfast_start_minutes = max(end_minutes - 30, time_to_minutes("06:00"))
                                breakfast_start = minutes_to_time(breakfast_start_minutes)
                                print(f"[早餐调整-酒店约束] 不早于{time_str}离开酒店，早餐时间调整为 {breakfast_start}~{breakfast_end}")
        except Exception as e:
            print(f"[早餐调整] 处理酒店离开时间约束时出错: {e}")
        
        # 检查是否有早起约束（到达时间要求 < breakfast_end）
        try:
            earliest_required = None
            if getattr(self, 'activities_arrive_time_dict', None):
                for poi, info in self.activities_arrive_time_dict.items():
                    if poi == "hotel":  # 跳过酒店本身
                        continue
                    if isinstance(info, (list, tuple)) and len(info) == 2:
                        mode, time_str = info[0], info[1]
                        # 若要求"early"（不晚于X到达）且需要提前早餐时间
                        if mode == "early" and time_compare_if_earlier_equal(time_str, "08:00"):
                            if earliest_required is None or time_compare_if_earlier_equal(time_str, earliest_required):
                                earliest_required = time_str
            
            # 若存在早起约束，则早餐结束时间 = 最早约束时间 - 预留交通时间（60分钟）
            if earliest_required:
                from .utils import add_time_delta, time_to_minutes, minutes_to_time
                required_minutes = time_to_minutes(earliest_required)
                # 预留60分钟交通+准备时间
                breakfast_end_minutes = max(required_minutes - 60, time_to_minutes("06:30"))
                new_breakfast_end = minutes_to_time(breakfast_end_minutes)
                
                # 只有在早于当前breakfast_end时才更新（避免与酒店离开时间冲突）
                if time_compare_if_earlier_equal(new_breakfast_end, breakfast_end):
                    breakfast_end = new_breakfast_end
                    # 早餐开始时间 = 结束时间 - 30分钟
                    breakfast_start_minutes = max(breakfast_end_minutes - 30, time_to_minutes("06:00"))
                    breakfast_start = minutes_to_time(breakfast_start_minutes)
                    print(f"[早餐调整-景点约束] 检测到早起约束(到达 <= {earliest_required})，早餐时间提前至 {breakfast_start}~{breakfast_end}")
        except Exception as e:
            print(f"[早餐调整] 处理景点到达时间约束时出错: {e}")
            pass
        
        plan[current_day]["activities"] = self.add_poi(
            plan[current_day]["activities"],
            poi_plan["accommodation"]["name"], 
            "breakfast", 
            0, 
            0, 
            breakfast_start,
            breakfast_end, 
            innercity_transports=transports_sel
        )
        return plan

    def select_next_poi_type(self, candidates_type, plan, poi_plan, current_day, current_time, current_position):
        # 🔧 优先级1：顺序约束中的下一项（若存在且尚未完成）
        try:
            ordered = getattr(self, 'attraction_visit_order', None)
            if isinstance(ordered, list) and len(ordered) >= 2:
                # 找到已完成的位置
                done = set()
                for d in plan:
                    for act in d.get('activities', []):
                        if act.get('type') in {'attraction', 'lunch', 'dinner'}:
                            name = act.get('position')
                            if name in ordered:
                                done.add(name)
                # 获取下一目标
                next_target = None
                for name in ordered:
                    if name not in done:
                        next_target = name
                        break
                if next_target is not None:
                    # 判断应使用的类型（餐厅/景点）
                    next_type = None
                    # 优先用餐厅库判定
                    try:
                        rest_df = self.collect_poi_info_all(self.query['target_city'], 'restaurant')
                        if rest_df is not None and not rest_df.empty and next_target in set(rest_df['name'].tolist()):
                            next_type = 'lunch' if time_compare_if_earlier_equal(current_time, '15:00') else 'dinner'
                    except Exception:
                        pass
                    # 关键词兜底
                    if next_type is None and any(kw in next_target for kw in ['·餐厅', '·中餐厅', '·西餐厅', '·料理', '·食府', '餐厅', '料理', '食府', '酒楼', '饭店']):
                        next_type = 'lunch' if time_compare_if_earlier_equal(current_time, '15:00') else 'dinner'
                    # 否则按景点处理
                    if next_type is None:
                        next_type = 'attraction'

                    if next_type in candidates_type:
                        print(f"[POI优先级] 顺序约束优先: {next_target} ({next_type})")
                        return next_type, candidates_type
        except Exception:
            pass

        # 🔧 优先级2：必访约束（景点/餐厅）
        # 检查未完成的必访景点
        if self.must_see_attraction:
            unvisited_attrs = [a for a in self.must_see_attraction if a not in self.attraction_names_visiting]
            if unvisited_attrs and 'attraction' in candidates_type:
                print(f"[POI优先级] 必访景点优先: {unvisited_attrs[0]}")
                return 'attraction', candidates_type
        
        # 检查未完成的必访餐厅
        if self.must_visit_restaurant:
            unvisited_rests = [r for r in self.must_visit_restaurant if r not in self.restaurant_names_visiting]
            if unvisited_rests:
                target_restaurant = unvisited_rests[0]
                
                # 🔧 关键修复：如果有时间段约束，根据约束选择lunch还是dinner
                has_time_constraint = False
                preferred_type = None
                
                if getattr(self, 'activities_visit_period_dict', None):
                    period_req = self.activities_visit_period_dict.get(target_restaurant) if isinstance(self.activities_visit_period_dict, dict) else None
                    if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                        req_start, req_end = period_req[0], period_req[1]
                        has_time_constraint = True
                        
                        # 如果有时间段约束，根据要求的开始时间选择类型
                        # 如果要求晚上时间段（如17:00开始），应该用dinner
                        # 如果要求中午时间段（如12:00开始），应该用lunch
                        if time_compare_if_earlier_equal('12:00', req_start) and time_compare_if_earlier_equal(req_start, '15:00'):
                            # 12:00-15:00 算是午餐时段
                            preferred_type = 'lunch'
                        elif time_compare_if_earlier_equal('17:00', req_start):
                            # 17:00 及之后算晚餐时段
                            preferred_type = 'dinner'
                        else:
                            # 其他时间根据当前时间判断
                            if time_compare_if_earlier_equal('10:00', current_time) and time_compare_if_earlier_equal(current_time, '15:00'):
                                preferred_type = 'lunch'
                            else:
                                preferred_type = 'dinner'
                        
                        print(f"[POI优先级] 必访餐厅{target_restaurant}有时间段约束{req_start}-{req_end}，选择类型: {preferred_type}")
                
                # 🔧 只在合理的用餐时间段才优先餐厅
                # 午餐时段：10:00-15:00
                is_lunch_time = (time_compare_if_earlier_equal('10:00', current_time) and 
                                time_compare_if_earlier_equal(current_time, '15:00'))
                # 晚餐时段：17:00-22:00
                is_dinner_time = (time_compare_if_earlier_equal('17:00', current_time) and 
                                 time_compare_if_earlier_equal(current_time, '22:00'))
                
                if has_time_constraint and preferred_type:
                    # 如果指定了时间段约束的偏好类型，优先使用该类型
                    if preferred_type == 'lunch' and 'lunch' in candidates_type:
                        print(f"[POI优先级] 必访餐厅优先(按时间段约束-午餐): {target_restaurant}")
                        return 'lunch', candidates_type
                    elif preferred_type == 'dinner' and 'dinner' in candidates_type:
                        print(f"[POI优先级] 必访餐厅优先(按时间段约束-晚餐): {target_restaurant}")
                        return 'dinner', candidates_type
                    else:
                        # 约束类型不可用，先玩景点
                        if 'attraction' in candidates_type:
                            print(f"[POI优先级] 时间段约束要求{preferred_type}但不可用，先游玩景点")
                
                elif is_lunch_time and 'lunch' in candidates_type:
                    print(f"[POI优先级] 必访餐厅优先(午餐时段): {target_restaurant}")
                    return 'lunch', candidates_type
                elif is_dinner_time and 'dinner' in candidates_type:
                    print(f"[POI优先级] 必访餐厅优先(晚餐时段): {target_restaurant}")
                    return 'dinner', candidates_type
                # 🔧 不在用餐时段，先玩景点，等到合适时间再吃饭
                else:
                    if 'attraction' in candidates_type:
                        print(f"[POI优先级] 非用餐时段({current_time})，先游玩景点，稍后再访问必访餐厅")
                        # 不返回，继续执行后续逻辑
                    # 如果没有景点选项（比如晚上），仍然选择餐厅
                    elif 'lunch' in candidates_type:
                        print(f"[POI优先级] 必访餐厅优先(无景点可选-午餐): {unvisited_rests[0]}")
                        return 'lunch', candidates_type
                    elif 'dinner' in candidates_type:
                        print(f"[POI优先级] 必访餐厅优先(无景点可选-晚餐): {unvisited_rests[0]}")
                        return 'dinner', candidates_type

        # 🔧 优先级3：紧急返程检查（最后一天且返程班次临近）
        if current_day == self.query["days"] - 1:
            # 🆕 优化：动态阈值计算（考虑当前位置到返程站的距离）
            return_time = poi_plan["back_transport"]["BeginTime"]
            
            # 计算动态阈值
            base_threshold_minutes = 180  # 基础3小时
            dynamic_threshold_minutes = base_threshold_minutes
            
            # 如果当前位置已知，计算到返程站的距离，动态调整阈值
            if current_position and "back_transport" in poi_plan:
                try:
                    return_station = poi_plan["back_transport"]["From"]
                    dist_to_station = self.calculate_distance(
                        self.query, current_position, return_station
                    ) or 0
                    
                    # 根据距离动态调整阈值
                    # 距离越远，需要越早出发
                    if dist_to_station > 50.0:  # 超过50km，需要额外2小时
                        dynamic_threshold_minutes = base_threshold_minutes + 120
                    elif dist_to_station > 30.0:  # 30-50km，需要额外1小时
                        dynamic_threshold_minutes = base_threshold_minutes + 60
                    elif dist_to_station > 20.0:  # 20-30km，需要额外30分钟
                        dynamic_threshold_minutes = base_threshold_minutes + 30
                    # 20km以内，使用基础阈值
                except Exception:
                    # 计算失败时使用基础阈值
                    pass
            
            # 使用动态阈值判断
            if time_compare_if_earlier_equal(return_time,
                                             add_time_delta(current_time, dynamic_threshold_minutes)):
                # 但要再次检查必访是否完成
                has_unfinished = self._has_unfinished_must_visit(plan)
                if not has_unfinished:
                    threshold_hours = dynamic_threshold_minutes // 60
                    threshold_mins = dynamic_threshold_minutes % 60
                    print(f"[POI优先级] 返程班次临近(<{threshold_hours}h{threshold_mins}m)且必访已完成，返程")
                    return "back-intercity-transport", ["back-intercity-transport"]
                else:
                    print(f"[POI优先级] 返程班次临近但还有未完成必访，优先完成必访")
                    # 继续按正常逻辑选择

        if len(candidates_type) == 1:
            return candidates_type[0], candidates_type

        # 🔧 优先级4：时间段启发式（正常游玩节奏）
        # 早上（08:30-10:00）：优先景点
        if time_compare_if_earlier_equal("08:30", current_time) and time_compare_if_earlier_equal(current_time, "10:00"):
            if "attraction" in candidates_type:
                return "attraction", candidates_type
            else:
                return candidates_type[0], candidates_type

        # 午餐时段（10:00-13:00）：优先午餐
        if time_compare_if_earlier_equal("10:00", current_time) and time_compare_if_earlier_equal(current_time, "13:00"):
            if "lunch" in candidates_type:
                return "lunch", candidates_type
            else:
                if "attraction" in candidates_type:
                    return "attraction", candidates_type
                else:
                    return candidates_type[0], candidates_type

        # 晚餐时段（16:00-20:00）：优先晚餐
        if time_compare_if_earlier_equal("16:00", current_time) and time_compare_if_earlier_equal(current_time, "20:00"):
            if "dinner" in candidates_type:
                return "dinner", candidates_type
            else:
                if "attraction" in candidates_type:
                    return "attraction", candidates_type
                else:
                    return candidates_type[0], candidates_type

        # 白天其他时段：优先景点
        if time_compare_if_earlier_equal(current_time, "21:00"):
            if "attraction" in candidates_type:
                return "attraction", candidates_type

        # 默认：酒店
        return "hotel", candidates_type

    def select_poi_time(self, plan, poi_plan, current_day, start_time, poi_name, poi_type, recommended_visit_time):
        return 90
