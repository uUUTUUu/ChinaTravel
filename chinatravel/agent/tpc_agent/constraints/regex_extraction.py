"""Constraint processing component (assembled by ConstraintPipeline)."""
import re
from copy import deepcopy
from fuzzywuzzy import process as fuzzy_process
from chinatravel.agent.tpc_agent.resources.cuisine_food_mapping import get_food_cuisine_mapping, resolve_food_to_cuisine

class RegexExtractionMixin:
    def _extract_merged_budgets(self, text: str) -> list:
        """
        从文本中提取合并预算描述
        
        返回：[{"types": [], "total": X, "description": "..."}]
        """
        merged_budgets = []
        
        # 合并模式1: "门票市内交通费500"
        pattern1 = r'(门票|景点)(?:市内)?(?:交通|出行)费?.*?(\d+)'
        matches1 = re.finditer(pattern1, text)
        for match in matches1:
            # 检查是否有逗号分隔（如果有，说明是独立分项）
            matched_text = match.group(0)
            if '，' not in matched_text and ',' not in matched_text:
                cost = int(match.group(2))
                merged_budgets.append({
                    "types": ["attraction", "innercity"],
                    "total": cost,
                    "description": matched_text.strip()
                })
        
        # 合并模式2: "景点吃饭X元" / "游玩餐饮X元"
        pattern2 = r'(景点|游玩|参观)(?:吃饭|餐饮|美食)(?:不超过)?.*?(\d+)'
        matches2 = re.finditer(pattern2, text)
        for match in matches2:
            matched_text = match.group(0)
            if '，' not in matched_text and ',' not in matched_text:
                cost = int(match.group(2))
                merged_budgets.append({
                    "types": ["attraction", "restaurant"],
                    "total": cost,
                    "description": matched_text.strip()
                })
        
        # 合并模式3: "吃喝住X元" / "餐饮住宿X元"
        pattern3 = r'(吃喝|餐饮|吃饭)(?:住|住宿)(?:花费)?.*?(\d+)'
        matches3 = re.finditer(pattern3, text)
        for match in matches3:
            matched_text = match.group(0)
            if '，' not in matched_text and ',' not in matched_text:
                cost = int(match.group(2))
                merged_budgets.append({
                    "types": ["restaurant", "hotel"],
                    "total": cost,
                    "description": matched_text.strip()
                })
        
        # 合并模式4: "吃喝玩乐X元"
        pattern4 = r'吃喝玩乐.*?(\d+)'
        matches4 = re.finditer(pattern4, text)
        for match in matches4:
            cost = int(match.group(1))
            merged_budgets.append({
                "types": ["restaurant", "attraction"],
                "total": cost,
                "description": match.group(0).strip()
            })
        
        # 合并模式5: "住宿吃饭游玩X元"（三项合并）
        pattern5 = r'住宿.*?(?:吃饭|餐饮).*?(?:游玩|景点).*?预算.*?(\d+)'
        matches5 = re.finditer(pattern5, text)
        for match in matches5:
            matched_text = match.group(0)
            if '，' not in matched_text and ',' not in matched_text:
                cost = int(match.group(1))
                merged_budgets.append({
                    "types": ["hotel", "restaurant", "attraction"],
                    "total": cost,
                    "description": matched_text.strip()
                })
        
        # 合并模式6: "游玩买东西X元"（景点+购物，购物映射为景点）
        pattern6 = r'(游玩|玩|景点)(?:买|购物|买东西).*?(?:花费)?.*?(\d+)'
        matches6 = re.finditer(pattern6, text)
        for match in matches6:
            matched_text = match.group(0)
            if '，' not in matched_text and ',' not in matched_text:
                cost = int(match.group(2))
                # 购物也归为景点费用（系统无购物单独字段）
                merged_budgets.append({
                    "types": ["attraction"],  # 只用attraction覆盖
                    "total": cost,
                    "description": matched_text.strip()
                })
        
        # 去重：避免同一段文本被多个模式匹配
        seen_descriptions = set()
        unique_budgets = []
        for item in merged_budgets:
            desc = item['description']
            if desc not in seen_descriptions:
                seen_descriptions.add(desc)
                unique_budgets.append(item)
        
        if unique_budgets:
            print(f"[正则提取-合并预算] 检测到{len(unique_budgets)}个合并预算项")
            for item in unique_budgets:
                print(f"  → '{item['description']}' = {item['total']}元 (覆盖类型: {item['types']})")
        
        return unique_budgets

    def _extract_constraints_from_text(self, text: str, target_city: str = "", *, full_query: str = None) -> dict:
        """
        从给定的文本片段中提取所有支持的约束。
        这是一个统一的、基于正则表达式的提取器，用于补充LLM和在降级模式下使用。
        """
        constraints = {}
        
        full_query = text if full_query is None else full_query
        # 🆕 优先提取合并预算（避免被分项预算覆盖）
        merged_budgets = self._extract_merged_budgets(text)
        if merged_budgets:
            constraints["merged_budget_pool"] = merged_budgets
        # 跨城交通（优先稳态抽取）："选择/乘坐/搭乘/坐 火车/高铁/动车/飞机 出行"
        try:
            # 检查是否往返
            is_round_trip = bool(re.search(r'往返|双程', text))

            train_hit = False
            airplane_hit = False
            train_patterns = [
                r"(?:选择|乘坐|坐|搭乘)\s*(?:火车|高铁|动车)\s*(?:出行|前往|去|到|往返|回)?",  # 🔧 修复：移除贪婪匹配(?:.+?)?
                r"(?:乘|坐)\s*(?:火车|高铁|动车)",
                r"(?:火车|高铁|动车)\s*(?:出行|前往|往返)",
                r"需要\s*(?:火车|高铁)\s*票",
                r"订\s*(?:火车|高铁)票",
                r"买\s*(?:火车|高铁)票"
            ]
            air_patterns = [
                r"(?:选择|乘坐|坐|搭乘)\s*(?:飞机|航班)\s*(?:出行|前往|去|到|往返|回)?",  # 🔧 修复：移除贪婪匹配(?:.+?)?
                r"(?:乘|坐)\s*(?:飞机|航班)",
                r"(?:飞机|航班)\s*(?:出行|前往|往返)",
                r"需要\s*飞机\s*票",
                r"需要\s*机票",
                r"订机票",
                r"买机票",
                r"(?:要|需要)\s*航班"
            ]
            
            # 🔧 新增：排除误匹配（"火车穿楼"等非交通表达）
            exclusion_patterns = [
                r"火车穿",  # "火车穿楼/穿居住地"是景点，不是交通方式
                r"地铁.*?火车",  # "地铁的火车"是描述景点，不是交通
            ]
            
            # 检查是否有排除模式
            has_exclusion = any(re.search(exc, text) for exc in exclusion_patterns)
            
            if not has_exclusion:
                for p in train_patterns:
                    if re.search(p, text):
                        train_hit = True
                        break
            else:
                print(f"[正则提取-城际交通] 检测到景点描述关键词（如'火车穿楼'），不提取火车交通约束")
            
            for p in air_patterns:
                if re.search(p, text):
                    airplane_hit = True
                    break

            selected_modes = []
            if train_hit:
                selected_modes.append("train")
            if airplane_hit:
                selected_modes.append("airplane")
            
            if selected_modes:
                # 需求更新：用户只说"坐X去/坐X"，也视为往返同类方式
                constraints["must_depart_transport"] = selected_modes
                constraints["must_return_transport"] = selected_modes
                print(f"[正则提取-城际交通] 检测到往返交通方式: {selected_modes}")
        except Exception as e:
            print(f"[正则提取-城际交通] 提取时出错: {e}")
            pass
        
        # 🔧 新增：提取特定班次号（列车/航班）
        try:
            # 列车班次：G/K/T/Z/D/C + 数字（如G1974、K123、T456）
            train_id_pattern = r'(?:选择|乘坐|坐|搭乘)?(?:高铁|火车|动车|列车)?[：:]?\s*([GKDZC]\d{3,5})(?:次|号|次列车|次车)?'
            # 航班号：2-3个字母 + 4位数字（如CA1234、MU5678、CZ9012）
            flight_id_pattern = r'(?:选择|乘坐|坐|搭乘)?(?:航班|飞机)?[：:]?\s*([A-Z]{2,3}\d{3,4})(?:次|号|航班)?'
            
            # 去程班次
            train_match = re.search(train_id_pattern, text)
            flight_match = re.search(flight_id_pattern, text)
            
            if train_match:
                train_id = train_match.group(1)
                # 判断是去程还是返程
                if re.search(r'(返程|返回|回).*?' + re.escape(train_id), text):
                    constraints["must_return_train_id"] = train_id
                elif re.search(r'(去程|去|出发|前往).*?' + re.escape(train_id), text) or not re.search(r'返程|返回|回', text):
                    # 如果明确说去程，或者没说返程，默认是去程
                    constraints["must_depart_train_id"] = train_id
                
                # 🔧 特殊处理：如果提到了出发/到达城市和时间，根据方向判断
                # 如："07：17从上海虹桥出发，18：28到达成都东"
                # 需要结合query中的start_city和target_city来判断方向
                if target_city:
                    # 检查是否有"从X出发，到达Y"的模式，结合城市判断
                    city_direction_pattern = rf'从\s*([^，。\s]+?)\s*出发.*?到达\s*([^，。\s]+?)(?:，|。|$)'
                    city_match = re.search(city_direction_pattern, text)
                    if city_match:
                        from_city_part = city_match.group(1)
                        to_city_part = city_match.group(2)
                        # 检查是否匹配目标城市
                        if target_city in from_city_part:
                            # "从target_city出发" → 这是返程（从目标城市返回出发城市）
                            constraints.pop("must_depart_train_id", None)
                            constraints["must_return_train_id"] = train_id
                        elif target_city in to_city_part:
                            # "到达target_city" → 这是去程（从出发城市到目标城市）
                            constraints.pop("must_return_train_id", None)
                            constraints["must_depart_train_id"] = train_id
            
            if flight_match:
                flight_id = flight_match.group(1)
                # 判断是去程还是返程
                if re.search(r'(返程|返回|回).*?' + re.escape(flight_id), text):
                    constraints["must_return_flight_id"] = flight_id
                elif re.search(r'(去程|去|出发|前往).*?' + re.escape(flight_id), text) or not re.search(r'返程|返回|回', text):
                    constraints["must_depart_flight_id"] = flight_id
                
                # 🔧 特殊处理：如果提到了出发/到达城市和时间，根据方向判断
                if target_city:
                    city_direction_pattern = rf'从\s*([^，。\s]+?)\s*出发.*?到达\s*([^，。\s]+?)(?:，|。|$)'
                    city_match = re.search(city_direction_pattern, text)
                    if city_match:
                        from_city_part = city_match.group(1)
                        to_city_part = city_match.group(2)
                        if target_city in from_city_part:
                            constraints.pop("must_depart_flight_id", None)
                            constraints["must_return_flight_id"] = flight_id
                        elif target_city in to_city_part:
                            constraints.pop("must_return_flight_id", None)
                            constraints["must_depart_flight_id"] = flight_id
        except Exception as e:
            print(f"[班次提取] 提取班次号时出错: {e}")
        # 顺序约束：先A，再B（也匹配"然后/之后"）
        order_patterns = [
            r"先去\s*([^，。\n]+?)\s*(?:，|,)?\s*(?:再去|然后|之后)\s*([^，。\n]+?)\s*(?:[，。\n]|$)",
            r"先到\s*([^，。\n]+?)\s*(?:，|,)?\s*(?:再到|然后|之后)\s*([^，。\n]+?)\s*(?:[，。\n]|$)",
        ]
        for ptn in order_patterns:
            m = re.search(ptn, text)
            if m:
                a = m.group(1).strip()
                b = m.group(2).strip()
                if a and b:
                    constraints["attraction_visit_order"] = [a, b]
                    # 同步 must 列表：餐厅名称优先归入餐厅，否则归为景点
                    def is_restaurant(name: str) -> bool:
                        return isinstance(name, str) and any(kw in name for kw in ['·餐厅', '·中餐厅', '·西餐厅', '·料理', '·食府', '餐厅', '料理', '食府', '酒楼', '饭店'])
                    for name in [a, b]:
                        if is_restaurant(name):
                            constraints.setdefault('must_visit_restaurant', [])
                            if name not in constraints['must_visit_restaurant']:
                                constraints['must_visit_restaurant'].append(name)
                        else:
                            constraints.setdefault('must_see_attraction', [])
                            if name not in constraints['must_see_attraction']:
                                constraints['must_see_attraction'].append(name)
                break


        # 预算
        budget_patterns = [
            (r'(?:在)?住宿(?:上)?(?:的)?预算(?:为)?([0-9.]+)', "hotel_budget"),
            (r'(?:在)?(?:游览|景点)(?:上)?(?:的)?预算(?:为)?([0-9.]+)', "attraction_budget"),
            (r'(?:在)?(?:餐饮|吃饭|就餐|用餐)(?:上)?(?:的)?预算(?:为)?([0-9.]+)', "restaurant_budget"),  # 🔧 添加"用餐"
            (r'(?:跨城市|城际)交通(?:的)?预算(?:为)?([0-9.]+)', "intercity_budget"),
            (r'(?:市内|城内)(?:交通|出行)(?:的)?预算(?:为)?([0-9.]+)', "innercity_budget"),  # 🔧 添加"城内出行"
            # 🔧 修复：总预算/总花费优先匹配（允许中间有其他词）
            (r'总预算[^，。]*?(\d+)', 'overall_budget'),  # "总预算11000"、"三人总预算11000"
            (r'总花费[^，。]*?(\d+)', 'overall_budget'),  # "总花费11000"、"三人总花费11000"
            (r'(?:全部|总共|一共)(?:花费|预算|费用)[^，。]*?(\d+)', 'overall_budget'),  # "全部花费11000"、"总共费用11000"
            # 🔧 修复：通用预算匹配时，需要排除其他预算类型的前缀（负向前瞻）
            (r'(?<!住宿)(?<!游览)(?<!景点)(?<!餐饮)(?<!吃饭)(?<!就餐)(?<!用餐)(?<!交通)(?<!出行)(?:预算|花费)[不超过为]*([0-9.]+)', 'overall_budget'),  # 通用预算，但排除"住宿预算"等
            (r'(\d+)元以内', 'overall_budget'),
        ]
        
        # 🔧 新增：从预算类型推断交通方式
        # 检测"机票预算" → 暗示坐飞机往返
        if re.search(r'机票(?:的)?预算|飞机票(?:的)?预算|航班(?:的)?预算', text):
            if 'must_depart_transport' not in constraints:
                constraints['must_depart_transport'] = ['airplane']
                print(f"[预算推断] 检测到'机票预算' → 推断去程交通方式: airplane")
            if 'must_return_transport' not in constraints:
                constraints['must_return_transport'] = ['airplane']
                print(f"[预算推断] 检测到'机票预算' → 推断返程交通方式: airplane")
        
        # 检测"火车票预算" → 暗示坐火车往返
        if re.search(r'火车票(?:的)?预算|高铁票(?:的)?预算|动车票(?:的)?预算|列车票(?:的)?预算', text):
            if 'must_depart_transport' not in constraints:
                constraints['must_depart_transport'] = ['train']
                print(f"[预算推断] 检测到'火车票预算' → 推断去程交通方式: train")
            if 'must_return_transport' not in constraints:
                constraints['must_return_transport'] = ['train']
                print(f"[预算推断] 检测到'火车票预算' → 推断返程交通方式: train")
        # 新增：人均每顿预算（如：人均每顿不超过70元、人均一顿70以内、人均每餐<=70）
        per_meal_pp_patterns = [
            r'人均(?:每顿|一顿|每餐)[不超过<=]*\s*([0-9.]+)\s*元?',
            r'每顿人均[不超过<=]*\s*([0-9.]+)\s*元?',
            r'人均[不超过<=]*\s*([0-9.]+)\s*元?\s*(?:一顿|一餐|每顿|每餐)'
        ]
        # 🔧 新增：人均每晚价格上限（仅提取明确的"人均"表述，其他交给 Critic 处理）
        # 注意：对于"酒店没往那300元"这种，需要知道人数才能计算人均价格，交给 Critic 处理
        hotel_price_patterns = [
            r'人均(?:每晚|没往那|一晚).*?[不能超过|不超过|不要超过]*\s*([0-9.]+)',  # "人均每晚300"
            r'(?:每晚|没往那|一晚).*?人均.*?[不能超过|不超过|不要超过]*\s*([0-9.]+)',  # "每晚人均300"
        ]
        for pattern in hotel_price_patterns:
            match = re.search(pattern, text)
            if match:
                constraints["must_live_hotel_price_per_person_per_night"] = float(match.group(1))
                print(f"[正则提取-人均价格] 提取到明确的人均每晚价格: {match.group(1)}元")
                break
        
        for pattern, budget_type in budget_patterns:
            match = re.search(pattern, text)
            if match and budget_type not in constraints:
                constraints[budget_type] = float(match.group(1))

        for pattern in per_meal_pp_patterns:
            match = re.search(pattern, text)
            if match and 'restaurant_price_per_person_max' not in constraints:
                constraints['restaurant_price_per_person_max'] = float(match.group(1))
                break

        # 市内交通
        transport_map = {'地铁': 'metro', '公交': 'bus', '出租车': 'taxi', '步行': 'walk', '打车': 'taxi'}
        
        # "只" (only)
        match_only = re.search(r'只(?:能|使用|坐|乘坐|搭乘)\s*(地铁|公交|出租车|步行)', text)
        if match_only:
            mode_cn = match_only.group(1)
            if mode_cn in transport_map:
                constraints['must_innercity_transport'] = [transport_map[mode_cn]]
        
        # 🔧 新增：否定表达识别（"不打车"、"不坐地铁"）
        not_transport_patterns = [
            (r'不(?:打车|坐出租车|叫车|用出租车|要出租车)', 'taxi'),
            (r'不(?:坐|乘|乘坐|搭|搭乘)\s*地铁', 'metro'),
            (r'不(?:走路|步行)', 'walk'),
        ]
        
        not_transports = []
        for pattern, mode in not_transport_patterns:
            if re.search(pattern, text):
                not_transports.append(mode)
                print(f"[正则提取-交通禁止] 检测到否定表达 → must_not_innercity_transport: {mode}")
        
        if not_transports:
            constraints['must_not_innercity_transport'] = not_transports

        # 交通距离规则
        transport_rules = []
        # 超过X
        match_gt = re.search(r'距离(?:超过|大于)([0-9.]+)(?:千米|公里).*?则(.+?)(?:出行|前往)', text)
        if match_gt:
            distance, transport_desc = float(match_gt.group(1)), match_gt.group(2).strip()
            transport_type = [t for t, kws in [('taxi', ['打车', 'taxi', '出租']), ('metro', ['地铁', 'metro']), ('walk', ['步行', 'walk', '走路'])] if any(kw in transport_desc for kw in kws)]
            if transport_type:
                transport_rules.append({"min_distance": distance, "max_distance": None, "transport_type": transport_type})
        # 小于X
        match_lt = re.search(r'距离(?:小于|不超过|少于)([0-9.]+)(?:千米|公里).*?则(.+?)(?:出行|前往)', text)
        if match_lt:
            distance, transport_desc = float(match_lt.group(1)), match_lt.group(2).strip()
            transport_type = [t for t, kws in [('taxi', ['打车', 'taxi', '出租']), ('metro', ['地铁', 'metro']), ('walk', ['步行', 'walk', '走路'])] if any(kw in transport_desc for kw in kws)]
            if transport_type:
                transport_rules.append({"min_distance": None, "max_distance": distance, "transport_type": transport_type})
        if transport_rules:
            constraints["transport_rules_by_distance"] = transport_rules
        
        # 停留时间
        stay_dict = {m.group(1).strip(): int(m.group(2)) for m in re.finditer(r'在(.+?)停留不少于(\d+)分钟', text)}
        if stay_dict:
            constraints["activities_stay_time_dict"] = stay_dict

        # 到达/离开时间
        # 关键修复：避免将"早于/晚于"在" 不早于/不晚于"中被二次匹配，使用负向断言排除前缀"不"
        time_patterns = [
            (r'(?:不早于|(?<!不)晚于)(\d{1,2}):(\d{2})离开(.+?)(?:[，。\n]|$)', "activities_leave_time_dict", "late"),
            (r'(?:不晚于|(?<!不)早于)(\d{1,2}):(\d{2})离开(.+?)(?:[，。\n]|$)', "activities_leave_time_dict", "early"),
            (r'(?:不早于|(?<!不)晚于)(\d{1,2}):(\d{2})到达(.+?)(?:[，。\n]|$)', "activities_arrive_time_dict", "late"),
            (r'(?:不晚于|(?<!不)早于)(\d{1,2}):(\d{2})到达(.+?)(?:[，。\n]|$)', "activities_arrive_time_dict", "early"),
        ]
        
        # 🆕 酒店时间约束的特殊处理（优先处理，避免被景点时间规则覆盖）
        hotel_time_patterns = [
            # 离开酒店时间（不早于XX:00离开酒店/出发）- 支持"09:00"和"9点"两种格式
            (r'(?:不早于|(?<!不)晚于|能够)(\d{1,2})(?:点|[:：])(\d{2})?(?:后)?(?:离开酒店|出发)', "activities_leave_time_dict", "late", "hotel"),
            (r'(\d{1,2})(?:点|[:：])(\d{2})?(?:后)(?:才能)?(?:离开酒店|出发)', "activities_leave_time_dict", "late", "hotel"),
            # 回到酒店时间（不晚于XX:00回到酒店）- 支持"18:00"和"6点"两种格式
            (r'(?:不晚于|(?<!不)早于)(\d{1,2})(?:点|[:：])(\d{2})?(?:前)?(?:回到酒店|回酒店)', "activities_arrive_time_dict", "early", "hotel"),
            (r'(\d{1,2})(?:点|[:：])(\d{2})?(?:前)(?:必须)?(?:回到酒店|回酒店)', "activities_arrive_time_dict", "early", "hotel"),
        ]
        
        for pattern, key, mode, poi_name in hotel_time_patterns:
            for match in re.finditer(pattern, text):
                hour = int(match.group(1))
                minute_str = match.group(2) if match.group(2) else "00"  # 如果没有分钟，默认为00
                minute = int(minute_str)
                
                # 🔧 智能判断：对于"回到酒店"/"回酒店"且时间<12点，理解为下午/晚上（+12小时）
                matched_text = match.group(0)
                if ("回到酒店" in matched_text or "回酒店" in matched_text) and hour < 12:
                    # "6点前回到酒店"应该是18:00，不是06:00
                    hour += 12
                    print(f"[正则提取-酒店时间-语义修正] '{matched_text}' 中的 {hour-12}点 理解为下午/晚上 {hour}点")
                
                time_str = f"{hour:02d}:{minute:02d}"
                if key not in constraints:
                    constraints[key] = {}
                constraints[key][poi_name] = [mode, time_str]
                print(f"[正则提取-酒店时间] {key}['{poi_name}'] = [{mode}, {time_str}] (匹配原文: '{matched_text}')")
        
        # 景点时间约束
        for pattern, key, mode in time_patterns:
            for match in re.finditer(pattern, text):
                time_str = f"{match.group(1).zfill(2)}:{match.group(2)}"
                poi = match.group(3).strip()
                if key not in constraints:
                    constraints[key] = {}
                # 若已存在冲突值，优先保留含"不"的语义（late/early以不前缀为准）
                existing = constraints[key].get(poi)
                if existing is None:
                    constraints[key][poi] = [mode, time_str]
                else:
                    # 如果任何一侧为 late（来自"不早于/晚于"组合），以 late 为准
                    if existing[0] != mode:
                        if mode == 'late':
                            constraints[key][poi] = [mode, time_str]

        # 时间段约束：在HH:MM到HH:MM之间游览POI
        period_matches = list(re.finditer(r'在(\d{1,2}):(\d{2})到(\d{1,2}):(\d{2})之间游览(.+?)(?:[，。\n]|$)', text))
        if period_matches:
            period_dict = {}
            for m in period_matches:
                start_t = f"{m.group(1).zfill(2)}:{m.group(2)}"
                end_t = f"{m.group(3).zfill(2)}:{m.group(4)}"
                poi_name = m.group(5).strip()
                period_dict[poi_name] = [start_t, end_t]
            constraints["activities_visit_period_dict"] = period_dict
            # 确保对应POI加入必游列表
            if "must_see_attraction" not in constraints:
                constraints["must_see_attraction"] = []
            for poi in period_dict.keys():
                if poi not in constraints["must_see_attraction"]:
                    constraints["must_see_attraction"].append(poi)
            
        # 房型要求/酒店类型
        if "bed_number" not in constraints:
            if re.search(r'单床房|大床房', text):
                constraints["bed_number"] = 1
            elif re.search(r'双床房|标间', text):
                constraints["bed_number"] = 2

        # 酒店特征（用于 featurehoteltype 匹配）
        hotel_feature_kws = [
            "24小时前台", "Boss推荐", "SPA", "中式庭院", "亲子主题房", "会议厅", "位置超好", "停车场",
            "健身室", "儿童乐园", "儿童俱乐部", "儿童泳池", "充电桩", "免费停车", "农家乐", "别墅",
            "动人夜景", "历史名宅", "厨房", "商务中心", "四合院", "园林建筑", "多功能厅", "套房",
            "宠物友好", "客栈", "家庭房", "小而美", "山景房", "影音房", "情侣房", "拍照出片",
            "提前入园", "日光浴场", "智能客控", "智能马桶", "机器人服务", "桌球室", "桑拿", "棋牌室",
            "民宿", "江河景房", "泳池", "洗衣房", "洗衣服务", "洗衣机", "海景房", "温泉",
            "温泉泡汤", "湖景房", "湖畔美居", "特色住宿", "电竞房", "电竞酒店", "私人泳池", "私汤房",
            "空气净化器", "空调", "穿梭机场班车", "窗外好景", "管家服务", "网红泳池", "美食酒店", "老洋房",
            "自营亲子房", "自营影音房", "自营舒睡房", "茶室", "行政酒廊", "行李寄存", "设计师酒店",
            "迷人海景", "酒店公寓"
        ]
        
        # 🔧 星级/价格等级关键词（需要过滤掉，不是具体设施）
        star_rating_keywords = ["星级", "星", "四星", "五星", "三星", "经济型", "豪华型", "高端", "中端", "低端"]
        
        # 区分"希望"与"不希望"的酒店特征
        must_features, must_not_features = set(), set()
        for feat in hotel_feature_kws:
            # 否定优先：不希望/不要/不想 + 入住 + 特征
            if re.search(rf"不(?:希望|想|要).*?入住.*?{re.escape(feat)}", text):
                must_not_features.add(feat)
            # 肯定：希望/想/要 + 入住 + 特征（需排除否定情况）
            elif re.search(rf"(?:希望|想|要).*?入住.*?{re.escape(feat)}", text):
                must_features.add(feat)
        
        # 🔧 子串去重：移除被其他特征包含的短词（如"泳池"被"私人泳池"包含）
        def remove_substring_features(features):
            """移除被其他特征完全包含的短特征"""
            features_list = sorted(features, key=len, reverse=True)  # 按长度降序
            result = []
            for feat in features_list:
                # 检查是否被已添加的更长特征包含
                is_substring = any(feat in longer and feat != longer for longer in result)
                if not is_substring:
                    result.append(feat)
            return result
        
        if must_features:
            must_features = remove_substring_features(must_features)
            constraints["must_live_hotel_feature"] = sorted(must_features)
        if must_not_features:
            must_not_features = remove_substring_features(must_not_features)
            constraints["must_not_live_hotel_feature"] = sorted(must_not_features)

        # 景点类型（must_see_attraction_type / must_not_see_attraction_type）
        attraction_types = [
            "人文景观", "公园", "其它", "博物馆/纪念馆", "历史古迹", "商业街区", "园林",
            "图书馆/纪念馆", "大学校园", "文化旅游区", "游乐园/体育娱乐", "红色景点",
            "美术馆/艺术馆", "自然风光"
        ]
        see_types, not_see_types = set(), set()
        
        # 🔧 模糊表达语义映射（优先级最高，按顺序匹配）
        # Step 0: 红色旅游（独立类型，最高优先级）
        red_pattern = r"红色旅游|红色线路|红色景点|红色文化|革命遗址|革命纪念"
        if re.search(rf"(?:偏|想|去|玩|游览|参观)?.*?(?:{red_pattern})", text):
            see_types.add("红色景点")
            print(f"[模糊映射-红色旅游] 检测到红色关键词 → 红色景点")
        
        # Step 1: 历史相关（不包括"红色"）
        history_pattern = r"名胜古迹|历史遗址|历史文化遗产|历史古迹|历史景点|古代遗迹|历史人文|有历史的|历史底蕴|历史文化"
        # 排除"红色"修饰的历史表达
        if re.search(rf"(?:看|游览|参观|逛|玩|想|去|多)(?:一些|几个|多个)?.*?(?:{history_pattern})", text) and not re.search(r"红色", text):
            see_types.add("历史古迹")
            print(f"[模糊映射-历史优先] 检测到历史关键词 → 历史古迹")
            # 检测"历史文化"复合表达：同时添加"文化旅游区"
            if re.search(r"历史文化", text):
                see_types.add("文化旅游区")
                print(f"[模糊映射-复合] 检测到'历史文化'复合表达 → 同时添加文化旅游区")
        
        # Step 2: 纯文化相关（无"历史"修饰时才生效）
        # 🔧 增强：支持"XX文化"通用模式（如"金石文化"、"茶文化"、"丝绸文化"）
        culture_specific_pattern = r"(?:看|看看|感受|体验|了解|欣赏).*?(?:[\u4e00-\u9fa5]{2,4}文化)"  # "看看金石文化"
        culture_general_pattern = r"(?:看|游览|参观|逛|玩|想|去|多)(?:一些|几个|多个)?.*?(?:文化特色|文化氛围|当地文化|文化底蕴|文化景点|有文化特色)"
        
        if re.search(culture_specific_pattern, text) or re.search(culture_general_pattern, text):
            see_types.add("文化旅游区")
            print(f"[模糊映射-纯文化] 检测到文化关键词（无历史修饰） → 文化旅游区")
        
        # Step 3: 购物/商业活动相关（独立匹配，动词范围更广）
        shopping_base_pattern = (
            r"购物|逛街|买东西|购物中心|商场|商业区|逛商场|百货|"
            r"美食广场|美食城|小吃街|夜市|"  # 餐饮商业场所
            r"乐器店|琴行|书店|花店|文具店|玩具店|服装店|鞋店"  # 专业商店
        )
        shopping_verb_pattern = r"(?:逛|去看|想看|去逛|看看)(?:一些|几个|多个)?.*?店"
        
        if re.search(rf"(?:想|要|去|逛|看|买)?.*?(?:{shopping_base_pattern})", text):
            see_types.add("商业街区")
            print(f"[模糊映射-购物/商业] 检测到商业活动关键词 → 商业街区")
        elif re.search(shopping_verb_pattern, text):
            # 检查是否是酒店/餐厅（排除误判）
            match_obj = re.search(shopping_verb_pattern, text)
            if match_obj:
                matched_text = match_obj.group(0)
                # 排除：酒店、餐厅、料理店
                if not re.search(r"酒店|宾馆|客栈|民宿|旅店|饭店|餐厅|料理|食府|酒楼", matched_text):
                    see_types.add("商业街区")
                    print(f"[模糊映射-购物/商业] 检测到'逛店'模式 → 商业街区 (匹配: '{matched_text}')")
        
        # 🔧 Step 3.5: 特殊复合表达处理（在通用映射之前，优先级更高）
        # "江南水乡的风景" → 同时提取园林和自然风光
        if re.search(r"(?:江南|水乡).*?(?:风景|风光|景色)", text):
            see_types.add("园林")
            see_types.add("自然风光")
            print(f"[模糊映射-复合] 检测到'江南水乡的风景' → 同时添加园林+自然风光")
        
        # Step 4: 其他类型映射
        # 🔧 调整顺序：风景优先匹配（独立信号），然后才是其他类型
        other_mappings = {
            # 优先级1：风景类关键词（独立信号，总是添加自然风光）
            r"风景|风光|景色": "自然风光",  # 🔧 新增：风景作为独立信号
            r"自然风景|山水|自然景观|自然风光|风景名胜|大好河山|河山": "自然风光",
            # 优先级2：其他类型
            r"博物馆|展览馆": "博物馆/纪念馆",
            r"(?<!中山)公园|绿地": "公园",  # 负向断言避免匹配"中山公园"等具体名称
            r"园林|古典园林|江南园林|水乡": "园林",  # 🔧 "水乡"也关联园林
        }
        
        for pattern, mapped_type in other_mappings.items():
            # 检查是否提及（包含量词如"一些"，以及"体验"等动词）
            # 🔧 支持"体验"、"见识"等动词（如"体验一下大好河山"）
            if re.search(rf"(?:看|游览|参观|逛|玩|体验|见识|感受)(?:一些|几个|多个|一下)?.*?(?:{pattern})", text):
                see_types.add(mapped_type)  # add操作允许累加，不会覆盖
                print(f"[模糊映射] 检测到'{pattern}' → {mapped_type}")
        
        # 🔧 处理"除了X"/"排除X"的排除逻辑（括号内或逗号后）
        exclude_patterns = [
            r"(?:除了|排除|不包括|不含)\s*([^，。）\n]+)",  # 匹配"除了X"
            r"[(（]\s*(?:除了|排除|不包括)\s*([^)）]+)\s*[)）]",  # 匹配"(除了X)"
        ]
        for exc_pattern in exclude_patterns:
            matches = re.finditer(exc_pattern, text)
            for m in matches:
                excluded_content = m.group(1).strip()
                # 尝试匹配到类型
                type_mappings = {
                    "博物馆": "博物馆/纪念馆",
                    "展览馆": "博物馆/纪念馆",
                    "火锅": "火锅",
                    "川菜": "川菜",
                    "粤菜": "粤菜",
                    "江浙菜": "江浙菜",
                    "公园": "公园",
                }
                for keyword, attr_type in type_mappings.items():
                    if keyword in excluded_content:
                        # 判断是景点还是餐厅
                        if attr_type in ["博物馆/纪念馆", "公园", "历史古迹", "自然风光"]:
                            not_see_types.add(attr_type)
                            print(f"[排除逻辑] 检测到'除了{keyword}' → must_not_see_attraction_type: {attr_type}")
                        else:
                            # 餐厅类型
                            if "must_not_visit_restaurant_type" not in constraints:
                                constraints["must_not_visit_restaurant_type"] = []
                            if attr_type not in constraints["must_not_visit_restaurant_type"]:
                                constraints["must_not_visit_restaurant_type"].append(attr_type)
                                print(f"[排除逻辑] 检测到'除了{keyword}' → must_not_visit_restaurant_type: {attr_type}")
        
        for t in attraction_types:
            # 特殊处理"其它"类型（单字不需要动词）
            if t == "其它":
                if re.search(r"不(?:希望|想|要)(?:游览)?其[它他]", text):
                    not_see_types.add(t)
                elif re.search(r"(?:希望|想|要)(?:游览)?其[它他]", text):
                    see_types.add(t)
            else:
                # 否定优先：不希望/不要/不想 + (游览|参观|游玩)? + 类型
                if re.search(rf"不(?:希望|想|要)(?:游览|参观|游玩)?.*?{re.escape(t)}", text):
                    not_see_types.add(t)
                # 肯定：希望/想/要 + (只)? + (游览|参观|游玩)? + 类型
                elif re.search(rf"(?:希望|想|要).*?(?:只)?(?:游览|参观|游玩)?.*?{re.escape(t)}", text):
                    see_types.add(t)
        if see_types:
            constraints["must_see_attraction_type"] = sorted(list(see_types))
        if not_see_types:
            constraints["must_not_see_attraction_type"] = sorted(list(not_see_types))

        # 🔧 简单餐厅/景点名称提取（兜底模式）
        # 匹配："希望尝试/游览 以下餐厅/景点[：:] XXX [和 YYY]"
        simple_restaurant_patterns = [
            r'(?:希望|想|要)(?:尝试|去|吃).*?以下餐厅[：:]\s*(.+?)(?:\n|$)',
            r'(?:希望|想|要)(?:尝试|去|吃).*?餐厅[：:]\s*(.+?)(?:\n|$)',
        ]
        for pattern in simple_restaurant_patterns:
            match = re.search(pattern, text)
            if match:
                content = match.group(1).strip()
                # 用"和"分割多个餐厅
                restaurant_names = [n.strip() for n in re.split(r'\s+和\s+', content) if n.strip()]
                if restaurant_names:
                    constraints["must_visit_restaurant"] = restaurant_names
                    print(f"[正则提取] 简单餐厅格式: {restaurant_names}")
                    break
        
        # 简单景点名称提取（增强口语化支持）
        simple_attraction_patterns = [
            r'(?:希望|想|要)(?:游览|去|参观).*?以下景点[：:]\s*(.+?)(?:\n|$)',
            r'(?:希望|想|要)(?:游览|去|参观).*?景点[：:]\s*(.+?)(?:\n|$)',
        ]
        for pattern in simple_attraction_patterns:
            match = re.search(pattern, text)
            if match:
                content = match.group(1).strip()
                attraction_names = [n.strip() for n in re.split(r'\s+和\s+', content) if n.strip()]
                if attraction_names:
                    constraints["must_see_attraction"] = attraction_names
                    print(f"[正则提取] 简单景点格式: {attraction_names}")
                    break
        
        # 🔧 新增：提取口语化的景点名称（"想去看看西湖"、"打卡故宫"等）
        # 🔧 修改：不再检查是否已有景点，总是扫描并合并（补充LLM遗漏的）
        oral_attraction_patterns = [
            r'(?:想去?)?看看([^，。\s]+?(?:湖|山|塔|寺|庙|宫|园|馆|城|楼|桥|河|江))(?:[，。\s]|$)',  # "看看西湖"
            r'打卡([^，。\s]+?(?:湖|山|塔|寺|庙|宫|园|馆|城|楼|桥|河|江))(?:[，。\s]|$)',  # "打卡西湖"
            r'逛逛([^，。\s]+?(?:湖|山|塔|寺|庙|宫|园|馆|城|楼|桥|河|江))(?:[，。\s]|$)',  # "逛逛西湖"
            r'去看一?看([^，。\s]+?(?:湖|山|塔|寺|庙|宫|园|馆|城|楼|桥|河|江))(?:[，。\s]|$)',  # "去看西湖"
        ]
        oral_attractions = []
        for pattern in oral_attraction_patterns:
            matches = re.findall(pattern, text)
            for match in matches:
                attraction_name = match.strip()
                # 🔧 清理可能的动词前缀（防御性处理）
                verb_prefixes = ['看', '去', '玩', '逛', '打', '卡']
                for verb in verb_prefixes:
                    if attraction_name.startswith(verb) and len(attraction_name) > len(verb) + 1:
                        attraction_name = attraction_name[len(verb):]
                        break
                
                if len(attraction_name) >= 2 and len(attraction_name) <= 10:  # 合理长度
                    oral_attractions.append(attraction_name)
        
        # 🔧 新增：提取"打卡"列举的景点（包括口语化描述）
        # 匹配："打卡一下，像XXX，YYY，还有ZZZ"
        checkin_list_pattern = r'打卡[^，。]*?(?:像|比如|如|例如)[：:]?\s*(.+?)(?:，总|。|$)'
        checkin_match = re.search(checkin_list_pattern, text)
        if checkin_match:
            checkin_content = checkin_match.group(1)
            # 分割列举的景点（用"，"、"啊"、"还有"等分隔）
            checkin_items = re.split(r'[，,、]|啊\s*|还有\s*', checkin_content)
            for item in checkin_items:
                item = item.strip()
                # 清理口语化词汇
                item = item.replace('那个什么', '').replace('那个', '').replace('什么', '').replace('像', '').strip()
                if len(item) >= 2 and len(item) <= 20:  # 合理长度
                    oral_attractions.append(item)
                    print(f"[正则提取-打卡列举] 提取到景点: '{item}'")
        
        if oral_attractions:
            # 🔧 修改：合并到已有列表，而不是覆盖
            existing = constraints.get("must_see_attraction", [])
            if isinstance(existing, list):
                # 去重合并
                all_attractions = existing + [a for a in oral_attractions if a not in existing]
                constraints["must_see_attraction"] = all_attractions
                print(f"[正则提取-口语化] 合并后的景点列表: {constraints['must_see_attraction']}")
            else:
                constraints["must_see_attraction"] = list(set(oral_attractions))
                print(f"[正则提取-口语化] 提取到景点: {constraints['must_see_attraction']}")

        # 餐饮菜系（must_visit_restaurant_type / must_not_visit_restaurant_type）
        # 正则抽取后：景点名称安全过滤（避免将句子片段当成景点，例如“南京玩一天”）
        try:
            if 'must_see_attraction' in constraints and isinstance(constraints['must_see_attraction'], list):
                # 加载DB候选
                self._load_db_knowledge(target_city)
                candidates = list(dict.fromkeys(self.db_attractions.get(target_city, [])))

                def is_noise(name: str) -> bool:
                    if not isinstance(name, str):
                        return True
                    # 典型噪声特征：包含“玩一天/一天/预算/南京玩一天”等非景点表达
                    if re.search(r"玩一天|一天|预算|旅行规划|南京玩一天", name):
                        return True
                    # 过长或过短的一般短语
                    if len(name) < 2 or len(name) > 20:
                        return True
                    return False

                filtered = []
                if candidates:
                    for nm in constraints['must_see_attraction']:
                        if is_noise(nm):
                            continue
                        handled, choice = self._rerank_competing_poi(nm, target_city, candidates, "attraction", full_query, focus_text=text)
                        if handled:
                            filtered.append(choice)
                            continue
                        # 候选直接包含
                        if nm in candidates:
                            filtered.append(nm)
                        else:
                            try:
                                # 🔧 改进：获取更多候选，优化排序后让LLM选择最合适的
                                all_matches = fuzzy_process.extract(nm, list(candidates), limit=30)  # 扩大搜索范围
                                high_score_matches = [m for m in all_matches if m[1] >= 40]  # 降低阈值到40分
                                
                                # 🔧 新增：如果40分以上没有匹配，尝试语义搜索（提供所有top 30候选）
                                if not high_score_matches:
                                    print(f"[正则提取-低分语义搜索] '{nm}' 相似度<40分，提供top 30候选给LLM...")
                                    # 不过滤分数，直接使用all_matches
                                    high_score_matches = all_matches  # 使用所有top 30候选
                                
                                # 🔧 优化排序：优先显示简洁的名称（主景区优先于子设施/分店）
                                def sort_key(match_tuple):
                                    name, score = match_tuple
                                    # 惩罚因子：包含过多修饰的名称降低优先级
                                    penalty = 0
                                    
                                    # 子设施标记（降低20分）
                                    if '-' in name:  # "XX风景区-子公园"
                                        penalty += 20
                                    if '(' in name or '（' in name:  # 括号内容（分店/分馆）
                                        penalty += 10
                                    
                                    # 类型不匹配（降低15-25分）
                                    if '博物馆' in name and '博物馆' not in nm:  # 用户没说博物馆
                                        penalty += 25
                                    if '美术馆' in name and '美术馆' not in nm:  # 用户没说美术馆
                                        penalty += 25
                                    if '游船' in name and '游船' not in nm:  # 用户没说游船
                                        penalty += 20
                                    
                                    # 地名前缀（降低5分，次要因素）
                                    if name.startswith(target_city):  # "杭州西湖XX" vs "西湖XX"
                                        penalty += 5
                                    
                                    # 名称过长（降低分数）
                                    if len(name) > len(nm) + 15:
                                        penalty += 10
                                    elif len(name) > len(nm) + 10:
                                        penalty += 5
                                    
                                    # 🔧 加分项：主景区关键词
                                    bonus = 0
                                    if '风景名胜区' in name or '景区' in name:
                                        bonus += 5
                                    
                                    return -(score - penalty + bonus)  # 负号表示降序排列
                                
                                high_score_matches = sorted(high_score_matches, key=sort_key)
                                
                                # 调试输出：显示排序后的前5个候选
                                if len(high_score_matches) > 1:
                                    print(f"[正则提取-智能排序] '{nm}' 的候选（排序后前5个）: {[c[0] for c in high_score_matches[:5]]}")
                                
                                if len(high_score_matches) == 1:
                                    # 只有一个候选
                                    candidate_score = high_score_matches[0][1]
                                    if candidate_score >= 70:
                                        # 高分，直接使用
                                        filtered.append(high_score_matches[0][0])
                                        print(f"[正则提取-唯一匹配] '{nm}' → '{high_score_matches[0][0]}' (相似度: {candidate_score})")
                                    elif self.llm.name != "EmptyLLM":
                                        # 🔧 新增：中低分单一候选，也让LLM验证
                                        print(f"[正则提取-单一候选LLM校验] '{nm}' 相似度{candidate_score}，让LLM验证...")
                                        # 提供更多候选（top 15）给LLM
                                        candidate_names = [c[0] for c in high_score_matches[:15]]
                                        verified_name = self._llm_verify_poi_match(
                                            user_input=nm,
                                            fuzzy_match=high_score_matches[0][0],
                                            city=target_city,
                                            all_candidates=candidate_names,
                                            poi_type="attraction",
                                            full_query=full_query,
                                            focus_text=text
                                        )
                                        if verified_name:
                                            filtered.append(verified_name)
                                            print(f"[正则提取+LLM验证] '{nm}' → '{verified_name}' (原始相似度: {candidate_score})")
                                        else:
                                            print(f"[正则提取+LLM验证] '{nm}' → LLM确认不匹配，删除约束")
                                    else:
                                        # 无LLM且分数不够，跳过
                                        print(f"[正则提取-跳过] '{nm}' 相似度{candidate_score}<70且无LLM")
                                elif len(high_score_matches) > 1:
                                    # 多个候选，使用LLM选择最合适的
                                    if self.llm.name != "EmptyLLM":
                                        candidate_names = [c[0] for c in high_score_matches[:12]]  # 候选数量限制
                                        verified_name = self._llm_verify_poi_match(
                                            user_input=nm,
                                            fuzzy_match=high_score_matches[0][0],
                                            city=target_city,
                                            all_candidates=candidate_names,
                                            poi_type="attraction",
                                            full_query=full_query,
                                            focus_text=text
                                        )
                                        
                                        if verified_name:
                                            filtered.append(verified_name)
                                            print(f"[正则提取+LLM选择] '{nm}' → '{verified_name}' (从{len(high_score_matches)}个候选中选择)")
                                        else:
                                            # 🔧 关键改进：LLM返回NONE时，信任它的判断，不强行使用高分匹配
                                            print(f"[正则提取+LLM选择] '{nm}' → LLM认为所有候选都不合适，删除该约束（避免错误匹配）")
                                            # 不添加到filtered，相当于删除该景点
                                    else:
                                        # 没有LLM，使用最高分候选（必须>=85分）
                                        if high_score_matches[0][1] >= 85:
                                            filtered.append(high_score_matches[0][0])
                                            print(f"[正则提取-高分匹配] '{nm}' → '{high_score_matches[0][0]}' (相似度: {high_score_matches[0][1]})")
                                else:
                                    # 🔧 新增：连top 30都没有任何匹配，彻底删除
                                    print(f"[正则提取-无候选] '{nm}' 在top 30候选中均无匹配，删除约束")
                            except Exception as e:
                                # 模糊失败则丢弃，避免污染
                                print(f"[正则提取-模糊匹配异常] '{nm}': {e}")
                                pass
                # 若无候选或全部噪声，则移除该字段
                if filtered:
                    # 去重保持次序
                    seen = set()
                    dedup = []
                    for x in filtered:
                        if x not in seen:
                            seen.add(x)
                            dedup.append(x)
                    constraints['must_see_attraction'] = dedup
                else:
                    constraints.pop('must_see_attraction', None)
        except Exception:
            # 安全兜底：任何异常直接移除错误字段
            constraints.pop('must_see_attraction', None)

        # 餐饮菜系（must_visit_restaurant_type / must_not_visit_restaurant_type）
        cuisine_types = [
            "东北菜", "东南亚菜", "中东料理", "云南菜", "亚洲菜", "其他", "其他中餐", "农家菜",
            "创意菜", "北京菜", "台湾菜", "咖啡店", "客家菜", "小吃", "川菜", "徽菜",
            "快餐简餐", "拉美料理", "新疆菜", "日本料理", "本帮菜", "江浙菜", "海南菜", "海鲜",
            "清真菜", "湖北菜", "湘菜", "火锅", "烧烤", "粤菜", "素食", "自助餐", "茶馆/茶室",
            "融合菜", "西北菜", "西藏菜", "西餐", "酒吧/酒馆", "闽菜", "面包甜点", "韩国料理", "鲁菜"
        ]
        visit_cuisines, not_visit_cuisines = set(), set()
        
        # 🔧 菜名→菜系智能映射（词库驱动）
        try:
            food_mapping = get_food_cuisine_mapping()
            if food_mapping:
                # 提取文本中提到的所有可能菜名（中文2-8字符，避免过短/过长）
                # 匹配模式："吃/品尝/尝试 + 菜名"
                food_mentions = re.findall(r'(?:吃|品尝|尝试|想吃|要吃|希望吃)([^\s，。！,;]{2,8})', text)
                for potential_food in food_mentions:
                    # 清理可能的冗余词
                    potential_food = potential_food.strip()
                    if potential_food in food_mapping:
                        mapped_cuisine = resolve_food_to_cuisine(potential_food, target_city, food_mapping)
                        if mapped_cuisine:
                            visit_cuisines.add(mapped_cuisine)
                            print(f"[菜名映射] '{potential_food}' → {mapped_cuisine} (候选: {food_mapping[potential_food]})")
        except Exception as e:
            print(f"[菜名映射] 加载失败，跳过: {e}")
        
        # 🔧 模糊表达语义映射："当地特色" → 根据target_city映射菜系
        city_cuisine_map = {
            "北京": "北京菜",
            "上海": "本帮菜",
            "杭州": "江浙菜",
            "南京": "江浙菜",
            "苏州": "江浙菜",
            "成都": "川菜",
            "重庆": "火锅",  # 🔧 重庆特色是火锅，不是川菜
            "广州": "粤菜",
            "深圳": "粤菜",
            "武汉": "湖北菜",
        }
        
        # 获取目标城市：优先使用传入参数，否则从文本中提取
        target_city_for_cuisine = target_city if target_city else None
        if not target_city_for_cuisine:
            try:
                # 尝试从文本中提取目标城市
                city_match = re.search(r'目标位置([^,，\s]+)', text)
                if city_match:
                    target_city_for_cuisine = city_match.group(1).strip()
            except Exception:
                pass
        
        # 🔧 优先级1：先检测具体菜系（避免被"当地特色"覆盖）
        for c in cuisine_types:
            if re.search(rf"不(?:希望|想|要).*?(?:吃|尝试|用餐|就餐|餐厅|品尝).*?{re.escape(c)}", text):
                not_visit_cuisines.add(c)
            # 🔧 增强：支持量词（"吃一些"、"尝试几家"），同时支持"当地的X"格式
            # 关键修复：匹配"当地的快餐"时，优先提取"快餐简餐"而非"本帮菜"
            if re.search(rf"(?:希望|想|要|吃|尝试|当地的|地方的)(?:一些|几个|多个|几家)?.*?(?:吃|尝试|用餐|就餐|餐厅|品尝)?.*?{re.escape(c)}", text):
                visit_cuisines.add(c)
                print(f"[具体菜系优先] 检测到'{c}' → 直接提取")
        
        # 🔧 优先级2：如果没有具体菜系，才使用"当地特色"映射
        local_specialty_patterns = [
            r"当地特色", r"地方特色", r"本地美食", r"特色美食", r"地方美食", 
            r"当地菜", r"本地菜", r"当地风味", r"地方风味"
        ]
        has_local_specialty = any(re.search(pattern, text) for pattern in local_specialty_patterns)
        
        # 只有在未检测到具体菜系时，才使用"当地特色"映射
        if has_local_specialty and not visit_cuisines and target_city_for_cuisine in city_cuisine_map:
            mapped_cuisine = city_cuisine_map[target_city_for_cuisine]
            visit_cuisines.add(mapped_cuisine)
            print(f"[当地特色映射] '当地特色' + 目标城市'{target_city_for_cuisine}' → {mapped_cuisine}")
        if visit_cuisines:
            constraints["must_visit_restaurant_type"] = sorted(list(visit_cuisines))
        if not_visit_cuisines:
            constraints["must_not_visit_restaurant_type"] = sorted(list(not_visit_cuisines))

        return constraints

    def _regex_fallback_extract(self, nature_language: str, target_city: str = "") -> tuple:
        """
        正则表达式降级方案：当LLM失败时使用
        """
        constraints = {}
        
        # 🔧 识别OR逻辑关键词
        or_keywords = [
            r'任意一个', r'满足其一', r'或者', r'以下之一', 
            r'下列之一', r'其中一个', r'至少满足一个'
        ]
        is_or_logic = any(re.search(keyword, nature_language) for keyword in or_keywords)
        constraints["all_satisfy"] = not is_or_logic
        
        # 如果是OR逻辑，尝试分割条件
        requirement_list = []
        if is_or_logic:
            # 尝试按"1."、"2."分割
            parts = re.split(r'\n\s*\d+\.\s*', nature_language)
            if len(parts) > 1:
                # 去掉第一个元素（通常是"要求满足以下任意一个："）
                parts = parts[1:]
                for part in parts:
                    sub_constraint = self._extract_constraints_from_text(part.strip(), target_city, full_query=nature_language)
                    if sub_constraint:
                        requirement_list.append(sub_constraint)
        
        # 如果没有成功分割OR逻辑，使用原有逻辑
        if not requirement_list:
            constraints.update(self._extract_single_constraint(nature_language, target_city))
            requirement_list = [deepcopy(constraints)] if constraints else []
        
        return constraints, requirement_list

    def _extract_single_constraint(self, text: str, target_city: str = "") -> dict:
        """
        从单个文本片段中提取约束, 现在主要依赖 _extract_constraints_from_text,
        并补充一些简单的、特定于肯定/否定语气的模式。
        """
        # 首先调用统一的提取器获取大部分约束
        constraint = self._extract_constraints_from_text(text, target_city)
        
        # 然后，补充提取必须/不必须的POI
        must_not_patterns = [
            r'不希望游览(.+?)(?:[，。\n]|$)',
            r'不想去(.+?)(?:[，。\n]|$)',
            r'不要去(.+?)(?:[，。\n]|$)',
        ]
        must_not_attractions = []
        for pattern in must_not_patterns:
            matches = re.findall(pattern, text)
            # 过滤掉已经作为其他约束一部分的POI名称
            for m in matches:
                m = m.strip()
                # 仅用"和"作为名称分隔符，避免按空格误拆（例如："独角兽星空艺术馆 田子坊旗舰店"）
                tokens = [t.strip() for t in re.split(r'\s*和\s*', m) if t.strip()]
                for tok in tokens:
                    is_part_of_other_constraint = any(tok in str(v) for v in constraint.values())
                    if not is_part_of_other_constraint:
                        must_not_attractions.append(tok)
        if must_not_attractions:
            constraint["must_not_see_attraction"] = list(set(must_not_attractions))
        
        must_patterns = [
            r'希望游览(.+?)(?:[，。\n]|$)',
            r'想去(.+?)(?:[，。\n]|$)',
            r'要去(.+?)(?:[，。\n]|$)',
            r'去看看(.+?)(?:[，。\n]|$)',           # 🔧 新增：口语化表达
            r'想去看看(.+?)(?:[，。\n]|$)',         # 🔧 新增："想去看看西湖"
            r'去看一?看(.+?)(?:[，。\n]|$)',        # 🔧 新增："去看一看"
            r'想看看(.+?)(?:[，。\n]|$)',           # 🔧 新增："想看看西湖"
            r'打卡(.+?)(?:[，。\n]|$)',             # 🔧 新增："打卡西湖"
            r'逛逛(.+?)(?:[，。\n]|$)',             # 🔧 新增："逛逛西湖"
            r'想逛逛(.+?)(?:[，。\n]|$)',           # 🔧 新增："想逛逛"
            r'希望入住(.+?)(?:[，。\n]|$)',
        ]
        for pattern in must_patterns:
            for item in re.findall(pattern, text):
                item = item.strip()
                # 仅用"和"作为名称分隔符，避免按空格误拆
                tokens = [t.strip() for t in re.split(r'\s*和\s*', item) if t.strip()]
                for tok in tokens:
                    is_part_of_other_constraint = any(tok in str(v) for v in constraint.values())
                    if is_part_of_other_constraint:
                        continue

                    if '酒店' in tok or any(feat in tok for feat in ['健身室', 'WiFi', '游泳池']):
                        # "希望入住 …"类短语应归入 must_live_hotel；保持名称整体，不做空格拆分
                        if "must_live_hotel" not in constraint: constraint["must_live_hotel"] = []
                        if tok not in constraint["must_live_hotel"]:
                            constraint["must_live_hotel"].append(tok)
                        # 同时抽取可能的酒店特征
                        features = re.findall(r'(健身室|游泳池|免费WiFi|停车场)', tok)
                        if features:
                            if "must_live_hotel_feature" not in constraint: constraint["must_live_hotel_feature"] = []
                            constraint["must_live_hotel_feature"].extend(features)
                    else:
                        if "must_see_attraction" not in constraint: constraint["must_see_attraction"] = []
                        constraint["must_see_attraction"].append(tok)

        # 确保交通约束的唯一性
        if re.search(r'不希望乘坐.*?airplane.*?前往', text):
            constraint["must_not_depart_transport"] = ["airplane"]
        if re.search(r'不希望乘坐.*?airplane.*?返回', text):
            constraint["must_not_return_transport"] = ["airplane"]
            
        # 专门处理 OR 逻辑：酒店"以下酒店之一"与餐厅"以下餐厅之一"——仅以"或"为分界
        # 酒店之一
        hotel_or_matches = []
        hotel_or_patterns = [
            r'入住以下酒店之一[：:]?\s*(.+?)(?:[，。\n]|$)',
            r'以下酒店之一[：:]?\s*(.+?)(?:[，。\n]|$)',
            r'酒店之一[：:]?\s*(.+?)(?:[，。\n]|$)'
        ]
        for ptn in hotel_or_patterns:
            hotel_or_matches += re.findall(ptn, text)
        for frag in hotel_or_matches:
            options = [t.strip() for t in re.split(r'\s*或\s*', frag) if t.strip()]
            if options:
                if "must_live_hotel" not in constraint: constraint["must_live_hotel"] = []
                for opt in options:
                    if opt not in constraint["must_live_hotel"]:
                        constraint["must_live_hotel"].append(opt)
        
        # 餐厅之一
        rest_or_matches = []
        rest_or_patterns = [
            r'尝试以下餐厅之一[：:]\s*(.+?)(?:[，。\n]|$)',
            r'以下餐厅之一[：:]\s*(.+?)(?:[，。\n]|$)',
            r'餐厅之一[：:]\s*(.+?)(?:[，。\n]|$)'
        ]
        for ptn in rest_or_patterns:
            rest_or_matches += re.findall(ptn, text)
        for frag in rest_or_matches:
            options = [t.strip() for t in re.split(r'\s*或\s*', frag) if t.strip()]
            if options:
                if "must_visit_restaurant" not in constraint: constraint["must_visit_restaurant"] = []
                for opt in options:
                    if opt not in constraint["must_visit_restaurant"]:
                        constraint["must_visit_restaurant"].append(opt)

        # 确保停留时间约束中的POI被添加到必去列表
        if 'activities_stay_time_dict' in constraint:
            for poi_name in constraint['activities_stay_time_dict']:
                # 检查是餐厅还是景点
                if any(kw in poi_name for kw in ['餐厅', '饭店', '料理', '食府', '酒楼']):
                    if 'must_visit_restaurant' not in constraint: constraint['must_visit_restaurant'] = []
                    if poi_name not in constraint['must_visit_restaurant']: constraint['must_visit_restaurant'].append(poi_name)
                else:
                    if 'must_see_attraction' not in constraint: constraint['must_see_attraction'] = []
                    if poi_name not in constraint['must_see_attraction']: constraint['must_see_attraction'].append(poi_name)

        # 确保时间约束中的POI被添加到必去列表（🔧 跳过特殊键"hotel"）
        for time_key in ['activities_arrive_time_dict', 'activities_leave_time_dict']:
            if time_key in constraint:
                for poi_name in constraint[time_key]:
                    # 🔧 跳过 "hotel" 特殊键（用于全局酒店时间约束，不是具体景点）
                    if poi_name == "hotel":
                        continue
                    if 'must_see_attraction' not in constraint: constraint['must_see_attraction'] = []
                    if poi_name not in constraint['must_see_attraction']: constraint['must_see_attraction'].append(poi_name)

        return constraint
