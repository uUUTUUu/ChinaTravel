"""Constraint key contract shared by extractors and compatibility API."""
ALLOWED_CONSTRAINT_KEYS = {
    "all_satisfy",
    # 景点相关
    "must_see_attraction",
    "must_see_attraction_type",
    "must_not_see_attraction",
    "must_not_see_attraction_type",
    "only_free_attractions",
    "attraction_visit_order",
    # 餐厅相关
    "must_visit_restaurant",
    "must_visit_restaurant_type",
    "must_not_visit_restaurant",
    "must_not_visit_restaurant_type",
    # 酒店相关
    "must_live_hotel",
    "must_not_live_hotel",
    "must_live_hotel_feature",
    "must_not_live_hotel_feature",
    "must_live_hotel_location_limit",
    "must_live_hotel_price_per_person_per_night",
    "must_live_hotel_budget",
    "bed_number",
    "room_number",
    # 交通相关
    "must_innercity_transport",
    "must_not_innercity_transport",
    "must_depart_transport",
    "must_return_transport",
    "must_not_depart_transport",
    "must_not_return_transport",
    "must_depart_train_id",  # 🔧 新增：去程必须的列车班次（如"G1974"）
    "must_return_train_id",  # 🔧 新增：返程必须的列车班次
    "must_depart_flight_id",  # 🔧 新增：去程必须的航班号（如"CA1234"）
    "must_return_flight_id",  # 🔧 新增：返程必须的航班号
    "transport_rules_by_distance",
    # 预算相关
    "overall_budget",
    "attraction_budget",
    "restaurant_budget",
    "restaurant_price_per_person_max",
    "hotel_budget",
    "innercity_budget",
    "intercity_budget",
    "merged_budget_pool",  # 🆕 新增：合并预算池
    # 时间相关
    "activities_arrive_time_dict",
    "activities_leave_time_dict",
    "activities_stay_time_dict",
    "activities_visit_period_dict",
    # 🔧 新增：交通时间约束
    "must_depart_time_range",  # 去程交通出发时间范围
    "must_return_time_range",  # 返程交通出发时间范围
    "must_depart_arrival_time_range",  # 去程交通到达时间范围
    "must_return_arrival_time_range",  # 返程交通到达时间范围
}
