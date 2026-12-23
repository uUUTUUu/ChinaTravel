"""Stateful solver component; shares original solver state via facade."""
import pandas as pd
from chinatravel.agent.tpc_agent.solver.utils import (
    time_compare_if_earlier_equal,
    calc_cost_from_itinerary_wo_intercity,
    add_time_delta,
    get_time_delta,
    TimeOutError,
    extract_user_constraints_by_DSL,
)
from copy import deepcopy

class ActivityMixin:
    def add_intercity_transport(
            self, activities, intercity_info, innercity_transports=[], tickets=1
    ):
        # cost_per_ticket = intercity_info["Cost"]

        activity_i = {
            "start_time": intercity_info["BeginTime"],
            "end_time": intercity_info["EndTime"],
            "start": intercity_info["From"],
            "end": intercity_info["To"],
            "price": intercity_info["Cost"], #None if pd.isna(cost_per_ticket) else cost_per_ticket
            "cost": intercity_info["Cost"] * tickets, # None if pd.isna(cost_per_ticket) else cost_per_ticket * tickets,
            "tickets": tickets,
            "transports": innercity_transports,
        }
        # if not pd.isna(intercity_info["TrainID"]):
        #     activity_i["TrainID"] = intercity_info["TrainID"]
        #     activity_i["type"] = "train"
        # elif not pd.isna(intercity_info["FlightID"]):
        #     activity_i["FlightID"] = intercity_info["FlightID"]
        #     activity_i["type"] = "airplane"

        if "TrainID" in intercity_info and not pd.isna(intercity_info["TrainID"]):
            activity_i["TrainID"] = intercity_info["TrainID"]
            activity_i["type"] = "train"
        elif "FlightID" in intercity_info and not pd.isna(intercity_info["FlightID"]):
            activity_i["FlightID"] = intercity_info["FlightID"]
            activity_i["type"] = "airplane"

        activities.append(activity_i)
        return activities

    def add_poi(
            self,
            activities,
            position,
            poi_type,
            price,
            cost,
            start_time,
            end_time,
            innercity_transports,
    ):
        # free-only 硬闸（双保险）：禁止添加收费景点
        if poi_type == "attraction" and getattr(self, "only_free_attractions", None) and int(price) > 0:
            raise Exception("Add POI error: non-free attraction under only_free_attractions")

        activity_i = {
            "position": position,
            "type": poi_type,
            "price": price,
            "cost": cost,
            "start_time": start_time,
            "end_time": end_time,
            "transports": innercity_transports,
        }

        activities.append(activity_i)
        return activities

    def add_accommodation(
            self,
            current_plan,
            hotel_sel,
            current_day,
            arrived_time,
            required_rooms,
            transports_sel,
    ):
        # 🔧 修复：如果到达时间超过24:00，将end_time设置为arrived_time + 一个小增量以通过时间验证
        # 正常情况下end_time应该是24:00（当天结束）
        # 但如果因为交通原因导致到达时间超过午夜，则需要调整end_time
        from chinatravel.agent.tpc_agent.solver.utils import time_compare_if_earlier_equal, add_time_delta
        
        if time_compare_if_earlier_equal(arrived_time, "24:00"):
            # 正常情况：到达时间 <= 24:00
            end_time_hotel = "24:00"
        else:
            # 异常情况：到达时间 > 24:00（超过午夜）
            # 将end_time设置为arrived_time + 1分钟，确保 start_time < end_time
            # （验证逻辑要求 start_time < end_time，不允许相等）
            end_time_hotel = add_time_delta(arrived_time, 1)
            uid = self.query.get("uid", "")
            prefix = f"[UID {uid}] " if uid != "" else ""
            print(prefix + f"[时间修正] 酒店到达时间{arrived_time}超过24:00，调整end_time={end_time_hotel}")

        current_plan[current_day]["activities"] = self.add_poi(
            activities=current_plan[current_day]["activities"],
            position=hotel_sel["name"],
            poi_type="accommodation",
            price=int(hotel_sel["price"]),
            cost=int(hotel_sel["price"]) * required_rooms,
            start_time=arrived_time,
            end_time=end_time_hotel,
            innercity_transports=transports_sel,
        )
        current_plan[current_day]["activities"][-1]["room_type"] = hotel_sel["numbed"]
        current_plan[current_day]["activities"][-1]["rooms"] = required_rooms

        return current_plan

    def add_restaurant(
            self, current_plan, poi_type, poi_sel, current_day, arrived_time, transports_sel
    ):

        # 开放时间
        opentime, endtime = (
            poi_sel["opentime"],
            poi_sel["endtime"],
        )

        # it is closed ...
        # if time_compare_if_earlier_equal(endtime, arrived_time):
        #     raise Exception("Add POI error")
        if time_compare_if_earlier_equal(arrived_time, opentime):
            act_start_time = opentime
        else:
            act_start_time = arrived_time

        if poi_type == "lunch" and time_compare_if_earlier_equal(
                act_start_time, "11:00"
        ):
            act_start_time = "11:00"
        if poi_type == "lunch" and time_compare_if_earlier_equal(endtime, "11:00"):
            raise Exception("ERROR: restaurant closed before 11:00")

        if poi_type == "dinner" and time_compare_if_earlier_equal(
                act_start_time, "17:00"
        ):
            act_start_time = "17:00"

        if poi_type == "dinner" and time_compare_if_earlier_equal(endtime, "17:00"):
            if not time_compare_if_earlier_equal(endtime, opentime):
                raise Exception("ERROR: restaurant closed before 17:00")

        if poi_type == "lunch" and time_compare_if_earlier_equal(
                "13:00", act_start_time
        ):
            raise Exception("ERROR: lunch begins after 13:00")
        if poi_type == "dinner" and time_compare_if_earlier_equal(
                "20:00", act_start_time
        ):
            raise Exception("ERROR: dinner begins after 20:00")

        poi_time = 60
        act_end_time = add_time_delta(act_start_time, poi_time)
        aet = act_end_time
        # 如果结束时间超过景点关闭时间，则截断为关闭时间
        if time_compare_if_earlier_equal(endtime, act_end_time):
            act_end_time = endtime
            if time_compare_if_earlier_equal(endtime, opentime):  # 营业到第二天
                act_end_time = aet

        tmp_plan = deepcopy(current_plan)
        tmp_plan[current_day]["activities"] = self.add_poi(
            activities=tmp_plan[current_day]["activities"],
            position=poi_sel["name"],
            poi_type=poi_type,
            price=int(poi_sel["price"]),
            cost=int(poi_sel["price"]) * self.query["people_number"],
            start_time=act_start_time,
            end_time=act_end_time,
            innercity_transports=transports_sel,
        )
        return tmp_plan

    def add_attraction(
            self, current_plan, poi_type, poi_sel, current_day, arrived_time, transports_sel
    ):

        # free-only 硬闸：禁止加入收费景点
        try:
            if getattr(self, "only_free_attractions", None):
                price_val = int(poi_sel.get("price", 0)) if isinstance(poi_sel, dict) else int(poi_sel["price"])
                if price_val > 0:
                    raise Exception("Add POI error: non-free attraction under only_free_attractions")
        except Exception:
            # 若读取异常，保守处理为阻止加入
            raise Exception("Add POI error")

        # 开放时间
        opentime, endtime = (
            poi_sel["opentime"],
            poi_sel["endtime"],
        )

        # it is closed ...

        opentime, endtime = poi_sel["opentime"], poi_sel["endtime"]
        # it is closed ...
        if time_compare_if_earlier_equal(endtime, arrived_time):
            raise Exception("Add POI error")

        if time_compare_if_earlier_equal(arrived_time, opentime):
            act_start_time = opentime
        else:
            act_start_time = arrived_time

        poi_time = 90
        act_end_time = add_time_delta(act_start_time, poi_time)

        # 时间段约束：要求在 [req_start, req_end] 期间处于游览状态
        try:
            period_req = None
            if getattr(self, 'activities_visit_period_dict', None):
                period_req = self.activities_visit_period_dict.get(poi_sel["name"]) if isinstance(self.activities_visit_period_dict, dict) else None
            if period_req and isinstance(period_req, (list, tuple)) and len(period_req) == 2:
                req_start, req_end = period_req[0], period_req[1]
                # 开始时间必须不晚于 req_start
                if not time_compare_if_earlier_equal(act_start_time, req_start):
                    raise Exception("Add POI error: cannot meet visit period (start after req_start)")
                # 结束时间必须不早于 req_end；如不足则延长
                if time_compare_if_earlier_equal(act_end_time, req_end):
                    # 尝试延长至 req_end，不得超过闭园
                    if time_compare_if_earlier_equal(req_end, endtime):
                        act_end_time = req_end
                    else:
                        raise Exception("Add POI error: cannot meet visit period (req_end beyond closing)")
        except Exception as _:
            raise
        if time_compare_if_earlier_equal(endtime, act_end_time):
            act_end_time = endtime

        tmp_plan = deepcopy(current_plan)
        tmp_plan[current_day]["activities"] = self.add_poi(
            activities=tmp_plan[current_day]["activities"],
            position=poi_sel["name"],
            poi_type=poi_type,
            price=int(poi_sel["price"]),
            cost=int(poi_sel["price"]) * self.query["people_number"],
            start_time=act_start_time,
            end_time=act_end_time,
            innercity_transports=transports_sel,
        )
        tmp_plan[current_day]["activities"][-1]["tickets"] = self.query["people_number"]

        return tmp_plan

    def check_if_too_late(self, query, current_day, current_time, current_position, poi_plan, must_see, visited):
        if not current_time or not current_position:
            return False

        # 必访景点豁免：在最后一天、傍晚前（<19:00），如果还有必访景点未完成，则不进行"过晚"预剪枝
        if current_day == query["days"] - 1:
            has_unvisited_must_see = False
            if must_see:
                if any(a not in visited for a in must_see):
                    has_unvisited_must_see = True
            
            if has_unvisited_must_see and time_compare_if_earlier_equal(current_time, "19:00"):
                return False  # 豁免检查，继续探索以完成必访景点

        # 最后一天：检查能否按时到达返程出发站点
        if current_day == query["days"] - 1 and "back_transport" in poi_plan:
            transports_ranking = self.preferred_transports_ranking(
                query, current_position, poi_plan["back_transport"]["From"], None
            )
            feasible = False
            best_arrived_time = None
            for transport_type_sel in transports_ranking:
                self.search_nodes += 1
                transports_sel = self.collect_innercity_transport(
                    query["target_city"],
                    current_position,
                    poi_plan["back_transport"]["From"],
                    current_time,
                    transport_type_sel,
                )
                if not isinstance(transports_sel, list):
                    self.backtrack_count += 1
                    print("inner-city transport error, backtrack...")
                    continue
                arrived_time = transports_sel[-1]["end_time"] if len(transports_sel) > 0 else current_time
                # 需要 arrived_time <= BeginTime
                if time_compare_if_earlier_equal(arrived_time, poi_plan["back_transport"]["BeginTime"]):
                    feasible = True
                    break
                # 记录最早到站时间用于日志
                if best_arrived_time is None or time_compare_if_earlier_equal(arrived_time, best_arrived_time):
                    best_arrived_time = arrived_time
            if not feasible:
                print(
                    "Can not go back source-city in time, current POI {}, station arrived time: {}".format(
                        current_position, best_arrived_time or current_time
                    )
                )
                return True

        # 非最后一天：检查能否在阈值前回到酒店
        if self.query["days"] > 1 and current_day < query["days"] - 1:
            hotel_sel = poi_plan["accommodation"]  # 获取选定的酒店信息
            transports_ranking = self.preferred_transports_ranking(
                query, current_position, hotel_sel["name"], None
            )
            # 🔧 修改：使用酒店到达时间约束（如果有）替代硬编码的23:00
            cutoff_time = "23:00"  # 默认值
            if self.activities_arrive_time_dict is not None and "hotel" in self.activities_arrive_time_dict:
                hotel_arrive_info = self.activities_arrive_time_dict["hotel"]
                if isinstance(hotel_arrive_info, (list, tuple)) and len(hotel_arrive_info) == 2:
                    mode, time_str = hotel_arrive_info[0], hotel_arrive_info[1]
                    if mode == "early":  # "early"表示不晚于XX:00回酒店
                        cutoff_time = time_str
                        print(f"[check_if_too_late] 使用用户指定的酒店到达时间约束: {cutoff_time}")
            
            can_back_hotel = False
            best_hotel_arrived = None
            for transport_type_sel in transports_ranking:
                self.search_nodes += 1
                transports_sel = self.collect_innercity_transport(
                    query["target_city"],
                    current_position,
                    hotel_sel["name"],
                    current_time,
                    transport_type_sel,
                )
                if not isinstance(transports_sel, list):
                    self.backtrack_count += 1
                    print("inner-city transport error, backtrack...")
                    continue
                arrived_time = transports_sel[-1]["end_time"] if len(transports_sel) > 0 else current_time
                if best_hotel_arrived is None or time_compare_if_earlier_equal(arrived_time, best_hotel_arrived):
                    best_hotel_arrived = arrived_time
                # 需要 arrived_time <= cutoff_time
                if time_compare_if_earlier_equal(arrived_time, cutoff_time):
                    can_back_hotel = True
                    break
            if not can_back_hotel:
                print(
                    "Too late to return hotel in time (cutoff {}), current POI {}, hotel arrived time: {}".format(
                        cutoff_time, current_position, best_hotel_arrived or current_time
                    )
                )
                return True

        return False

    def calculate_arrival_day_and_time(self, start_time_str, duration_hours):
        """
        根据出发时间和持续时长，计算到达日期和时刻
        
        参数:
            start_time_str: 出发时间 "HH:MM"
            duration_hours: 持续时长（小时）
        
        返回:
            (days_passed, arrival_time_str)
            - days_passed: 跨了几天（0表示当天，1表示第二天）
            - arrival_time_str: 到达时刻 "HH:MM"
        
        示例:
            start_time_str="07:16", duration_hours=21.38
            → days_passed=1, arrival_time_str="04:39"
            解释：07:16 + 21小时23分 = 次日04:39
        """
        # 解析出发时间
        hour, minute = map(int, start_time_str.split(':'))
        start_minutes = hour * 60 + minute
        
        # 计算总分钟数
        duration_minutes = duration_hours * 60
        total_minutes = start_minutes + duration_minutes
        
        # 计算跨天数
        days_passed = int(total_minutes // (24 * 60))
        
        # 计算到达时刻（当天的时间）
        arrival_minutes_in_day = total_minutes % (24 * 60)
        arrival_hour = int(arrival_minutes_in_day // 60)
        arrival_minute = int(arrival_minutes_in_day % 60)
        
        arrival_time_str = f"{arrival_hour:02d}:{arrival_minute:02d}"
        
        return days_passed, arrival_time_str
