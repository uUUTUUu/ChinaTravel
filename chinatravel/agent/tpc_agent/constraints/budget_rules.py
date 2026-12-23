"""Constraint processing component (assembled by ConstraintPipeline)."""
import re
from chinatravel.agent.tpc_agent.resources.city_consumption_mapping import get_city_consumption_data

class BudgetRulesMixin:
    def _fix_exclusion_budget_parsing(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正"除了X"否定表达的预算误判
        
        问题：
        - "除来回机票，预算10000元" → LLM误判为 intercity_budget: 10000
        - 正确：10000是除了城际交通外的其他费用（合并预算池）
        
        修正策略：
        - 检测"除...外"模式 + 预算数字
        - 判断被排除的类型（intercity/hotel/restaurant）
        - 如果发现误判，转换为合并预算池
        """
        print(f"[否定表达修正-调试] 开始检查否定表达预算（原文前100字）: {nature_language[:100] if nature_language else 'None'}...")
        
        # 否定表达模式（按优先级排序）
        exclusion_patterns = [
            # 模式1: "除来回/往返的...交通/机票/高铁"
            {
                'pattern': r'除(?:了)?(?:来回|往返|去程|返程)的?(?:高铁|飞机|机票|火车|动车|交通|票)?(?:/|或)?(?:高铁|飞机|机票|火车|动车)?.*?(?:花费|花的钱|预算|费用|钱).*?不?超?过?.*?(\d+)',
                'excluded_type': 'intercity',
                'keywords': ['来回', '往返', '去程', '返程', '机票', '高铁票', '飞机'],
            },
            # 模式2: "除跨区域/城际交通"
            {
                'pattern': r'除(?:了)?(?:跨区域|城际|跨城|长途)?交通(?:外|之外)?.*?(?:计划|预算|花费|费用|钱).*?(\d+)',
                'excluded_type': 'intercity',
                'keywords': ['跨区域', '城际', '跨城', '长途'],
            },
            # 模式3: "在X地花的钱"（隐式排除城际交通）
            {
                'pattern': r'在[\u4e00-\u9fa5]{2,4}(?:花费|花的钱|预算|费用|钱).*?不?超?过?.*?(\d+)',
                'excluded_type': 'intercity',
                'keywords': ['在', '花的钱', '花费'],
            },
            # 模式4: "除住宿/酒店"
            {
                'pattern': r'除(?:了)?(?:住宿|酒店|住费)(?:外|之外)?.*?(?:计划|预算|花费|费用|钱).*?(\d+)',
                'excluded_type': 'hotel',
                'keywords': ['住宿', '酒店'],
            },
            # 模式5: "除餐饮/吃饭"
            {
                'pattern': r'除(?:了)?(?:餐饮|吃饭|餐费|吃的)(?:外|之外)?.*?(?:计划|预算|花费|费用|钱).*?(\d+)',
                'excluded_type': 'restaurant',
                'keywords': ['餐饮', '吃饭'],
            },
        ]
        
        for idx, pattern_info in enumerate(exclusion_patterns):
            pattern = pattern_info['pattern']
            excluded_type = pattern_info['excluded_type']
            keywords = pattern_info['keywords']
            
            match = re.search(pattern, nature_language)
            if not match:
                print(f"[否定表达修正-调试] 模式{idx+1}未匹配（排除类型: {excluded_type}）")
                continue
            
            print(f"[否定表达修正-调试] 模式{idx+1}匹配成功！提取到: '{match.group(0)}'，金额: {match.group(1)}元")
            
            # 提取预算数字
            budget_amount = int(match.group(1))
            matched_text = match.group(0)
            
            # 检查是否存在误判（该预算被错误地分配给了被排除的类型）
            type_budget_map = {
                'intercity': 'intercity_budget',
                'hotel': 'hotel_budget',
                'restaurant': 'restaurant_budget',
                'attraction': 'attraction_budget',
                'innercity': 'innercity_budget',
            }
            
            wrong_key = type_budget_map.get(excluded_type)
            
            # 🔧 调试：显示当前预算状态
            main_value = main_constraints.get(wrong_key, 'None')
            req_value = requirement_list[0].get(wrong_key, 'None') if requirement_list and isinstance(requirement_list[0], dict) else 'None'
            print(f"[否定表达修正-调试] 检查 {wrong_key}:")
            print(f"  - main_constraints[{wrong_key}] = {main_value}")
            print(f"  - requirement_list[0][{wrong_key}] = {req_value}")
            print(f"  - 提取的金额 = {budget_amount}")
            
            # 🔧 关键判断：如果被排除类型的预算 == 提取的数字 → 误判
            # 需要同时检查 main_constraints 和 requirement_list[0]（LLM可能把约束放在不同位置）
            has_wrong_budget_in_main = (wrong_key and main_constraints.get(wrong_key) == budget_amount)
            has_wrong_budget_in_req = (wrong_key and requirement_list and isinstance(requirement_list[0], dict) 
                                      and requirement_list[0].get(wrong_key) == budget_amount)
            
            print(f"[否定表达修正-调试] 误判检测结果: main={has_wrong_budget_in_main}, req={has_wrong_budget_in_req}")
            
            if has_wrong_budget_in_main or has_wrong_budget_in_req:
                print(f"[否定表达修正] 检测到否定表达预算误判")
                print(f"  原文: '{matched_text}'")
                print(f"  错误理解: {wrong_key}={budget_amount}元（把{budget_amount}理解成{excluded_type}的预算了）")
                print(f"  正确理解: {budget_amount}元是除{excluded_type}外的其他费用")
                
                # 🔧 从两个位置都删除错误的约束
                if wrong_key in main_constraints:
                    del main_constraints[wrong_key]
                    print(f"  → 从main_constraints删除 {wrong_key}")
                
                if requirement_list and isinstance(requirement_list[0], dict) and wrong_key in requirement_list[0]:
                    del requirement_list[0][wrong_key]
                    print(f"  → 从requirement_list[0]删除 {wrong_key}")
                
                # 🔧 生成剩余类型列表（所有类型 - 被排除类型）
                all_types = ['intercity', 'innercity', 'attraction', 'restaurant', 'hotel']
                remaining_types = [t for t in all_types if t != excluded_type]
                
                # 🔧 创建合并预算池
                new_pool = {
                    "types": remaining_types,
                    "total": budget_amount,
                    "description": f"除{excluded_type}外的费用"
                }
                
                # 🔧 添加到merged_budget_pool（避免覆盖已存在的池）
                if 'merged_budget_pool' not in main_constraints or not main_constraints['merged_budget_pool']:
                    main_constraints['merged_budget_pool'] = []
                
                if not isinstance(main_constraints['merged_budget_pool'], list):
                    main_constraints['merged_budget_pool'] = [main_constraints['merged_budget_pool']]
                
                main_constraints['merged_budget_pool'].append(new_pool)
                
                # 🔧 同步到requirement_list
                if requirement_list and isinstance(requirement_list[0], dict):
                    if 'merged_budget_pool' not in requirement_list[0] or not requirement_list[0]['merged_budget_pool']:
                        requirement_list[0]['merged_budget_pool'] = []
                    
                    if not isinstance(requirement_list[0]['merged_budget_pool'], list):
                        requirement_list[0]['merged_budget_pool'] = [requirement_list[0]['merged_budget_pool']]
                    
                    requirement_list[0]['merged_budget_pool'].append(new_pool)
                
                print(f"  → 已创建合并预算池: {remaining_types}, 总额={budget_amount}元")
                
                # 只修正第一个匹配，避免重复
                break
        
        return main_constraints, requirement_list

    def _get_city_consumption_reference(self, target_city: str) -> dict:
        """
        从预计算的JSON文件加载城市消费参考数据（零延迟）
        
        设计参考: cuisine_food_mapping.py
        数据文件: city_consumption_reference.json
        
        Returns:
            {
                'attraction': {'min': X, 'avg': Y, 'max': Z, 'median': M, 'free_count': N, 'total_count': T},
                'restaurant': {'min': X, 'avg': Y, 'max': Z, 'median': M},
                'hotel': {'min': X, 'avg': Y, 'max': Z, 'median': M}
            }
        """
        # 🔧 中文城市名到拼音的映射（JSON文件中的key是拼音）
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
            
        # 🔧 转换为拼音（如果输入是中文）
        city_key = CITY_NAME_MAPPING.get(target_city, target_city.lower())
        
        # 🔧 使用预计算数据模块（懒加载+缓存）
        all_cities_data = get_city_consumption_data()
        reference = all_cities_data.get(city_key, {})
        
        if reference:
            print(f"[消费参考] 从预计算文件加载 {target_city} ({city_key}) 数据成功")
        else:
            print(f"[消费参考] ⚠️ 预计算文件中未找到 {target_city} ({city_key}) 数据")
        
        return reference

    def _decompose_by_median_weights(self, pool: dict, query: dict) -> dict:
        """
        基于数据库中位数计算权重（数据驱动，无需LLM）
        
        策略：
        1. 根据中位数消费计算每个类型的"理论需求"
        2. 按需求比例分配预算
        3. 如果数据缺失，降级到固定权重
        
        Args:
            pool: 合并预算池
            query: 查询对象
        
        Returns:
            分配结果
        """
        types = pool.get('types', [])
        total = pool.get('total', 0)
        
        if not types or total <= 0 or not query:
            return {}
        
        # 🔧 获取城市消费数据
        target_city = query.get('target_city', '')
        consumption_ref = self._get_city_consumption_reference(target_city)
        
        if not consumption_ref:
            # 无数据，降级到固定权重
            print(f"[中位数权重] 无消费数据，降级到固定权重")
            return self._decompose_by_fixed_weights(pool)
        
        # 🔧 计算每个类型的"理论需求"（基于中位数）
        days = query.get('days', 1)
        people = query.get('people_number', 1)
        nights = days - 1
        
        # 🔧 优化：查询最便宜酒店价格，用于计算酒店刚性成本
        min_hotel_price = None
        if 'hotel' in types:
            try:
                # 从约束中获取房间要求
                constraints = getattr(self, '_current_constraints', {})
                bed_number = constraints.get('bed_number')
                room_number = constraints.get('room_number', 1)
                
                # 查询酒店数据
                hotel_df = self.collect_poi_info_all(target_city, 'accommodation')
                
                if hotel_df is not None and not hotel_df.empty:
                    # 过滤符合bed_number要求的酒店
                    if bed_number is not None:
                        hotel_df = hotel_df[hotel_df['numbed'] == bed_number]
                    
                    if not hotel_df.empty:
                        # 获取最便宜的酒店价格（每间每晚）
                        min_hotel_price = hotel_df['price'].min()
                        print(f"[酒店成本优化] 查询到最便宜酒店: {min_hotel_price}元/间/晚 (bed_number={bed_number}, room_number={room_number})")
            except Exception as e:
                print(f"[酒店成本优化] 查询失败: {e}，使用中位数估算")
        
        theoretical_needs = {}
        
        if 'hotel' in types and 'hotel' in consumption_ref:
            # 🔧 优化：酒店刚性成本 = 最便宜酒店价格 × room_number × nights × 1.5
            # 理由：
            # 1. 基于真实数据（最便宜酒店），而非人均上限估算
            # 2. 1.5倍上浮留出选择空间（不一定选最便宜的）
            # 3. 避免高估导致预算分配失衡
            
            if min_hotel_price is not None:
                # 使用查询到的最便宜酒店价格
                constraints = getattr(self, '_current_constraints', {})
                room_number = constraints.get('room_number', 1)
                
                # 最便宜酒店总成本
                min_total_cost = min_hotel_price * room_number * nights
                
                # 上浮50%作为理论需求
                theoretical_needs['hotel'] = min_total_cost * 1.5
                print(f"[中位数权重-酒店优化] hotel理论需求: {min_hotel_price}元/间/晚 × {room_number}间 × {nights}晚 × 1.5 = {theoretical_needs['hotel']:.0f}元")
                print(f"  → 最低成本: {min_total_cost:.0f}元, 预留缓冲: {theoretical_needs['hotel'] - min_total_cost:.0f}元")
            else:
                # 降级到中位数（无法查询到最便宜酒店时）
                theoretical_needs['hotel'] = nights * consumption_ref['hotel']['median']
                print(f"[中位数权重] hotel理论需求（降级）: {nights}晚 × {consumption_ref['hotel']['median']}元 = {theoretical_needs['hotel']}元")
        
        if 'restaurant' in types and 'restaurant' in consumption_ref:
            # 餐饮：餐数 × 人数 × 中位数
            meals = days * 3
            theoretical_needs['restaurant'] = meals * people * consumption_ref['restaurant']['median']
            print(f"[中位数权重] restaurant理论需求: {meals}餐 × {people}人 × {consumption_ref['restaurant']['median']}元 = {theoretical_needs['restaurant']}元")
        
        if 'attraction' in types and 'attraction' in consumption_ref:
            # 景点：估算景点数 × 平均门票 × 人数
            visits = min(days * 2, 6)
            free_rate = consumption_ref['attraction']['free_count'] / consumption_ref['attraction']['total_count']
            paid_visits = max(int(visits * (1 - free_rate)), 1)  # 至少1个收费
            theoretical_needs['attraction'] = paid_visits * consumption_ref['attraction']['avg'] * people
            print(f"[中位数权重] attraction理论需求: {visits}个景点（其中{paid_visits}个收费） × {consumption_ref['attraction']['avg']}元 × {people}人 = {theoretical_needs['attraction']}元")
        
        if 'innercity' in types:
            # 🔧 优化：市内交通 = 12元/人/天（考虑地铁+少量出租车）
            # 理由：
            # - 地铁主要票价2-5元/人/次，每天2-3次 = 6-15元/人/天
            # - 考虑偶尔需要出租车（短途10-20元/次）
            # - 12元/人/天是合理的中等估算
            daily_per_person = 12  # 元/人/天
            theoretical_needs['innercity'] = days * people * daily_per_person
            print(f"[中位数权重] innercity理论需求: {days}天 × {people}人 × {daily_per_person}元/人/天 = {theoretical_needs['innercity']}元")
        
        if 'intercity' in types:
            # 城际交通：往返估算
            theoretical_needs['intercity'] = 800 * people
            print(f"[中位数权重] intercity理论需求: {people}人往返 × 800元 = {theoretical_needs['intercity']}元")
        
        # 🔧 按理论需求比例分配预算
        need_sum = sum(theoretical_needs.values())
        
        if need_sum == 0:
            # 降级到固定权重
            print(f"[中位数权重] 理论需求为0，降级到固定权重")
            return self._decompose_by_fixed_weights(pool)
        
        allocated = {}
        allocated_sum = 0
        
        for i, t in enumerate(types):
            if i == len(types) - 1:
                # 最后一项：剩余预算（避免舍入误差）
                allocated[t] = total - allocated_sum
            else:
                # 按比例分配
                need = theoretical_needs.get(t, 0)
                amount = int(total * need / need_sum)
                allocated[t] = amount
                allocated_sum += amount
        
        print(f"[中位数权重] 分配结果: {allocated}，总和={sum(allocated.values())}元")
        
        return allocated

    def _decompose_by_fixed_weights(self, pool: dict) -> dict:
        """
        固定权重兜底方案（当LLM失败时使用）
        
        Args:
            pool: 合并预算池
        
        Returns:
            分配结果
        """
        types = pool.get('types', [])
        total = pool.get('total', 0)
        
        # 🔧 经验权重（基于实际旅游消费数据调优）
        base_weights = {
            'intercity': 10,    # 城际交通（机票/火车票通常最贵）
            'hotel': 5,         # 酒店住宿（第二大开支）
            'restaurant': 1.5,  # 餐饮
            'attraction': 1,    # 景点门票
            'innercity': 0.5    # 市内交通（最便宜）
        }
        
        # 计算权重总和
        weight_sum = sum(base_weights.get(t, 1) for t in types)
        
        # 按权重分配
        allocated = {}
        allocated_sum = 0
        
        for i, t in enumerate(types):
            weight = base_weights.get(t, 1)
            
            # 🔧 最后一项：直接用剩余预算（避免舍入误差）
            if i == len(types) - 1:
                allocated[t] = total - allocated_sum
            else:
                amount = int(total * weight / weight_sum)
                allocated[t] = amount
                allocated_sum += amount
        
        print(f"[固定权重兜底] {allocated}，总和={sum(allocated.values())}元")
        return allocated

    def _decompose_merged_budget_pools(self, constraints: dict, query: dict = None) -> dict:
        """
        将合并预算池转换为估算的分项预算
        
        策略：
        1. 优先使用中位数权重（基于数据库统计，数据驱动）
        2. 无数据时降级到固定权重
        3. 生成 _estimated_xxx_budget 软约束（用于DFS搜索指导）
        4. 保留原始 merged_budget_pool（用于最终验证）
        
        Args:
            constraints: 约束字典
            query: 查询对象（可选）
        
        Returns:
            更新后的约束字典
        """
        if not constraints.get('merged_budget_pool'):
            return constraints
        
        if not query:
            print("[预算分解] 缺少query参数，跳过预算池分解")
            return constraints
        
        print(f"\n{'='*60}")
        print(f"[预算池预处理] 开始处理{len(constraints['merged_budget_pool'])}个合并预算池")
        print(f"{'='*60}")
        
        # Keep each pool's independent prior for overlapping pools in E_rule.
        per_pool_estimates = []
        for idx, pool in enumerate(constraints['merged_budget_pool']):
            types = pool.get('types', [])
            total = pool.get('total', 0)
            description = pool.get('description', '')
            
            if not types or total <= 0:
                print(f"[预算池{idx+1}] ⚠️ 跳过无效pool: types={types}, total={total}")
                continue
            
            print(f"\n[预算池{idx+1}] 描述='{description}'，总预算={total}元，类型={types}")
            
            # 🔧 使用中位数权重分配（数据驱动 + 零延迟）
            print(f"[预算池{idx+1}] 使用中位数权重分配（数据驱动）...")
            
            # 临时存储约束，供_decompose_by_median_weights访问
            self._current_constraints = constraints
            
            try:
                allocated = self._decompose_by_median_weights(pool, query)
            finally:
                delattr(self, '_current_constraints')
            per_pool_estimates.append(dict(allocated))
            
            
            # 🔧 生成估算预算键
            for budget_type, amount in allocated.items():
                estimated_key = f'_estimated_{budget_type}_budget'
                actual_key = f'{budget_type}_budget'
                
                # 只在精确预算不存在时添加估算值
                if constraints.get(actual_key) is None:
                    constraints[estimated_key] = min(constraints.get(estimated_key, amount), amount)
                    print(f"[预算池{idx+1}] → {budget_type}: {amount}元 (新增估算约束)")
                else:
                    print(f"[预算池{idx+1}] → {budget_type}: 已有精确预算{constraints[actual_key]}元，跳过估算")
        
        constraints['_per_pool_estimates'] = per_pool_estimates
        print(f"\n{'='*60}")
        print(f"[预算池预处理] 完成，共处理{len(constraints['merged_budget_pool'])}个池")
        print(f"{'='*60}\n")
        
        return constraints
