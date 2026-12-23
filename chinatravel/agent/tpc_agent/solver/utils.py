import numpy as np
import math
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


class TimeOutError(Exception):
    def __init__(self, message="Searching TIME OUT !!!"):
        self.message = message
        super().__init__(self.message)

def time_to_minutes(tstr: str) -> int:
    """'HH:MM' -> 分钟"""
    h, m = map(int, tstr.split(":"))
    return h * 60 + m

def minutes_to_time(minutes: int) -> str:
    """分钟 -> 'HH:MM'"""
    h = minutes // 60
    m = minutes % 60
    return f"{h:02d}:{m:02d}"

def time_compare_if_earlier_equal(time_1, time_2):
    time1 = float(time_1.split(":")[0]) * 60 + float(time_1.split(":")[1])
    time2 = float(time_2.split(":")[0]) * 60 + float(time_2.split(":")[1])

    return time1 <= time2


def add_time_delta(time1, time_delta):
    hour, minu = int(time1.split(":")[0]), int(time1.split(":")[1])

    min_new = minu + time_delta

    if min_new >= 60:
        hour_new = hour + int(min_new / 60)
        min_new = min_new % 60
    else:
        hour_new = hour

    if hour_new < 10:
        time_new = "0" + str(hour_new) + ":"
    else:
        time_new = str(hour_new) + ":"
    if min_new < 10:

        time_new = time_new + "0" + str(min_new)
    else:
        time_new = time_new + str(min_new)

    return time_new

def get_time_delta(time1, time2):
    """
    计算 time1 和 time2 的时间差（分钟数）
    假设 time1 早于 time2，格式为 HH:MM
    """
    hour1, min1 = int(time1.split(":")[0]), int(time1.split(":")[1])
    hour2, min2 = int(time2.split(":")[0]), int(time2.split(":")[1])

    delta_minutes = (hour2 - hour1) * 60 + (min2 - min1)
    return delta_minutes


def calc_cost_from_itinerary_wo_intercity(itinerary, people_number):
    total_cost = 0
    for day in itinerary:
        for activity in day["activities"]:

            for transport in activity.get("transports", []):

                mode = transport["mode"]
                if mode == 'taxi':
                    if 'cars' in transport.keys():
                        total_cost += transport.get('cars', 0) * transport.get("cost", 0)
                    else:
                        total_cost += transport.get('tickets', 0) * transport.get("cost", 0)
                if mode == 'metro':
                    total_cost += transport.get('tickets', 0) * transport.get("cost", 0)

            # if activity["type"] == "airplane":
            #     total_cost += activity.get('tickets',0)*activity.get("cost", 0)

            # if activity["type"] == "train":
            #     total_cost += activity.get('tickets',0)*activity.get("cost", 0)

            if activity["type"] == "breakfest" or activity["type"] == "lunch" or activity["type"] == "dinner":
                total_cost += activity.get('cost', 0) * people_number

            # if activity["type"] == "accommodation":
            #     total_cost += activity.get('rooms',0)*activity.get("cost", 0)

            if activity["type"] == "attraction":
                total_cost += activity.get('tickets', 0) * activity.get("cost", 0)
    return total_cost


def mmr_algorithm(name_list, score, lambda_value=0.3):
    """
    MMR algorithm
    """
    return name_list

def extract_user_constraints_by_DSL(query, memory):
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

        attr_info = memory["attractions"]
        res_info = memory["restaurants"]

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
        # 通过 'r = ' 分割，得到每个独立的约束块
        dsl_parts = re.split(r'\s+r\s*=', dsl)
        # 第一个部分是主逻辑，后面的才是子约束
        if len(dsl_parts) > 1:
            for part in dsl_parts[1:]:
                # 为每个部分构建一个完整的（伪）DSL 字符串进行解析
                sub_dsl = f"result = {part}"
                results_list.append(parse_single_dsl(sub_dsl, query))

    # 如果没有子列表，则使用主结果构建
    if not results_list:
        results_list = [results_main]

    return results_main, results_list