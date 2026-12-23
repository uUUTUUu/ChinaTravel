"""Stateful solver component; shares original solver state via facade."""
import pandas as pd
from geopy.distance import geodesic
from chinatravel.environment.tools.transportation.apis import calculate_cost, calculate_cost_taxi

class TransportMixin:
    def get_current_meal_cost(self, plan):
        overall_cost = 0
        for day_activities in plan:
            for activity in day_activities["activities"]:
                if activity["type"] in ["breakfast", "lunch", "dinner"]:
                    overall_cost += activity["cost"]
        return overall_cost

    def calculate_distance(self, query, start, end):
        """
        计算两个 POI 之间的球面距离（公里）
        """
        city = query["target_city"]

        coordinate_A = self.poi_search.search(city, start)
        coordinate_B = self.poi_search.search(city, end)

        if not coordinate_A or not coordinate_B:
            return None

        locationA, locationB = coordinate_A, coordinate_B

        distance = geodesic(locationA, locationB).kilometers
        return distance

    def estimate_min_transport_cost(self, query, start, end):
        """
        快速估算从start到end的最小交通成本（总成本，非人均）
        用于景点选择时的成本预估，不进行实际的交通查询（避免超时）
        
        使用标准计费函数：
        - 地铁：calculate_cost(distance) × 人数 - 每人单独购票
        - 出租车：calculate_cost_taxi(distance) × 车数 - 多人可共享但需考虑车数
        - 步行：距离<1km时成本为0
        
        返回地铁和出租车的最小总成本，匹配实际执行时的计费方式
        
        关键改进：
        1. 返回总成本而非人均成本，与门票价格单位一致
        2. 出租车按实际车数计费（3人1车、4-8人2车）
        3. 地铁按人数倍数计费
        """
        try:
            distance = self.calculate_distance(query, start, end)
            if distance is None:
                return 15.0  # 默认总成本（假设3人，人均5元）
            
            # 短距离（<1km）：步行，成本为0
            if distance < 1.0:
                return 0.0
            
            people_number = query.get("people_number", 1)
            
            # 🔧 计算地铁总成本（标准计费 × 人数）
            metro_cost_per_person = calculate_cost(distance)
            metro_total_cost = metro_cost_per_person * people_number
            
            # 🔧 计算出租车总成本（标准计费 × 车数）
            taxi_cost_per_car = calculate_cost_taxi(distance)
            # 每车最多载4人，计算所需车数
            num_cars = (people_number + 3) // 4  # 向上取整：1-4人1车，5-8人2车
            taxi_total_cost = taxi_cost_per_car * num_cars
            
            # 🔧 返回两者中的较小值（总成本）
            min_total_cost = min(metro_total_cost, taxi_total_cost)
            
        
            
            return min_total_cost
            
        except Exception as e:
            # 如果标准计费函数出错，使用简单的启发式估算作为fallback
            try:
                distance = self.calculate_distance(query, start, end)
                people_number = query.get("people_number", 1)
                
                if distance is None or distance < 1.0:
                    return 0.0
                
                # 简单的fallback估算（总成本）
                if distance < 5:
                    # 短距离：地铁约3元/人
                    return 3.0 * people_number
                elif distance < 10:
                    # 中距离：地铁约5元/人
                    return 5.0 * people_number
                else:
                    # 远距离：地铁约7元/人或出租车
                    metro_est = 7.0 * people_number
                    taxi_est = (13 + 2.5 * distance) * ((people_number + 3) // 4)
                    return min(metro_est, taxi_est)
            except:
                # 最终fallback：返回保守估算
                people_number = query.get("people_number", 1)
                return 15.0 * people_number  # 保守估算

    def get_transport_by_distance(self, distance):
        selected_modes = []

        for rule in self.transport_rules_by_distance:
            min_d = rule.get("min_distance", 0)
            max_d = rule.get("max_distance", float("inf"))
            transport = rule.get("transport_type")

            if min_d is None and max_d is not None:
                if distance <= max_d:
                    selected_modes.extend(transport if isinstance(transport, list) else [transport])
            if max_d is None and (min_d is not None and min_d != 0):
                if distance >= min_d:
                    selected_modes.extend(transport if isinstance(transport, list) else [transport])
            if min_d is not None and max_d is not None:
                if distance >= min_d and distance <= max_d:
                    selected_modes.extend(transport if isinstance(transport, list) else [transport])

        if not selected_modes:
            selected_modes = ["metro", "taxi", "walk"]

        return selected_modes

    def get_current_innercity_cost(self, plan):
        total = 0
        for day_activities in plan:
            for activity in day_activities["activities"]:
                for transport in activity.get("transports", []):
                    total += transport.get("cost", 0)
        return total

    def collect_poi_info_all(self, city, poi_type):
        if poi_type == "accommodation":
            func_name = "accommodations_select"
        elif poi_type == "attraction":
            func_name = "attractions_select"
        elif poi_type == "restaurant":
            func_name = "restaurants_select"
        else:
            raise NotImplementedError

        poi_info = self.env(
            "{func}('{city}', 'name', lambda x: True)".format(func=func_name, city=city)
        )["data"]
        # print(poi_info)
        while True:
            info_i = self.env("next_page()")["data"]
            if len(info_i) == 0:
                break
            else:
                poi_info = pd.concat([poi_info, info_i], axis=0, ignore_index=True)

        # print(poi_info)
        return poi_info

    def collect_innercity_transport(self, city, start, end, start_time, trans_type):

        call_str = (
            'goto("{city}", "{start}", "{end}", "{start_time}", "{trans_type}")'.format(
                city=city,
                start=start,
                end=end,
                start_time=start_time,
                trans_type=trans_type,
            )
        )

        # print(call_str)
        if start == end:
            return []
        info = self.env(call_str)["data"]

        # 🔧 若存在市内出行预算，在距离合理时优先走路
        # - 但必须检查距离，避免尝试步行超远距离（如机场到市区47km）
        if self.innercity_budget is not None and trans_type != "walk":
            # 仅对一般POI跳转强制优先walk，回酒店/返程由上游候选控制（含机场）
            if not (end and isinstance(end, str) and ("站" in end or "酒店" in end or "机场" in end)):
                # 🔧 关键修复：检查距离是否适合步行
                try:
                    walk_distance = self.calculate_distance(self.query, start, end)
                    MAX_FORCED_WALK = 3.0  # 强制步行的最大距离（km）
                    
                    if walk_distance is not None and walk_distance <= MAX_FORCED_WALK:
                        walk_call = 'goto("{city}", "{start}", "{end}", "{start_time}", "walk")'.format(
                            city=city, start=start, end=end, start_time=start_time
                        )
                        walk_info = self.env(walk_call)["data"]
                        if isinstance(walk_info, list):
                            print(f"[强制步行] {start} -> {end}, 距离{walk_distance:.2f}km ≤ {MAX_FORCED_WALK}km")
                            info = walk_info
                    else:
                        dist_str = f"{walk_distance:.2f}" if walk_distance is not None else "未知"
                        print(f"[跳过步行] {start} -> {end}, 距离{dist_str}km > {MAX_FORCED_WALK}km")
                except Exception as e:
                    # 距离计算失败，不强制步行
                    print(f"[跳过步行] 距离计算失败: {e}")

        # print(f"transport: {info}")

        if not isinstance(info, list):
            return "No solution"

        if len(info) == 3:
            info[1]["price"] = info[1]["cost"]
            info[1]["tickets"] = self.query["people_number"]
            info[1]["cost"] = info[1]["price"] * info[1]["tickets"]

            info[0]["price"] = info[0]["cost"]
            info[2]["price"] = info[2]["cost"]
        elif info[0]["mode"] == "taxi":
            info[0]["price"] = info[0]["cost"]
            info[0]["cars"] = int((self.query["people_number"] - 1) / 4) + 1
            info[0]["cost"] = info[0]["price"] * info[0]["cars"]
        elif info[0]["mode"] == "walk":
            info[0]["price"] = info[0]["cost"]

        return info

    def collect_intercity_transport(self, source_city, target_city, trans_type):

        info_return = self.env(
            "intercity_transport_select('{source_city}', '{target_city}', '{trans_type}')".format(
                source_city=source_city, target_city=target_city, trans_type=trans_type
            )
        )
        if not info_return["success"]:
            return pd.DataFrame([])
        trans_info = info_return["data"]
        # print(poi_info)
        while True:
            info_i = self.env("next_page()")["data"]
            if len(info_i) == 0:
                break
            else:
                trans_info = pd.concat([trans_info, info_i], axis=0, ignore_index=True)
        # print(poi_info)
        return trans_info
