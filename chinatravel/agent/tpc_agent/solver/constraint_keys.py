"""Ordered constraint fields whose values must be restored across OR branches."""

SOLVER_CONSTRAINT_KEYS = [
    'must_see_attraction', 'must_see_attraction_type', 'must_not_see_attraction',
    'must_not_see_attraction_type', 'only_free_attractions', 'must_visit_restaurant',
    'must_visit_restaurant_type', 'must_not_visit_restaurant', 'must_not_visit_restaurant_type',
    'activities_stay_time_dict', 'activities_arrive_time_dict', 'activities_leave_time_dict',
    'activities_visit_period_dict', 'must_live_hotel', 'must_not_live_hotel',
    'must_live_hotel_feature', 'must_not_live_hotel_feature', 'must_live_hotel_location_limit', 
    'must_live_hotel_price_per_person_per_night',  # 🔧 新增：人均每晚价格上限
    'bed_number', 'room_number', 'attraction_visit_order', 'must_innercity_transport',  # 🔧 语义：至少使用一次
    'must_not_innercity_transport', 'transport_rules_by_distance', 'must_depart_transport', 
    'must_return_transport', 'must_not_depart_transport', 'must_not_return_transport',
    'must_depart_train_id', 'must_return_train_id', 'must_depart_flight_id', 'must_return_flight_id',  # 🔧 新增：特定班次约束
    'must_depart_time_range', 'must_return_time_range',  # 🔧 新增：交通时间约束
    'must_depart_arrival_time_range', 'must_return_arrival_time_range',  # 🔧 新增：到达时间约束（可选）
    'attraction_budget', 'restaurant_budget', 'restaurant_price_per_person_max', 'hotel_budget', 'innercity_budget', 
    'intercity_budget', 'overall_budget', 'merged_budget_pool'  # 🔧 新增：合并预算约束池
]
