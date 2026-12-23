"""Constraint processing component (assembled by ConstraintPipeline)."""
import re
from fuzzywuzzy import process as fuzzy_process

class EntityCriticMixin:
    def _critic_and_correct_constraints(self, constraints, target_city, query=None):
        """
        使用模糊匹配校正约束中的实体名称，使其与数据库对齐。
        同时处理用户意图是类型而非具体名称的情况 (例如 "历史博物馆")。
        
        参数：
        - constraints: 约束字典
        - target_city: 目标城市
        - query: 完整查询对象（可选），用于酒店位置语义匹配
        """
        original_poi_query = query.get("nature_language", "") if query else ""
        # 🔧 新增：从原文中提取城际交通预算（LLM经常遗漏）
        if query and not constraints.get('intercity_budget'):
            nature_language = query.get('nature_language', '')
            people_number = query.get('people_number', 1)
            
            # 正则提取机票/火车票价格
            # 模式1："机票550*3张，返回机票550*3" → 550×3×2=3300
            # 模式2："高铁来回300元" → 300
            # 模式3："去程机票800，返程机票900" → 800+900=1700
            
            intercity_cost = 0
            
            # 尝试匹配"机票X*Y张"或"火车票X元"
            ticket_patterns = [
                # 匹配："机票550*3张"
                r'机票\s*(\d+)\s*\*\s*(\d+)',
                # 匹配："火车票150"
                r'火车票\s*(\d+)',
                # 匹配："高铁票200"
                r'高铁票?\s*(\d+)',
            ]
            
            depart_cost = 0
            return_cost = 0
            
            # 提取去程费用
            depart_matches = re.findall(r'(?:去程|前往|出发).*?(?:机票|火车票|高铁票?)\s*(\d+)(?:\s*\*\s*(\d+))?', nature_language)
            if depart_matches:
                for match in depart_matches:
                    price = int(match[0])
                    tickets = int(match[1]) if match[1] else people_number
                    depart_cost = max(depart_cost, price * tickets)  # 取最大值（可能有多个匹配）
                print(f"[Critic-城际预算] 检测到去程交通费用: {depart_cost}元")
            
            # 提取返程费用
            return_matches = re.findall(r'(?:返程|返回|回程).*?(?:机票|火车票|高铁票?)\s*(\d+)(?:\s*\*\s*(\d+))?', nature_language)
            if return_matches:
                for match in return_matches:
                    price = int(match[0])
                    tickets = int(match[1]) if match[1] else people_number
                    return_cost = max(return_cost, price * tickets)
                print(f"[Critic-城际预算] 检测到返程交通费用: {return_cost}元")
            
            # 如果没有明确的去程/返程区分，尝试提取整体费用
            if depart_cost == 0 and return_cost == 0:
                # 匹配："北京到杭州机票550*3张"（可能在整句话中）
                general_matches = re.findall(r'(?:机票|火车票|高铁票?)\s*(\d+)(?:\s*\*\s*(\d+))?', nature_language)
                if general_matches:
                    costs = []
                    for match in general_matches:
                        price = int(match[0])
                        tickets = int(match[1]) if match[1] else people_number
                        costs.append(price * tickets)
                    
                    # 如果有多个费用（可能是去程+返程），求和
                    if len(costs) >= 2:
                        intercity_cost = sum(costs)
                        print(f"[Critic-城际预算] 检测到多个交通费用: {costs}，合计: {intercity_cost}元")
                    elif len(costs) == 1:
                        # 只有一个费用，检查是否明确说了"往返"/"来回"
                        if re.search(r'往返|来回|来返', nature_language):
                            intercity_cost = costs[0]  # 已经是往返总价
                            print(f"[Critic-城际预算] 检测到往返交通费用: {intercity_cost}元")
                        else:
                            intercity_cost = costs[0] * 2  # 单程×2
                            print(f"[Critic-城际预算] 检测到单程交通费用{costs[0]}元，估算往返: {intercity_cost}元")
            else:
                intercity_cost = depart_cost + return_cost
                print(f"[Critic-城际预算] 去程{depart_cost}元 + 返程{return_cost}元 = {intercity_cost}元")
            
            # 如果提取到了费用，添加到约束中
            if intercity_cost > 0:
                constraints['intercity_budget'] = intercity_cost
                print(f"[Critic-城际预算] 自动添加约束: intercity_budget = {intercity_cost}元")
        
        # 🔧 新增：从原文中提取其他分项预算（LLM经常遗漏）
        if query:
            nature_language = query.get('nature_language', '')
            people_number = query.get('people_number', 1)
            
            # 🔧 新增：检测合并预算关键词（如果有合并预算，跳过分项预算提取）
            merged_budget_patterns = [
                r'住宿.*?吃饭.*?游玩',
                r'吃.*?住.*?玩',
                r'住.*?餐.*?景',
                r'吃喝.*?住',
                r'住.*?吃.*?玩',
            ]
            has_merged_budget_in_text = any(re.search(p, nature_language) for p in merged_budget_patterns)
            has_merged_budget_constraint = bool(constraints.get('merged_budget_pool'))
            
            # 如果检测到合并预算，跳过可能冲突的分项预算提取
            if has_merged_budget_in_text and has_merged_budget_constraint:
                print(f"[Critic-预算优化] 检测到合并预算表述，跳过分项预算提取（避免冲突）")
            else:
                # 提取景点预算（门票）
                if not constraints.get('attraction_budget'):
                    ticket_matches = re.findall(r'(?:门票|景区门票|景点门票).*?(\d+)', nature_language)
                    if ticket_matches:
                        ticket_cost = int(ticket_matches[0])
                        constraints['attraction_budget'] = ticket_cost
                        print(f"[Critic-景点预算] 检测到门票费用: {ticket_cost}元")
                
                # 提取酒店预算（宾馆/住宿）
                if not constraints.get('hotel_budget'):
                    hotel_matches = re.findall(r'(?:宾馆|酒店|住宿).*?(\d+)\s*晚?\s*(\d+)', nature_language)
                    if hotel_matches:
                        # 匹配到"宾馆2晚999"
                        hotel_cost = int(hotel_matches[0][1])
                        # 🔧 过滤无效值：如果提取的值<=0或异常大，跳过
                        if hotel_cost > 0 and hotel_cost <= 100000:
                            constraints['hotel_budget'] = hotel_cost
                            print(f"[Critic-酒店预算] 检测到住宿费用: {hotel_cost}元")
                        else:
                            print(f"[Critic-酒店预算] 跳过无效值: {hotel_cost}元（正则提取错误）")
                
                # 提取餐饮预算（吃饭/用餐）
                if not constraints.get('restaurant_budget'):
                    restaurant_matches = re.findall(r'(?:吃饭|餐饮|用餐|美食).*?(?:预计|预算|大概|约|花费).*?(\d+)', nature_language)
                    if restaurant_matches:
                        restaurant_cost = int(restaurant_matches[0])
                        constraints['restaurant_budget'] = restaurant_cost
                        print(f"[Critic-餐饮预算] 检测到餐饮费用: {restaurant_cost}元")
            
            # 提取市内交通预算（打车/地铁）- 独立提取，不受合并预算影响
            if not constraints.get('innercity_budget'):
                # 🔧 修复：排除否定表达（如"不打车50元"、"不坐地铁"）
                innercity_matches = re.findall(r'(?:打车|出租车|地铁|市内交通).*?(\d+)', nature_language)
                if innercity_matches:
                    innercity_cost = int(innercity_matches[0])
                    # 检查是否是否定表达（如"不打车"、"不坐地铁"）
                    negative_patterns = [r'不.*?(?:打车|出租车|地铁|市内交通)', r'禁止.*?(?:打车|出租车|地铁|市内交通)']
                    has_negative = any(re.search(pattern, nature_language) for pattern in negative_patterns)
                    
                    if not has_negative:
                        constraints['innercity_budget'] = innercity_cost
                        print(f"[Critic-市内交通预算] 检测到市内交通费用: {innercity_cost}元")
                    else:
                        print(f"[Critic-市内交通预算] 跳过（检测到否定表达）")
            
            # 🔧 优化：提取市内交通禁止约束（否定表达识别）
            # 处理"不打车"、"不坐地铁"等明确的否定表达
            if not constraints.get('must_not_innercity_transport'):
                not_transport = []
                
                # 检测"不打车"
                if re.search(r'不(?:打车|坐出租车|叫车|用出租车)', nature_language):
                    not_transport.append('taxi')
                    print(f"[Critic-交通禁止] 检测到'不打车' → must_not_innercity_transport: ['taxi']")
                
                # 检测"不坐地铁"（排除歧义）
                if re.search(r'不(?:坐|乘|乘坐|搭|搭乘)\s*地铁', nature_language):
                    not_transport.append('metro')
                    print(f"[Critic-交通禁止] 检测到'不坐地铁' → must_not_innercity_transport: ['metro']")
                
                # 检测"不走路"（罕见但需要支持）
                if re.search(r'不(?:走路|步行)', nature_language):
                    not_transport.append('walk')
                    print(f"[Critic-交通禁止] 检测到'不走路' → must_not_innercity_transport: ['walk']")
                
                if not_transport:
                    constraints['must_not_innercity_transport'] = not_transport
        
        # 🔧 优化2：删除餐饮人均预算约束（过于严格，导致搜索困难）
        if query:
            nature_language = query.get('nature_language', '')
            
            # 检测"每顿"、"每餐"、"人均"等关键词
            per_meal_patterns = [
                r'每顿.*?(?:不超过|不要超过|上限|最多|预算).*?(\d+)',
                r'每餐.*?(?:不超过|不要超过|上限|最多|预算).*?(\d+)',
                r'(?:不超过|不要超过|上限|最多).*?每顿.*?(\d+)',
                r'(?:不超过|不要超过|上限|最多).*?每餐.*?(\d+)',
                r'人均.*?每.*?(?:不超过|不要超过|上限|最多).*?(\d+)',
                r'每.*?人均.*?(?:不超过|不要超过|上限|最多).*?(\d+)',
                r'人均.*?(?:不超过|不要超过|上限|最多).*?(\d+)',
            ]
            
            has_per_meal_mention = False
            for pattern in per_meal_patterns:
                if re.search(pattern, nature_language):
                    has_per_meal_mention = True
                    break
            
            if has_per_meal_mention:
                # 删除所有餐饮相关预算约束（人均限制过于严格）
                if 'restaurant_budget' in constraints:
                    del constraints['restaurant_budget']
                    print(f"[Critic-优化2] 删除restaurant_budget约束（检测到'每顿/人均'关键词，此类约束过于严格）")
                if 'restaurant_price_per_person_max' in constraints:
                    del constraints['restaurant_price_per_person_max']
                    print(f"[Critic-优化2] 删除restaurant_price_per_person_max约束（此类约束过于严格）")
        
        # 🔧 新增：处理LLM可能错误提取的must_live_hotel_budget字段
        # 当提到"酒店价格不能超过X一晚"时，应该理解为人均每晚价格上限，而非总预算
        if 'must_live_hotel_budget' in constraints and 'hotel_budget' not in constraints:
            # 将must_live_hotel_budget转换为must_live_hotel_price_per_person_per_night
            constraints['must_live_hotel_price_per_person_per_night'] = constraints['must_live_hotel_budget']
            del constraints['must_live_hotel_budget']
            print(f"[Critic] 将must_live_hotel_budget转换为must_live_hotel_price_per_person_per_night: {constraints['must_live_hotel_price_per_person_per_night']}")
        
        # 🔧 新增：修正"每晚预算"被误判为"总预算"的问题
        # 检测：如果原文包含"每晚"/"一晚"关键词，或酒店预算数值较小（可能是单晚价格），则转换
        # 🔧 关键修复：如果 must_live_hotel_price_per_person_per_night 已存在且合理，hotel_budget 转换逻辑应该谨慎处理
        # 只有当 hotel_budget 明显比 must_live_hotel_price_per_person_per_night 更合理时才覆盖
        if query and 'hotel_budget' in constraints:
            hotel_budget_value = constraints['hotel_budget']
            existing_per_person_price = constraints.get('must_live_hotel_price_per_person_per_night')
            
            # 🔧 如果 hotel_budget 是无效值（<=0），且已有合理的 must_live_hotel_price_per_person_per_night，则跳过转换
            if hotel_budget_value <= 0:
                if existing_per_person_price is not None and existing_per_person_price > 0:
                    print(f"[Critic-每晚价格] 跳过hotel_budget转换（hotel_budget={hotel_budget_value}元无效，"
                          f"保留LLM提取的 must_live_hotel_price_per_person_per_night={existing_per_person_price}元）")
                    del constraints['hotel_budget']  # 删除无效的 hotel_budget
                else:
                    # 两个都无效，删除 hotel_budget
                    print(f"[Critic-每晚价格] 删除无效的 hotel_budget={hotel_budget_value}元")
                    del constraints['hotel_budget']
            else:
                # hotel_budget 有效（>0），执行转换逻辑
                nature_language = query.get('nature_language', '')
                days = query.get('days', 1)
                
                # 检测"每晚"/"一晚"相关的表达（包括错别字）
                nightly_patterns = [
                    r'(?:酒店|住宿|房间).*?(?:每晚|一晚|每天晚上|没往那|每完那).*?(?:不超过|不要超过|预算|价格).*?(\d+)',
                    r'(?:每晚|一晚|没往那|每完那).*?(?:酒店|住宿|房间).*?(?:不超过|不要超过|预算|价格).*?(\d+)',
                    r'(?:预算|价格).*?(?:每晚|一晚|没往那|每完那).*?(?:不超过|不要超过).*?(\d+)',
                    r'(?:酒店|住宿|房间).*?(?:预算|价格).*?(?:每晚|一晚|没往那).*?(\d+)',
                ]
                
                has_nightly_mention = False
                for pattern in nightly_patterns:
                    if re.search(pattern, nature_language):
                        has_nightly_mention = True
                        break
                
                # 🔧 启发式判断 - 如果酒店预算数值较小（<=600），且天数>=3，很可能是单晚价格而非总预算
                is_likely_nightly_price = False
                if days >= 3 and hotel_budget_value <= 600:
                    nights = days - 1
                    estimated_nightly_price = hotel_budget_value / nights
                    
                    if estimated_nightly_price < 200:
                        is_likely_nightly_price = True
                        print(f"[Critic-启发式判断] 酒店预算{hotel_budget_value}元，"
                              f"{days}天{nights}晚，单晚价格约{estimated_nightly_price:.2f}元，"
                              f"判断为每晚房间总价而非总预算")
                
                if has_nightly_mention or is_likely_nightly_price:
                    # 转换逻辑：hotel_budget 实际上是每晚总价上限
                    nightly_total_price = hotel_budget_value
                    people_number = query.get('people_number', 1)
                    
                    # 计算人均每晚价格：每晚总价 / 人数
                    price_per_person_per_night = nightly_total_price / people_number
                    
                    # 🔧 关键判断：如果 existing_per_person_price 已存在且合理，比较两个值的合理性
                    if existing_per_person_price is not None and existing_per_person_price > 0:
                        # 如果两个值差异不大（<20%），保留LLM提取的值（LLM更准确）
                        diff_ratio = abs(existing_per_person_price - price_per_person_per_night) / existing_per_person_price
                        if diff_ratio < 0.2:
                            print(f"[Critic-每晚价格] 保留LLM提取值: {existing_per_person_price}元 "
                                  f"(hotel_budget转换值{price_per_person_per_night:.2f}元差异<20%)")
                            del constraints['hotel_budget']
                        else:
                            print(f"[Critic-每晚价格修正] 覆盖LLM值: {existing_per_person_price}元 → {price_per_person_per_night:.2f}元 "
                                  f"（差异{diff_ratio*100:.1f}%，使用正则转换值）")
                            del constraints['hotel_budget']
                            constraints['must_live_hotel_price_per_person_per_night'] = price_per_person_per_night
                    else:
                        # existing_per_person_price 不存在或无效，使用转换值
                        del constraints['hotel_budget']
                        constraints['must_live_hotel_price_per_person_per_night'] = price_per_person_per_night
                        print(f"[Critic-每晚价格修正] 将 hotel_budget={nightly_total_price}元 "
                              f"转换为 must_live_hotel_price_per_person_per_night={price_per_person_per_night:.2f}元 "
                              f"（{people_number}人）")
        
        # 🔧 新增：过滤无效的市内交通方式（只支持walk、taxi、metro）
        valid_innercity_transports = {"walk", "taxi", "metro"}
        
        for transport_key in ["must_innercity_transport", "must_not_innercity_transport"]:
            if transport_key in constraints and isinstance(constraints[transport_key], list):
                original_transports = constraints[transport_key]
                # 过滤出有效的交通方式
                valid_transports = [t for t in original_transports if t in valid_innercity_transports]
                
                if len(valid_transports) < len(original_transports):
                    # 有无效的交通方式被过滤
                    invalid = [t for t in original_transports if t not in valid_innercity_transports]
                    print(f"[Critic-交通] 过滤无效的市内交通方式: {invalid} (有效值: walk/taxi/metro)")
                
                if valid_transports:
                    constraints[transport_key] = valid_transports
                else:
                    # 全部无效，删除该约束
                    del constraints[transport_key]
                    print(f"[Critic-交通] 删除{transport_key}（全部无效）")
        
        # 🔧 检测并清除市内交通约束中的矛盾（如同时禁止和要求地铁）
        must_transports = set(constraints.get('must_innercity_transport', []))
        forbidden_transports = set(constraints.get('must_not_innercity_transport', []))
        
        # 冲突：must 与 must_not 冲突
        conflict_must = must_transports & forbidden_transports
        if conflict_must:
            print(f"[Critic-交通冲突] ⚠️ 检测到严重冲突：同时must和must_not: {list(conflict_must)}，删除must约束中的冲突项")
            must_transports = must_transports - forbidden_transports
        
        # 更新约束
        if must_transports:
            constraints['must_innercity_transport'] = list(must_transports)
        else:
            if 'must_innercity_transport' in constraints:
                del constraints['must_innercity_transport']
        
        if not self.db_attractions.get(target_city):
            print(f"[Critic] 无法为城市'{target_city}'加载景点知识，跳过校正。")
            return constraints
        
        attraction_names = self.db_attractions[target_city]
        attraction_types = [
            "博物馆/纪念馆", "美术馆/艺术馆", "红色景点", "自然风光", "人文景观", "大学校园", 
            "历史古迹", "游乐园/体育娱乐", "图书馆", "园林", "其它", "文化旅游区", "公园", "商业街区"
        ]
        
        # 🔧 新增：活动描述预处理函数
        def preprocess_activity_description(name: str) -> str:
            """
            将活动描述转换为景点名称
            返回: preprocessed_name
            """
            original_name = name
            
            # 0. 重庆轨道穿楼相关：最长的地铁穿居住地 → 李子坝单轨穿楼观景平台
            if ('穿楼' in name or '穿居住地' in name or '穿住地' in name or '轨道穿' in name or 
                ('地铁' in name and '穿' in name) or ('单轨' in name and '穿' in name)):
                # 重庆特色景点：轨道穿楼
                if target_city == '重庆':
                    name = '李子坝单轨穿楼观景平台'
                    print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (轨道穿楼景点)")
                elif '穿楼' in name or '穿居住地' in name:
                    # 其他城市可能也有类似景点，保留关键词让模糊匹配处理
                    name = name.replace('最长的', '').replace('那个', '').replace('什么', '').strip()
                    print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (清理口语化词)")
            
            # 1. 升旗仪式相关：天安门升旗 → 天安门广场
            elif '升旗' in name:
                base_name = name.replace('看', '').replace('观看', '').replace('升旗', '').replace('仪式', '').strip()
                if not base_name or base_name == '天安门':
                    name = '天安门广场'
                elif not base_name.endswith('广场'):
                    name = base_name + '广场'
                else:
                    name = base_name
                print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (升旗仪式 → 广场)")
            
            # 2. 看动物相关：看熊猫 → 熊猫基地
            elif '看' in name or '观看' in name:
                animal_mappings = {
                    '熊猫': '成都大熊猫繁育研究基地',
                    '大熊猫': '成都大熊猫繁育研究基地',
                    '金丝猴': '成都动物园',
                    '老虎': '成都动物园',
                    '狮子': '成都动物园',
                    '动物': '动物园',
                }
                mapped = False
                for animal, venue in animal_mappings.items():
                    if animal in name:
                        name = venue
                        mapped = True
                        print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (观看动物 → 动物场馆)")
                        break
                if not mapped and name.startswith('看'):
                    name = name[1:].strip()
            
            # 3. 登山/爬山相关：爬长城 → 长城
            elif name.startswith('爬') or name.startswith('登'):
                name = name[1:].strip()
                print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (去除动词前缀)")
            
            # 4. 通用动词前缀：参观/游览/去
            elif name.startswith('参观'):
                name = name[2:].strip()
                print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (去除动词前缀)")
            elif name.startswith('游览'):
                name = name[2:].strip()
                print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (去除动词前缀)")
            elif name.startswith('去'):
                name = name[1:].strip()
                print(f"[Critic] 活动描述预处理: '{original_name}' → '{name}' (去除动词前缀)")
            
            return name

        # 校正必游景点
        if 'must_see_attraction' in constraints:
            corrected_attractions = []
            unmatched_but_is_type = []
            
            for attraction_name in constraints['must_see_attraction']:
                # 🔧 步骤1：活动描述预处理
                processed_name = preprocess_activity_description(attraction_name)
                handled, choice = self._rerank_competing_poi(processed_name, target_city, attraction_names, "attraction", original_poi_query)
                if handled:
                    corrected_attractions.append(choice)
                    continue
                
                # 🔧 步骤2：模糊匹配
                best_match = fuzzy_process.extractOne(processed_name, attraction_names)
                
                if best_match and best_match[1] >= 80:  # 相似度足够高，认为是具体景点
                    matched_name = best_match[0]
                    similarity = best_match[1]
                    
                    # 🔧 步骤3：LLM语义校验（避免字符串相似但语义不同）
                    need_semantic_check = False
                    
                    # 触发条件1：匹配结果包含括号/店铺信息（可能是子设施而非主景点）
                    if '(' in matched_name or '（' in matched_name or '店)' in matched_name or '店）' in matched_name:
                        need_semantic_check = True
                    
                    # 触发条件2：相似度在80-92之间（不够高，可能有歧义）
                    if 80 <= similarity < 92:
                        need_semantic_check = True
                    
                    # 触发条件3：用户输入较长（>=6字），但不是匹配结果的子串（可能语义不同）
                    if len(processed_name) >= 6:
                        if processed_name not in matched_name and matched_name.split('(')[0].strip() != processed_name:
                            need_semantic_check = True
                    
                    if need_semantic_check and self.llm.name != "EmptyLLM":
                        # 使用LLM进行语义校验
                        verified_name = self._llm_verify_poi_match(
                            user_input=processed_name,
                            fuzzy_match=matched_name,
                            city=target_city,
                            all_candidates=attraction_names,  # 提供所有候选供模糊匹配筛选
                            poi_type="attraction",
                            full_query=original_poi_query
                        )
                        
                        if verified_name and verified_name != matched_name:
                            print(f"[Critic+LLM] 语义校验修正: '{processed_name}' -> '{verified_name}'（模糊匹配为'{matched_name}'，经LLM验证选择了更合适的候选）")
                            corrected_attractions.append(verified_name)
                        elif verified_name:
                            # LLM确认模糊匹配正确（或规则推荐正确）
                            if processed_name != matched_name:
                                if verified_name == matched_name:
                                    print(f"[Critic+LLM] 景点名称校正（LLM已验证）: '{processed_name}' -> '{matched_name}' (相似度: {similarity})")
                                else:
                                    print(f"[Critic+LLM] 景点名称校正（规则+LLM验证）: '{processed_name}' -> '{verified_name}'")
                            corrected_attractions.append(verified_name)
                        else:
                            # LLM无法确认，删除该约束（数据库中不存在或无法匹配）
                            print(f"[Critic+LLM] ❌ 删除约束: '{processed_name}'（LLM判断候选都不合适，数据库中不存在）")
                            # corrected_attractions.append(processed_name)  # ❌ 不保留不存在的景点
                    else:
                        # 不需要语义校验，直接使用模糊匹配结果
                        if processed_name != matched_name:
                            print(f"[Critic] 景点名称校正: '{processed_name}' -> '{matched_name}' (相似度: {similarity})")
                        corrected_attractions.append(matched_name)
                elif best_match and 40 <= best_match[1] < 80:
                    # 🔧 优化：相似度在40-80之间（中等相似度），使用LLM语义校验
                    matched_name = best_match[0]
                    similarity = best_match[1]
                    
                    if self.llm.name != "EmptyLLM":
                        print(f"[Critic] 中等相似度({similarity})匹配: '{processed_name}' ≈ '{matched_name}'，使用LLM语义校验...")
                        verified_name = self._llm_verify_poi_match(
                            user_input=processed_name,
                            fuzzy_match=matched_name,
                            city=target_city,
                            all_candidates=attraction_names,
                            poi_type="attraction",
                            full_query=original_poi_query
                        )
                        
                        if verified_name:
                            print(f"[Critic+LLM] 景点名称校正（同义词/通俗名）: '{processed_name}' -> '{verified_name}' (相似度: {similarity})")
                            corrected_attractions.append(verified_name)
                        else:
                            # LLM确认不匹配，删除该约束
                            print(f"[Critic+LLM] ❌ 删除约束: '{processed_name}'（LLM确认与'{matched_name}'语义不同，数据库中不存在）")
                    else:
                        # 无LLM，相似度不够高，删除该约束
                        print(f"[Critic] ❌ 删除约束: '{processed_name}'（相似度{similarity}<80，无LLM校验，数据库中不存在）")
                else:
                    # 🔧 新增：相似度<40，使用LLM语义搜索（即使分数很低，仍可能是最佳匹配）
                    similarity = best_match[1] if best_match else 0
                    
                    if self.llm.name != "EmptyLLM" and best_match:
                        print(f"[Critic-语义搜索] 低相似度({similarity})，使用LLM语义搜索（提供更多候选）...")
                        
                        # 提供top 30候选（不过滤分数），让LLM从中选择
                        all_matches = fuzzy_process.extract(processed_name, attraction_names, limit=30)
                        candidates = [m[0] for m in all_matches]
                        
                        verified_name = self._llm_verify_poi_match(
                            user_input=processed_name,
                            fuzzy_match=best_match[0],
                            city=target_city,
                            all_candidates=candidates,
                            poi_type="attraction",
                            full_query=original_poi_query
                        )
                        
                        if verified_name:
                            print(f"[Critic+LLM语义搜索] 成功匹配: '{processed_name}' -> '{verified_name}' (原始相似度: {similarity})")
                            corrected_attractions.append(verified_name)
                        else:
                            # LLM也无法识别，检查是否是类型描述
                            is_type_description = False
                            for attr_type in attraction_types:
                                if attr_type.split('/')[0] in processed_name:
                                    print(f"[Critic] '{processed_name}' 被识别为类型描述，将从必去景点中移除。")
                                    unmatched_but_is_type.append(processed_name)
                                    is_type_description = True
                                    break
                            
                            if not is_type_description:
                                print(f"[Critic+LLM语义搜索] ❌ 删除约束: '{processed_name}'（LLM从30个候选中也无法匹配，数据库中不存在）")
                    else:
                        # 无LLM或无匹配结果，检查是否是类型描述
                        is_type_description = False
                        for attr_type in attraction_types:
                            if attr_type.split('/')[0] in processed_name:
                                print(f"[Critic] '{processed_name}' 被识别为类型描述，将从必去景点中移除。")
                                unmatched_but_is_type.append(processed_name)
                                is_type_description = True
                                break
                        
                        if not is_type_description:
                            # 既不是高相似度匹配，也不是类型描述 → 删除该约束
                            similarity_info = f"相似度{similarity}" if best_match else "无匹配"
                            print(f"[Critic] ❌ 删除约束: '{processed_name}'（{similarity_info}<40且非类型描述，无LLM或数据库中不存在）")
                            # corrected_attractions.append(processed_name)  # ❌ 不保留不存在的景点

            # 更新列表，移除被识别为类型的名称
            constraints['must_see_attraction'] = corrected_attractions

        # 校正不游览的景点 (同样需要预处理)
        if 'must_not_see_attraction' in constraints:
            corrected_attractions = []
            for attraction_name in constraints['must_not_see_attraction']:
                # 🔧 活动描述预处理
                processed_name = preprocess_activity_description(attraction_name)
                
                # 模糊匹配
                best_match = fuzzy_process.extractOne(processed_name, attraction_names)
                if best_match and best_match[1] >= 80:
                    if processed_name != best_match[0]:
                        print(f"[Critic] 景点名称校正: '{processed_name}' -> '{best_match[0]}' (相似度: {best_match[1]})")
                    corrected_attractions.append(best_match[0])
                else:
                    # 相似度不高，同样检查是否是类型描述
                    is_type_description = False
                    for attr_type in attraction_types:
                        if attr_type.split('/')[0] in processed_name:
                            print(f"[Critic] '{processed_name}' 被识别为类型描述，将从不游览景点中移除。")
                            is_type_description = True
                            break
                    
                    if not is_type_description:
                        # 既不是高相似度匹配，也不是类型描述 → 删除该约束
                        print(f"[Critic] ❌ 删除约束: '{processed_name}'（相似度<80且非类型描述，数据库中不存在）")
                        # corrected_attractions.append(processed_name)  # ❌ 不保留不存在的景点

            constraints['must_not_see_attraction'] = corrected_attractions
        
        # 🔧 新增：校正酒店名称（支持位置语义匹配 + 品牌识别）
        if 'must_live_hotel' in constraints and self.db_hotels.get(target_city):
            hotel_names = self.db_hotels[target_city]
            corrected_hotels = []
            nature_language = query.get('nature_language', '') if query else ''
            
            # 🔧 优化1：定义常见酒店品牌列表
            known_hotel_brands = [
                "如家", "汉庭", "7天", "速8", "格林豪泰", "锦江之星", "莫泰",
                "全季", "桔子", "亚朵", "宜必思", "汉庭优佳", "布丁", "海友",
                "希尔顿", "万豪", "喜来登", "凯悦", "洲际", "香格里拉", "威斯汀",
                "丽思卡尔顿", "费尔蒙", "四季", "索菲特", "诺富特", "美居",
                "开元", "君悦", "万达", "碧桂园", "华住", "维也纳", "麗枫",
                "CitiGO", "汉庭酒店", "如家酒店", "7天酒店", "锦江", "首旅",
            ]
            
            for hotel_name in constraints['must_live_hotel']:
                handled, choice = self._rerank_competing_poi(hotel_name, target_city, hotel_names, 'hotel', original_poi_query)
                if handled:
                    corrected_hotels.append(choice)
                    continue
                # 🔧 优化1：步骤0：检查是否为品牌名
                is_brand_name = False
                matched_brand = None
                for brand in known_hotel_brands:
                    # 完全匹配或去除"酒店"后匹配
                    clean_input = hotel_name.replace("酒店", "").strip()
                    clean_brand = brand.replace("酒店", "").strip()
                    
                    if clean_input == clean_brand or hotel_name == brand:
                        is_brand_name = True
                        matched_brand = brand
                        break
                
                if is_brand_name:
                    # 品牌名处理：搜索所有包含该品牌的酒店
                    brand_hotels = [h for h in hotel_names if matched_brand in h]
                    
                    if brand_hotels:
                        print(f"[Critic-品牌识别] '{hotel_name}' 识别为品牌名，找到 {len(brand_hotels)} 家门店")
                        
                        # 使用LLM从品牌门店中选择最合适的一家
                        if self.llm.name != "EmptyLLM" and len(brand_hotels) > 1:
                            # 限制候选数量（避免prompt过长）
                            candidate_hotels = brand_hotels[:10] if len(brand_hotels) > 10 else brand_hotels
                            
                            selected_hotel = self._llm_verify_poi_match(
                                hotel_name, candidate_hotels[0], target_city, candidate_hotels,
                                poi_type="hotel", full_query=original_poi_query)
                            corrected_hotels.append(selected_hotel or candidate_hotels[0])
                            continue
                        else:
                            # 只有1家门店或没有LLM，直接使用
                            selected = brand_hotels[0]
                            print(f"[Critic-品牌识别] 品牌'{hotel_name}'只有1家门店，直接使用: {selected}")
                            corrected_hotels.append(selected)
                            continue
                    else:
                        # 品牌在该城市无门店
                        print(f"[Critic-品牌识别] ❌ 品牌'{hotel_name}'在{target_city}无门店，删除该约束")
                        continue
                
                # 步骤1：模糊匹配，找出所有高分候选（相似度>=75）
                all_matches = fuzzy_process.extract(hotel_name, hotel_names, limit=20)
                high_score_candidates = [match for match in all_matches if match[1] >= 75]
                
                if not high_score_candidates:
                    # 🔧 新增：检查中等相似度（60-75），可能是同义词/通俗名
                    medium_score_candidates = [match for match in all_matches if 60 <= match[1] < 75]
                    
                    if medium_score_candidates and self.llm.name != "EmptyLLM":
                        matched_name, similarity = medium_score_candidates[0]
                        print(f"[Critic-酒店] 中等相似度({similarity})匹配: '{hotel_name}' ≈ '{matched_name}'，使用LLM语义校验...")
                        verified_name = self._llm_verify_poi_match(
                            user_input=hotel_name,
                            fuzzy_match=matched_name,
                            city=target_city,
                            all_candidates=[c[0] for c in medium_score_candidates[:8]],
                            poi_type="hotel",  # 🔧 优化1：标记为酒店类型
                            full_query=original_poi_query
                        )
                        
                        if verified_name:
                            print(f"[Critic-酒店+LLM] 酒店名称校正（同义词/通俗名）: '{hotel_name}' -> '{verified_name}' (相似度: {similarity})")
                            corrected_hotels.append(verified_name)
                            continue
                    
                    # 没有找到匹配，或LLM确认不匹配，删除该约束
                    print(f"[Critic-酒店] ❌ 未找到匹配: '{hotel_name}'，删除该约束（数据库中不存在）")
                    # corrected_hotels.append(hotel_name)  # ❌ 删除这行，不保留不存在的名称
                    continue
                
                # 步骤2：如果只有一个高分候选，直接使用
                if len(high_score_candidates) == 1:
                    matched_name, similarity = high_score_candidates[0]
                    if hotel_name != matched_name:
                        print(f"[Critic-酒店] 酒店名称校正: '{hotel_name}' -> '{matched_name}' (相似度: {similarity})")
                    corrected_hotels.append(matched_name)
                    continue
                
                # 步骤3：多个候选，尝试使用位置信息筛选
                print(f"[Critic-酒店] '{hotel_name}' 有 {len(high_score_candidates)} 个候选，尝试位置语义匹配...")
                
                # 从原文中提取位置关键词（如"天河金融城"、"市中心"等）
                location_keywords = []
                if nature_language:
                    # 提取"在XX附近"、"XX周围"、"XX地区"等位置表达
                    location_patterns = [
                        r'在(.{2,10}?)(?:附近|周围|附近地区|地区|区域)',
                        r'位于(.{2,10}?)(?:附近|周围|地区)',
                        r'靠近(.{2,10})(?:[，。]|$)',
                    ]
                    for pattern in location_patterns:
                        matches = re.findall(pattern, nature_language)
                        location_keywords.extend(matches)
                
                # 清理位置关键词（去除停用词）
                location_keywords = [kw.strip() for kw in location_keywords if kw.strip()]
                location_keywords = [kw for kw in location_keywords if len(kw) >= 2 and kw not in ['市中心', '市内', '城区']]
                
                if location_keywords:
                    print(f"[Critic-酒店] 提取到位置关键词: {location_keywords}")
                    # 筛选名称中包含位置关键词的候选
                    location_filtered = []
                    for cand_name, score in high_score_candidates:
                        for keyword in location_keywords:
                            if keyword in cand_name:
                                location_filtered.append((cand_name, score))
                                break
                    
                    if location_filtered and (not original_poi_query or self.llm.name == "EmptyLLM"):
                        # 使用位置筛选后的最佳候选
                        best_candidate = max(location_filtered, key=lambda x: x[1])
                        matched_name, similarity = best_candidate
                        print(f"[Critic-酒店] 位置语义匹配成功: '{hotel_name}' -> '{matched_name}' (相似度: {similarity}, 匹配位置: {location_keywords})")
                        corrected_hotels.append(matched_name)
                        continue
                
                # 步骤4：没有位置信息或位置筛选失败，使用LLM语义校验
                if self.llm.name != "EmptyLLM" and len(high_score_candidates) > 1:
                    candidate_names = [c[0] for c in high_score_candidates[:8]]  # 限制候选数量
                    verified_name = self._llm_verify_poi_match(
                        user_input=hotel_name,
                        fuzzy_match=high_score_candidates[0][0],
                        city=target_city,
                        all_candidates=candidate_names,
                        poi_type="hotel",
                        full_query=original_poi_query
                    )
                    
                    if verified_name:
                        print(f"[Critic-酒店+LLM] LLM语义校验: '{hotel_name}' -> '{verified_name}'")
                        corrected_hotels.append(verified_name)
                    else:
                        # LLM无法确认，使用最高分候选
                        matched_name, similarity = high_score_candidates[0]
                        print(f"[Critic-酒店] 使用最高分候选: '{hotel_name}' -> '{matched_name}' (相似度: {similarity})")
                        corrected_hotels.append(matched_name)
                else:
                    # 使用最高分候选
                    matched_name, similarity = high_score_candidates[0]
                    if hotel_name != matched_name:
                        print(f"[Critic-酒店] 酒店名称校正: '{hotel_name}' -> '{matched_name}' (相似度: {similarity})")
                    corrected_hotels.append(matched_name)
            
            # 🔧 如果所有酒店都被删除，完全删除该约束（而不是设为空列表）
            if corrected_hotels:
                constraints['must_live_hotel'] = corrected_hotels
            else:
                if 'must_live_hotel' in constraints:
                    del constraints['must_live_hotel']
                    print(f"[Critic-酒店] 删除 must_live_hotel（所有酒店都未找到匹配）")
        
        # 🔧 新增：校正餐厅名称（支持位置语义匹配）
        if 'must_visit_restaurant' in constraints and self.db_restaurants.get(target_city):
            restaurant_names = self.db_restaurants[target_city]
            corrected_restaurants = []
            nature_language = query.get('nature_language', '') if query else ''
            
            for restaurant_name in constraints['must_visit_restaurant']:
                handled, choice = self._rerank_competing_poi(restaurant_name, target_city, restaurant_names, 'restaurant', original_poi_query)
                if handled:
                    corrected_restaurants.append(choice)
                    continue
                # 步骤1：模糊匹配，找出所有高分候选（相似度>=75）
                all_matches = fuzzy_process.extract(restaurant_name, restaurant_names, limit=20)
                high_score_candidates = [match for match in all_matches if match[1] >= 75]
                
                if not high_score_candidates:
                    # 🔧 检查中低相似度（40-75），使用LLM语义校验
                    # 降低阈值从60→40，因为"全聚德北京烤鸭"与"北京全聚德(前门店)"相似度只有38
                    medium_score_candidates = [match for match in all_matches if 40 <= match[1] < 75]
                    
                    if medium_score_candidates and self.llm.name != "EmptyLLM":
                        matched_name, similarity = medium_score_candidates[0]
                        print(f"[Critic-餐厅] 中低相似度({similarity})匹配: '{restaurant_name}' ≈ '{matched_name}'，使用LLM语义校验...")
                        verified_name = self._llm_verify_poi_match(
                            user_input=restaurant_name,
                            fuzzy_match=matched_name,
                            city=target_city,
                            all_candidates=[c[0] for c in medium_score_candidates[:10]],  # 增加候选数量到10个
                            poi_type="restaurant",  # 标记为餐厅类型
                            full_query=original_poi_query
                        )
                        
                        if verified_name:
                            print(f"[Critic-餐厅+LLM] 餐厅名称校正（品牌/同义词）: '{restaurant_name}' -> '{verified_name}' (相似度: {similarity})")
                            corrected_restaurants.append(verified_name)
                            continue
                    
                    # 没有找到匹配，或LLM确认不匹配，删除该约束
                    print(f"[Critic-餐厅] ❌ 未找到匹配: '{restaurant_name}'，删除该约束（数据库中不存在）")
                    # corrected_restaurants.append(restaurant_name)  # ❌ 删除这行，不保留不存在的名称
                    continue
                
                # 步骤2：如果只有一个高分候选，直接使用
                if len(high_score_candidates) == 1:
                    matched_name, similarity = high_score_candidates[0]
                    if restaurant_name != matched_name:
                        print(f"[Critic-餐厅] 餐厅名称校正: '{restaurant_name}' -> '{matched_name}' (相似度: {similarity})")
                    corrected_restaurants.append(matched_name)
                    continue
                
                # 步骤3：多个候选，尝试使用位置信息筛选
                print(f"[Critic-餐厅] '{restaurant_name}' 有 {len(high_score_candidates)} 个候选，尝试位置语义匹配...")
                
                # 从原文中提取位置关键词（如"天河金融城"、"XX路店"、"XX分店"等）
                location_keywords = []
                if nature_language:
                    # 提取"在XX附近"、"XX周围"、"XX地区"等位置表达
                    location_patterns = [
                        r'在(.{2,10}?)(?:附近|周围|附近地区|地区|区域)',
                        r'位于(.{2,10}?)(?:附近|周围|地区)',
                        r'靠近(.{2,10})(?:[，。]|$)',
                        r'(.{2,10}?)(?:路|街|区|广场)(?:店|分店)',  # 提取路名/街名+店后缀
                    ]
                    for pattern in location_patterns:
                        matches = re.findall(pattern, nature_language)
                        location_keywords.extend(matches)
                    
                    # 🔧 特殊处理：从餐厅名称本身提取分店信息（如"XX(XX店)"中的括号内容）
                    bracket_match = re.search(r'[（(]([^)）]+店)', nature_language)
                    if bracket_match:
                        location_keywords.append(bracket_match.group(1))
                
                # 清理位置关键词（去除停用词）
                location_keywords = [kw.strip() for kw in location_keywords if kw.strip()]
                location_keywords = [kw for kw in location_keywords if len(kw) >= 2 and kw not in ['市中心', '市内', '城区', '店', '分店']]
                
                if location_keywords:
                    print(f"[Critic-餐厅] 提取到位置关键词: {location_keywords}")
                    # 筛选名称中包含位置关键词的候选
                    location_filtered = []
                    for cand_name, score in high_score_candidates:
                        for keyword in location_keywords:
                            # 检查候选名称中是否包含关键词（支持括号内匹配）
                            if keyword in cand_name or keyword in cand_name.replace('（', '(').replace('）', ')'):
                                location_filtered.append((cand_name, score))
                                break
                    
                    if location_filtered and (not original_poi_query or self.llm.name == "EmptyLLM"):
                        # 使用位置筛选后的最佳候选
                        best_candidate = max(location_filtered, key=lambda x: x[1])
                        matched_name, similarity = best_candidate
                        print(f"[Critic-餐厅] 位置语义匹配成功: '{restaurant_name}' -> '{matched_name}' (相似度: {similarity}, 匹配位置: {location_keywords})")
                        corrected_restaurants.append(matched_name)
                        continue
                
                # 步骤4：没有位置信息或位置筛选失败，使用LLM语义校验
                if self.llm.name != "EmptyLLM" and len(high_score_candidates) > 1:
                    candidate_names = [c[0] for c in high_score_candidates[:8]]  # 限制候选数量
                    verified_name = self._llm_verify_poi_match(
                        user_input=restaurant_name,
                        fuzzy_match=high_score_candidates[0][0],
                        city=target_city,
                        all_candidates=candidate_names,
                        poi_type="restaurant",
                        full_query=original_poi_query
                    )
                    
                    if verified_name:
                        print(f"[Critic-餐厅+LLM] LLM语义校验: '{restaurant_name}' -> '{verified_name}'")
                        corrected_restaurants.append(verified_name)
                    else:
                        # LLM无法确认，使用最高分候选
                        matched_name, similarity = high_score_candidates[0]
                        print(f"[Critic-餐厅] 使用最高分候选: '{restaurant_name}' -> '{matched_name}' (相似度: {similarity})")
                        corrected_restaurants.append(matched_name)
                else:
                    # 使用最高分候选
                    matched_name, similarity = high_score_candidates[0]
                    if restaurant_name != matched_name:
                        print(f"[Critic-餐厅] 餐厅名称校正: '{restaurant_name}' -> '{matched_name}' (相似度: {similarity})")
                    corrected_restaurants.append(matched_name)
            
            constraints['must_visit_restaurant'] = corrected_restaurants
        
        # 🔧 新增：校正不去的餐厅名称（简单模糊匹配即可）
        if 'must_not_visit_restaurant' in constraints and self.db_restaurants.get(target_city):
            restaurant_names = self.db_restaurants[target_city]
            corrected_restaurants = []
            
            for restaurant_name in constraints['must_not_visit_restaurant']:
                best_match = fuzzy_process.extractOne(restaurant_name, restaurant_names)
                if best_match and best_match[1] >= 75:
                    if restaurant_name != best_match[0]:
                        print(f"[Critic-餐厅] 不去的餐厅名称校正: '{restaurant_name}' -> '{best_match[0]}' (相似度: {best_match[1]})")
                    corrected_restaurants.append(best_match[0])
                elif best_match and 40 <= best_match[1] < 75:
                    # 🔧 中低相似度（40-75），使用LLM语义校验
                    matched_name, similarity = best_match
                    if self.llm.name != "EmptyLLM":
                        print(f"[Critic-餐厅] 中低相似度({similarity})匹配: '{restaurant_name}' ≈ '{matched_name}'，使用LLM语义校验...")
                        verified_name = self._llm_verify_poi_match(
                            user_input=restaurant_name,
                            fuzzy_match=matched_name,
                            city=target_city,
                            all_candidates=restaurant_names[:20],  # 限制候选数量
                            poi_type="restaurant",
                            full_query=original_poi_query
                        )
                        
                        if verified_name:
                            print(f"[Critic-餐厅+LLM] 不去的餐厅名称校正（同义词/通俗名）: '{restaurant_name}' -> '{verified_name}' (相似度: {similarity})")
                            corrected_restaurants.append(verified_name)
                        else:
                            print(f"[Critic-餐厅+LLM] ❌ 删除约束: '{restaurant_name}'（LLM确认与'{matched_name}'语义不同）")
                    else:
                        # 无LLM，相似度不够高，删除该约束
                        print(f"[Critic-餐厅] ❌ 删除约束: '{restaurant_name}'（相似度{similarity}<75，无LLM校验）")
                else:
                    # 找不到匹配，删除该约束（数据库中不存在）
                    similarity_info = f"相似度{best_match[1]}" if best_match else "无匹配"
                    print(f"[Critic-餐厅] ❌ 删除约束: '{restaurant_name}'（{similarity_info}<60，数据库中不存在）")
                    # corrected_restaurants.append(restaurant_name)  # ❌ 不保留不存在的餐厅
            
            constraints['must_not_visit_restaurant'] = corrected_restaurants
        
        # 🔧 新增：校正酒店特征（过滤无效特征）
        # 有效的酒店特征列表（来自数据库）
        VALID_HOTEL_FEATURES = {
            "24小时前台", "Boss推荐", "SPA", "中式庭院", "亲子主题房", "会议厅", "位置超好", "停车场",
            "健身室", "儿童乐园", "儿童俱乐部", "儿童泳池", "充电桩", "免费停车", "农家乐", "别墅",
            "动人夜景", "历史名宅", "厨房", "商务中心", "四合院", "园林建筑", "多功能厅", "套房",
            "宠物友好", "客栈", "家庭房", "小而美", "山景房", "影音房", "情侣房", "拍照出片",
            "提前入园", "日光浴场", "智能客控", "智能马桶", "机器人服务", "桌球室", "桑拿",
            "棋牌室", "民宿", "江河景房", "泳池", "洗衣房", "洗衣服务", "洗衣机", "海景房",
            "温泉", "温泉泡汤", "湖景房", "湖畔美居", "特色住宿", "电竞房", "电竞酒店",
            "私人泳池", "私汤房", "空气净化器", "空调", "穿梭机场班车", "窗外好景",
            "管家服务", "网红泳池", "美食酒店", "老洋房", "自营亲子房", "自营影音房",
            "自营舒睡房", "茶室", "行政酒廊", "行李寄存", "设计师酒店", "迷人海景", "酒店公寓"
        }
        
        # 🔧 中文城市名到拼音的映射
        CITY_NAME_MAPPING = {
            '北京': 'beijing',
            '成都': 'chengdu',
            '重庆': 'chongqing',
            '广州': 'guangzhou',
            '杭州': 'hangzhou',
            '南京': 'nanjing',
            '上海': 'shanghai',
            '深圳': 'shenzhen',
            '苏州': 'suzhou',
            '武汉': 'wuhan',
        }
        
        # 🔧 各城市实际存在的酒店特征（基于数据库统计）
        CITY_SPECIFIC_FEATURES = {
            'beijing': ['免费停车', '泳池', '桑拿', '机器人服务', '管家服务', '家庭房', '多功能厅', '智能客控', '健身室', 'SPA', '充电桩', '酒店公寓', '停车场', '影音房', '四合院', '自营亲子房', '网红泳池', '行政酒廊', '洗衣房', '设计师酒店', '会议厅', '日光浴场', '儿童乐园', '亲子主题房', '温泉', '动人夜景', '拍照出片', '茶室', '江河景房', '套房', '桌球室', '棋牌室', '山景房', '私人泳池', '洗衣服务', '湖景房', '行李寄存', '提前入园', '美食酒店', '窗外好景'],
            'chengdu': ['免费停车', '管家服务', '家庭房', '泳池', '桑拿', '停车场', '酒店公寓', '窗外好景', 'SPA', '智能客控', '机器人服务', '日光浴场', '动人夜景', '江河景房', '棋牌室', '充电桩', '影音房', '行政酒廊', '自营亲子房', '亲子主题房', '24小时前台', '网红泳池', '多功能厅', '民宿', '山景房', '茶室', 'Boss推荐', '私人泳池', '私汤房', '空气净化器', '智能马桶', '情侣房', '儿童俱乐部', '健身室', '儿童乐园', '湖景房'],
            'chongqing': ['免费停车', '家庭房', '江河景房', '管家服务', '泳池', '24小时前台', '充电桩', '山景房', '酒店公寓', '窗外好景', '棋牌室', '停车场', '影音房', '动人夜景', '桑拿', '民宿', '健身室', '智能客控', '茶室', '情侣房', '湖景房', '温泉泡汤', 'SPA', '洗衣房', '拍照出片', '空调', 'Boss推荐', '儿童俱乐部', '多功能厅', '机器人服务', '私人泳池', '行政酒廊', '儿童乐园', '电竞房', '商务中心', '设计师酒店', '穿梭机场班车', '洗衣机', '智能马桶'],
            'guangzhou': ['免费停车', '桑拿', '泳池', '家庭房', '管家服务', '机器人服务', '窗外好景', '影音房', '停车场', '日光浴场', 'SPA', '网红泳池', '自营亲子房', '亲子主题房', '会议厅', '健身室', '充电桩', '智能客控', '酒店公寓', '多功能厅', '江河景房', '洗衣房', '儿童乐园', '动人夜景', '智能马桶', '山景房', '私汤房', '湖景房', '私人泳池', 'Boss推荐', '设计师酒店', '行政酒廊', '小而美', '民宿', '别墅'],
            'hangzhou': ['免费停车', '泳池', '管家服务', '家庭房', '民宿', '停车场', '山景房', '湖景房', '桑拿', 'SPA', '江河景房', '窗外好景', '机器人服务', '充电桩', '影音房', '24小时前台', '湖畔美居', '酒店公寓', '多功能厅', '日光浴场', '网红泳池', '会议厅', '行政酒廊', '动人夜景', '历史名宅', '园林建筑', '中式庭院', '设计师酒店', '亲子主题房', '私人泳池', '健身室', '空调', '小而美', '智能马桶', '电竞房', '茶室', '钓鱼', '别墅', '客栈', '洗衣房', '洗衣机'],
            'nanjing': ['免费停车', '泳池', '家庭房', '桑拿', '管家服务', '停车场', '24小时前台', '机器人服务', '湖景房', '窗外好景', '民宿', '健身室', 'SPA', '多功能厅', '酒店公寓', '动人夜景', '充电桩', '亲子主题房', '山景房', '客栈', '儿童乐园', '影音房', '江河景房', '空气净化器', '棋牌室', '自营影音房', 'Boss推荐', '别墅', '特色住宿', '湖畔美居', '空调', '电竞房', '会议厅', '电竞酒店', '日光浴场', '温泉泡汤'],
            'shanghai': ['免费停车', '泳池', '桑拿', '管家服务', '家庭房', '机器人服务', '停车场', 'SPA', '设计师酒店', '充电桩', '江河景房', '窗外好景', '酒店公寓', 'Boss推荐', '行政酒廊', '亲子主题房', '多功能厅', '会议厅', '儿童乐园', '健身室', '湖景房', '24小时前台', '民宿', '客栈', '空调', '动人夜景', '日光浴场', '智能客控', '老洋房', '棋牌室', '影音房', '网红泳池', '拍照出片', '别墅', '私人泳池', '商务中心', '特色住宿', '历史名宅', '洗衣房'],
            'shenzhen': ['免费停车', '停车场', '泳池', '网红泳池', '管家服务', '自营影音房', '家庭房', '充电桩', '桑拿', 'SPA', '日光浴场', '影音房', '机器人服务', '酒店公寓', '设计师酒店', '多功能厅', '窗外好景', '健身室', '海景房', '动人夜景', '行政酒廊', '山景房', '厨房', '24小时前台', '自营亲子房', '智能客控', '亲子主题房', '私人泳池', '情侣房', '湖景房', '茶室', '儿童俱乐部', '拍照出片', '迷人海景', '棋牌室'],
            'suzhou': ['免费停车', '泳池', '家庭房', '桑拿', '管家服务', '网红泳池', '窗外好景', '园林建筑', '湖景房', '停车场', '日光浴场', 'SPA', '充电桩', '民宿', '山景房', '空调', '江河景房', '客栈', '农家乐', '影音房', '机器人服务', '智能客控', '湖畔美居', '亲子主题房', '私人泳池', 'Boss推荐', '动人夜景', '儿童乐园', '情侣房', '茶室', '私汤房'],
            'wuhan': ['免费停车', '家庭房', '24小时前台', '窗外好景', '停车场', '泳池', '管家服务', '桑拿', '棋牌室', '影音房', '机器人服务', '江河景房', 'SPA', '自营亲子房', '空调', '民宿', '湖景房', '多功能厅', '充电桩', '穿梭机场班车', '智能客控', '湖畔美居', '儿童乐园', '日光浴场', '酒店公寓', '情侣房', '行政酒廊', '网红泳池', '自营舒睡房', '位置超好', '茶室', '小而美', '儿童泳池', '电竞房', '山景房', '宠物友好', '洗衣房', '空气净化器'],
        }
        
        if 'must_live_hotel_feature' in constraints and isinstance(constraints['must_live_hotel_feature'], list):
            valid_features = []
            invalid_features = []
            nature_language = query.get('nature_language', '') if query else ''
            
            # 🔧 获取目标城市支持的特征集（支持中英文城市名）
            city_key = CITY_NAME_MAPPING.get(target_city, target_city.lower())
            city_features = CITY_SPECIFIC_FEATURES.get(city_key, [])
            
            if city_features:
                print(f"[Critic-酒店特征-城市映射] 目标城市'{target_city}' → '{city_key}'，该城市支持{len(city_features)}种酒店特征")
            else:
                print(f"[Critic-酒店特征-城市映射] ⚠️ 警告：目标城市'{target_city}'未找到特征数据，跳过城市过滤")
            
            for feature in constraints['must_live_hotel_feature']:
                # 🔧 优先级1：检查特征是否在目标城市存在
                if feature not in city_features and city_features:
                    invalid_features.append(feature)
                    print(f"[Critic-酒店特征-城市过滤] ❌ 删除'{feature}'特征：目标城市'{target_city}'的酒店数据库中不存在该特征")
                    continue
                
                # 🔧 优先级2：特殊处理"位置超好"特征（需要严格验证用户意图）
                if feature == "位置超好":
                    # 检查是否明确提到市中心相关关键词
                    downtown_keywords = ['市中心', '市中心附近', '市中心区域', '市中心地带', '市中心位置', 
                                        '市区中心', '繁华地段', '市中心区', '中心城区', '市中心酒店',
                                        '住在市中心', '市中心住宿', '中心位置']
                    has_downtown_keyword = any(keyword in nature_language for keyword in downtown_keywords)
                    
                    if not has_downtown_keyword:
                        invalid_features.append(feature)
                        print(f"[Critic-酒店特征] ❌ 删除'位置超好'特征：原文未明确提到'市中心'等关键词（可能是LLM过度推理）")
                    else:
                        valid_features.append(feature)
                        print(f"[Critic-酒店特征] ✅ 保留'位置超好'特征：原文明确提到市中心相关关键词")
                # 🔧 优先级3：检查特征是否在全局白名单中
                elif feature in VALID_HOTEL_FEATURES:
                    valid_features.append(feature)
                else:
                    invalid_features.append(feature)
            
            if invalid_features:
                print(f"[Critic-酒店特征] ❌ 删除无效特征: {invalid_features}（数据库中不存在或未明确提及）")
            
            if valid_features:
                constraints['must_live_hotel_feature'] = valid_features
            else:
                # 所有特征都无效，删除该约束
                constraints.pop('must_live_hotel_feature', None)
        
        if 'must_not_live_hotel_feature' in constraints and isinstance(constraints['must_not_live_hotel_feature'], list):
            valid_features = []
            invalid_features = []
            
            # 🔧 获取目标城市支持的特征集（支持中英文城市名）
            city_key = CITY_NAME_MAPPING.get(target_city, target_city.lower())
            city_features = CITY_SPECIFIC_FEATURES.get(city_key, [])
            
            if city_features:
                print(f"[Critic-酒店特征-城市映射（不希望）] 目标城市'{target_city}' → '{city_key}'，该城市支持{len(city_features)}种酒店特征")
            
            for feature in constraints['must_not_live_hotel_feature']:
                # 🔧 优先级1：检查特征是否在目标城市存在
                if feature not in city_features and city_features:
                    invalid_features.append(feature)
                    print(f"[Critic-酒店特征-城市过滤] ❌ 删除'{feature}'特征（不希望）：目标城市'{target_city}'的酒店数据库中不存在该特征")
                    continue
                
                # 🔧 优先级2：检查特征是否在全局白名单中
                if feature in VALID_HOTEL_FEATURES:
                    valid_features.append(feature)
                else:
                    invalid_features.append(feature)
            
            if invalid_features:
                print(f"[Critic-酒店特征] ❌ 删除无效特征（不希望）: {invalid_features}（数据库中不存在）")
            
            if valid_features:
                constraints['must_not_live_hotel_feature'] = valid_features
            else:
                # 所有特征都无效，删除该约束
                constraints.pop('must_not_live_hotel_feature', None)
        
        # 🔧 最终清理：如果同时存在 must_live_hotel_price_per_person_per_night 和 hotel_budget
        # 删除 hotel_budget（因为已经转换为人均价格）
        if 'must_live_hotel_price_per_person_per_night' in constraints and 'hotel_budget' in constraints:
            del constraints['hotel_budget']
            print(f"[Critic-最终清理] 删除冗余的 hotel_budget（已有 must_live_hotel_price_per_person_per_night）")
        
        # 🆕 新增：合并预算与分项预算冲突检测
        if 'merged_budget_pool' in constraints and isinstance(constraints['merged_budget_pool'], list):
            # 类型到字段的映射
            type_field_map = {
                'attraction': 'attraction_budget',
                'innercity': 'innercity_budget',
                'restaurant': 'restaurant_budget',
                'hotel': 'hotel_budget',
            }
            
            # 检查每个合并预算池
            for pool in constraints['merged_budget_pool']:
                types = pool.get('types', [])
                pool_total = pool.get('total', 0)
                description = pool.get('description', '')
                
                # 检查是否同时设置了分项预算（冲突）
                conflicts = []
                for budget_type in types:
                    field_name = type_field_map.get(budget_type)
                    if field_name and constraints.get(field_name):
                        conflicts.append((budget_type, field_name, constraints[field_name]))
                
                if conflicts:
                    print(f"[Critic-预算冲突] 检测到合并预算与分项预算冲突")
                    print(f"  合并预算: '{description}' = {pool_total}元 (覆盖类型: {types})")
                    for budget_type, field_name, value in conflicts:
                        print(f"  分项预算: {field_name} = {value}元")
                    
                    # 修正策略：优先使用合并预算，删除分项预算
                    for budget_type, field_name, value in conflicts:
                        del constraints[field_name]
                        print(f"  → 删除分项预算 {field_name}（优先使用合并预算）")
                        
                        # 🔧 新增：如果删除了hotel_budget，也要删除相关的must_live_hotel_price_per_person_per_night
                        if field_name == 'hotel_budget':
                            if 'must_live_hotel_price_per_person_per_night' in constraints:
                                del constraints['must_live_hotel_price_per_person_per_night']
                                print(f"  → 同时删除 must_live_hotel_price_per_person_per_night（依赖于hotel_budget）")
        
        # 🔧 新增：清理依赖于合并预算的错误推断约束
        if 'merged_budget_pool' in constraints and isinstance(constraints['merged_budget_pool'], list):
            for pool in constraints['merged_budget_pool']:
                pool_types = pool.get('types', [])
                
                # 如果合并预算包含hotel，检查是否有不合理的价格约束
                if 'hotel' in pool_types:
                    if 'must_live_hotel_price_per_person_per_night' in constraints:
                        price = constraints['must_live_hotel_price_per_person_per_night']
                        # 删除不合理的价格约束（≤0元或None，可能是错误推断）
                        if price is not None and price <= 0:
                            del constraints['must_live_hotel_price_per_person_per_night']
                            print(f"[Critic-预算清理] 删除不合理的人均每晚价格约束: {price}元（合并预算场景下的错误推断）")
                        elif price is None:
                            del constraints['must_live_hotel_price_per_person_per_night']
                            print(f"[Critic-预算清理] 删除None的人均每晚价格约束（合并预算场景下的错误推断）")
                    
                    # 同时删除可能错误推断的hotel_budget=0
                    if 'hotel_budget' in constraints and constraints['hotel_budget'] is not None and constraints['hotel_budget'] == 0:
                        del constraints['hotel_budget']
                        print(f"[Critic-预算清理] 删除错误推断的 hotel_budget=0（合并预算场景）")
        
        # 🆕 新增：合并预算池预处理（转换为估算分项预算）
        if 'merged_budget_pool' in constraints and isinstance(constraints['merged_budget_pool'], list):
            constraints = self._decompose_merged_budget_pools(constraints, query)
        
        return constraints
