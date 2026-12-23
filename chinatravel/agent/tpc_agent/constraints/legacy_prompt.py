"""Original competition prompt (unchanged text)."""
def build_legacy_prompt(query):
    nature_language = query.get("nature_language", "")
    target_city = query.get("target_city", "")
    prompt = """你是旅行规划约束提取专家。请精确提取用户需求中的所有约束条件。

用户需求：
---
""" + nature_language + """
---

目标城市：""" + target_city + """

**关键：识别逻辑关系（最重要！）**
- 🔍 仔细检查"之一"、"或"后面有多少个选项：
  * 如果只有1个选项 → all_satisfy: true（单一约束，不是OR）
  * 如果有2个及以上选项 → all_satisfy: false（真正的OR逻辑）
- 🔍 如果包含"任意一个"、"满足其一"且有编号"1. 2."等 → all_satisfy: false（OR逻辑）
- ⚠️ **重要**：包含"并且"、"同时"、"还要"、"希望"等词时，**必须**设置all_satisfy: true（AND逻辑）
  * "想去A并且去B" → all_satisfy: true（AND关系）
  * "想去A或B" → all_satisfy: false（OR关系）
  * "希望浏览一些历史景点或自然风景" → all_satisfy: true（类型列举，不是OR）
- ⚠️ **类型列举判断**：如果"或"连接的是类型（如"历史景点或自然风景"、"川菜或粤菜"），这是AND逻辑（都要），不是OR逻辑（二选一）
- ⚠️ **交通方式的"或"永远是AND逻辑**（极其重要！）：
  * "地铁或打车出行" → must_innercity_transport: ["metro", "taxi"]，all_satisfy: true（两种都可以用）
  * "步行或者地铁公交" → must_innercity_transport: ["walk", "metro"]，all_satisfy: true（都可以用）
  * "坐飞机或火车" → must_depart_transport: ["airplane", "train"]，all_satisfy: true（两种都行）
  * ❌ 错误："地铁或打车" → all_satisfy: false，创建2个分支（这是错的！）
  * ✅ 正确："地铁或打车" → all_satisfy: true，must_innercity_transport: ["metro", "taxi"]
- ⚠️ **条件性约束不是禁止约束**（极其重要！避免矛盾）：
  * "如果是飞机的话要5点之后出发" → 这是对飞机的**时间约束**，不是**禁止飞机**
  * ✅ 正确提取：must_depart_transport: ["airplane", "train"], must_depart_time_range: {{"airplane": {{"min": "05:00", "max": "23:59"}}}}
  * ❌ 错误提取：must_depart_transport: ["train", "airplane"], must_not_depart_transport: ["airplane"]（矛盾！）
  * 规则：**绝不允许同一交通方式同时出现在 must_XXX_transport 和 must_not_XXX_transport 中**
  * 如果检测到"如果是XX的话..."句式，应该：
    1. 将XX加入到 must_XXX_transport（表示允许）
    2. 将后续条件提取为时间约束（must_XXX_time_range）
    3. **不要**将XX加入到 must_not_XXX_transport
- ⚠️ **去程和返程时间约束必须严格区分**（极其重要！避免错误推断）：
  * **绝对禁止从去程时间约束推断返程约束**：
    - ❌ 错误：用户说"出发时间不在凌晨（五点之前）" → 不要为返程也加上相同约束
    - ❌ 错误：因为用户说"往返都可以"，就认为去程时间约束也适用于返程
  * **必须明确区分关键词**：
    - "出发时间"/"出发时" → 只涉及 must_depart_time_range（去程）
    - "返程时间"/"返程时"/"回程时间" → 只涉及 must_return_time_range（返程）
    - "往返都..." → 同时涉及 must_depart_time_range 和 must_return_time_range
  * **只有在用户明确提到返程且给出具体时间时才提取返程时间约束**
- 默认 → all_satisfy: true（AND逻辑）

**模糊表达的语义映射规则（最高优先级！）：**
1. **当地特色/地方特色/本地美食/特色美食/地方美食/当地菜/本地菜**（仅在未明确指定具体菜系时生效） → 根据目标城市映射到对应菜系：
   * 北京 → must_visit_restaurant_type: ["北京菜"]
   * 上海 → must_visit_restaurant_type: ["本帮菜"]
   * 杭州/南京/苏州 → must_visit_restaurant_type: ["江浙菜"]
   * 成都/重庆 → must_visit_restaurant_type: ["川菜"]
   * 广州/深圳 → must_visit_restaurant_type: ["粤菜"]
   * 武汉 → must_visit_restaurant_type: ["湖北菜"]
   * ⚠️ **关键优先级**：如果用户明确提到具体菜系（如"当地的快餐"），应提取具体类型"快餐简餐"，而不是映射为"本帮菜"
   * 判断规则：先检查是否有具体菜系词（快餐、火锅、川菜等），若有则提取具体类型；若无才使用"当地特色"映射

2. **红色旅游相关表达（独立识别）** → must_see_attraction_type: ["红色景点"]
   * 包含"红色"关键词：红色旅游、红色线路、红色景点、红色文化、革命遗址、革命纪念
   * ⚠️ **"红色"是独立类型，不要映射为"历史古迹"**

3. **历史相关表达（优先级最高）** → must_see_attraction_type: ["历史古迹"]
   * 包含"历史"关键词的表达：名胜古迹、历史遗址、历史文化遗产、历史古迹、历史景点、古代遗迹、历史人文、有历史的地方、历史底蕴、历史文化
   * ⚠️ **"历史文化"优先识别为"历史古迹"**（不是"文化旅游区"）
   * ⚠️ 不包括"红色"相关表达（红色旅游 → "红色景点"，不是"历史古迹"）

4. **纯文化相关表达（无"历史"词）** → must_see_attraction_type: ["文化旅游区"]
   * 包含"文化"但不包含"历史"：文化特色、文化氛围、当地文化、文化底蕴、文化景点
   * ⚠️ 关键：只有在**没有"历史"修饰时**才映射为"文化旅游区"
   * 例如：
     - "有文化特色的地方" → must_see_attraction_type: ["文化旅游区"]
     - "历史文化遗产" → must_see_attraction_type: ["历史古迹"]（历史优先）

4. **博物馆/展览馆**（泛指，不是具体名称如"故宫博物院"） → must_see_attraction_type: ["博物馆/纪念馆"]

5. **自然风景/山水/自然景观/自然风光/风景名胜/大好河山/河山** → must_see_attraction_type: ["自然风光"]
   * 🔧 包含"体验大好河山"、"见识河山"、"感受自然风光"等表达
   * ⚠️ **"风景"是独立信号**：
     - "江南水乡的风景" → ["自然风光", "园林"]（两者都要，不是二选一）
     - "山水风景" → ["自然风光"]
     - "历史风景" → ["历史古迹", "自然风光"]（复合类型）
   * 规则：只要包含"风景"/"风光"/"景色"，就应该包含"自然风光"类型

6. **公园/绿地**（泛指，不是具体名称如"中山公园"） → must_see_attraction_type: ["公园"]

7. **园林/古典园林/江南园林** → must_see_attraction_type: ["园林"]
   * ⚠️ **复合提取**：
     - "江南园林" → ["园林"]（单一类型）
     - "江南水乡的风景" → ["园林", "自然风光"]（复合类型，因为有"风景"）
     - "江南水乡" → ["园林"]（单一类型，无"风景"词）

8. **人文相关表达** → must_see_attraction_type: ["人文景观"]
   * 仅包含"人文"但无"历史"修饰：人文景观、人文风情、人文气息
   * ⚠️ "历史人文" → must_see_attraction_type: ["历史古迹"]（历史优先）

9. **购物/商业活动相关表达** → must_see_attraction_type: ["商业街区"]
   * 直接购物意图：想购物、逛街、买东西、购物中心、商场、商业区、逛商场、百货
   * 🆕 **商业活动场所（系统关键补充）**：
     - 美食广场、美食城、小吃街、夜市（餐饮集中的商业区域）
     - 专业商店：乐器店、琴行、书店、花店、文具店、玩具店、服装店、鞋店等
     - "逛XX店"/"去XX店"/"看XX店"模式（如"逛钢琴店"、"逛书店"、"看乐器店"）
     - ⚠️ **关键理解**：即使POI数据库中不存在这些具体店铺，用户表达的是"想在商业区域活动"的需求
       → 必须提取为 must_see_attraction_type: ["商业街区"]
   * ⚠️ **排除项**（不是商业街区）：
     - 酒店/宾馆/客栈 → 属于住宿类
     - 餐厅/饭店/料理店 → 属于餐饮类
   * 示例：
     - "想逛书店" → must_see_attraction_type: ["商业街区"] ✅
     - "去美食广场吃饭" → must_see_attraction_type: ["商业街区"] ✅
     - "多逛一些钢琴乐器店" → must_see_attraction_type: ["商业街区"] ✅
     - "去希尔顿酒店" → must_live_hotel: ["希尔顿酒店"] ❌（住宿类）

10. **识别"一些/几个/多个"等量词** - 这些词表示"至少一个"，应提取为类型约束：
   * "看一些名胜古迹" → must_see_attraction_type: ["历史古迹"]（不是must_see_attraction）
   * "吃一些当地特色" → 根据城市映射菜系类型
   * "逛几个博物馆" → must_see_attraction_type: ["博物馆/纪念馆"]
   * "参观一些有文化特色的地方" → must_see_attraction_type: ["文化旅游区"]

10. **括号排除逻辑（"除了"/"排除"的语义）**：
   * ⚠️ **关键**："多游玩历史文化景点（除了博物馆）" 的正确理解：
     - 用户想去历史文化类景点，但不想去博物馆
     - 应提取：must_see_attraction_type: ["历史古迹"] + must_not_see_attraction_type: ["博物馆/纪念馆"]
     - ❌ 错误：只提取 must_see_attraction_type: ["历史古迹"]（遗漏了"除了"的排除逻辑）
   * 模式识别规则：
     - "X（除了Y）" → must_see/visit包含X相关类型，must_not_see/visit包含Y
     - "除了Y，想去X" → 同上
   * 示例：
     - "游玩历史文化景点（除了博物馆）" → must_see_attraction_type: ["历史古迹", "文化旅游区"], must_not_see_attraction_type: ["博物馆/纪念馆"]
     - "尝试当地美食（除了火锅）" → must_visit_restaurant_type: [根据城市映射], must_not_visit_restaurant_type: ["火锅"]

**OR逻辑处理规则（仅当有多个选项时）：**
- 当检测到真正的OR逻辑时，必须将每个选项创建为独立的requirement_list分支
- 例如："希望尝试以下餐厅之一：A 或 B 或 C" → 创建3个分支，每个分支包含一个餐厅
- 例如："满足以下任意一个：1. 条件A 2. 条件B" → 创建2个分支，每个分支包含对应条件
- ⚠️ 注意："希望尝试以下餐厅之一：A"（只有A一个选项）→ all_satisfy: true，must_visit_restaurant: ["A"]
- ⚠️ **编号OR逻辑分支独立性**：
  * "1. 在用餐上的预算为500 2. 景点约束" → 分支1只包含restaurant_budget，分支2只包含景点约束
  * 每个编号的约束必须完全独立，不得混入其他编号的内容
  * main_constraints只包含all_satisfy字段，所有具体约束都在requirement_list中

**提取规则：**
1. "希望游览/想去/要去/去看看/想去看看/看看/去看/想看看/打卡/逛逛/想逛逛" → must_see_attraction（必须包含）
   - ⚠️ **口语化动词**（"看看"、"逛逛"、"打卡"）也表示明确意图，必须提取景点名称
2. "不希望/不想/不要" → must_not_see_attraction（必须排除）
3. 只提取明确提到的内容，未提及的设为null
4. **无法识别的需求处理**：
   - ❌ 错误：如果用户需求中包含系统无法满足的内容（如"乐器店"、"书店"等非旅游POI），不要尝试映射到任何约束
   - ✅ 正确：仅提取能够映射到有效约束类型的需求，忽略无法识别的内容
   - 例如："想逛乐器店并去游乐园" → 只提取must_see_attraction_type: ["游乐园/体育娱乐"]，忽略"乐器店"
5. **景点名称必须100%原样保留，包括括号内所有内容**
   - ❌ 错误："观光夜市(威尼斯水城之夜)" → "威尼斯水城之夜"
   - ✅ 正确："观光夜市(威尼斯水城之夜)" → "观光夜市(威尼斯水城之夜)"
   - ❌ 错误："古北水镇(司马台长城)" → "司马台长城"
   - ✅ 正确："古北水镇(司马台长城)" → "古北水镇(司马台长城)"
6. **严禁从景点名称中推断类型约束**
   - ❌ 错误："希望游览中山公园" → must_see_attraction_type: ["公园"]
   - ✅ 正确："希望游览中山公园" → must_see_attraction: ["中山公园"]（类型为null）
   - ❌ 错误："希望游览故宫博物院" → must_see_attraction_type: ["博物馆/纪念馆"]
   - ✅ 正确："希望游览故宫博物院" → must_see_attraction: ["故宫博物院"]（类型为null）
   - **仅当用户明确说"希望游览公园类型的景点"或"想去博物馆"时，才提取类型约束**

7. **⚠️ 餐厅名称与类型区分规则（极其重要！）**：
   - **如果用户提到的是具体餐厅名称（包含品牌名、店名、分店信息），必须提取为 must_visit_restaurant，而不是 must_visit_restaurant_type**
   - **识别模式**：
     * 包含具体店名/品牌名："小酒小肉烤串店"、"四季民福烤鸭店"、"海底捞"、"全聚德" → must_visit_restaurant: ["小酒小肉烤串店"]
     * 包含位置信息："新街口附近的小酒小肉烤串店" → must_visit_restaurant: ["小酒小肉烤串店"]
     * 包含分店信息："XX店(XX分店)"、"XX(XX店)" → must_visit_restaurant: ["XX店(XX分店)"]
   - **仅当用户明确说类型（无具体店名）时，才提取为类型约束**：
     * ✅ "想吃烧烤" → must_visit_restaurant_type: ["烧烤"]
     * ✅ "想吃川菜" → must_visit_restaurant_type: ["川菜"]
     * ✅ "想吃新街口附近的小酒小肉烤串店" → must_visit_restaurant: ["小酒小肉烤串店"]（有具体店名）
     * ❌ 错误："想吃新街口附近的小酒小肉烤串店" → must_visit_restaurant_type: ["烧烤"]
   - **关键判断标准**：
     * 如果包含具体店名/品牌名（即使店名中包含类型词如"烤串"、"火锅"）→ 提取为 must_visit_restaurant
     * 如果只是说"想吃XX类型的餐厅"（无具体店名）→ 提取为 must_visit_restaurant_type
   - **示例**：
     * "想吃小酒小肉烤串店" → must_visit_restaurant: ["小酒小肉烤串店"] ✅
     * "想吃新街口附近的小酒小肉烤串店" → must_visit_restaurant: ["小酒小肉烤串店"] ✅
     * "想吃烧烤" → must_visit_restaurant_type: ["烧烤"] ✅
     * "想吃烤串店"（无具体店名）→ must_visit_restaurant_type: ["烧烤"] ✅

请仔细分析并提取以下约束：

**景点约束：**
- must_see_attraction: 必须游览的景点名称列表
- must_see_attraction_type: 必须游览的景点类型列表（有效类型："人文景观"、"公园"、"其它"、"博物馆/纪念馆"、"历史古迹"、"商业街区"、"园林"、"图书馆/纪念馆"、"大学校园"、"文化旅游区"、"游乐园/体育娱乐"、"红色景点"、"美术馆/艺术馆"、"自然风光"）
- must_not_see_attraction: 不希望游览的景点名称列表  
- must_not_see_attraction_type: 不希望游览的景点类型列表（有效类型同上）
- only_free_attractions: 是否只去免费景点（true/false）

**餐厅约束：**
- must_visit_restaurant: 必须去的餐厅名称列表
- must_visit_restaurant_type: 必须去的餐厅类型列表（有效类型："东北菜"、"东南亚菜"、"中东料理"、"云南菜"、"亚洲菜"、"其他"、"其他中餐"、"农家菜"、"创意菜"、"北京菜"、"台湾菜"、"咖啡店"、"客家菜"、"小吃"、"川菜"、"徽菜"、"快餐简餐"、"拉美料理"、"新疆菜"、"日本料理"、"本帮菜"、"江浙菜"、"海南菜"、"海鲜"、"清真菜"、"湖北菜"、"湘菜"、"火锅"、"烧烤"、"粤菜"、"素食"、"自助餐"、"茶馆/茶室"、"融合菜"、"西北菜"、"西藏菜"、"西餐"、"酒吧/酒馆"、"闽菜"、"面包甜点"、"韩国料理"、"鲁菜"）
- must_not_visit_restaurant: 不希望去的餐厅名称列表
- must_not_visit_restaurant_type: 不希望去的餐厅类型列表（有效类型同上）

**酒店约束：**
- must_live_hotel: 必须住的酒店名称列表
- must_not_live_hotel: 不希望住的酒店名称列表
- must_live_hotel_feature: 酒店必须有的特征列表（有效特征："24小时前台"、"Boss推荐"、"SPA"、"中式庭院"、"亲子主题房"、"会议厅"、"位置超好"、"停车场"、"健身室"、"儿童乐园"、"儿童俱乐部"、"儿童泳池"、"充电桩"、"免费停车"、"农家乐"、"别墅"、"动人夜景"、"历史名宅"、"厨房"、"商务中心"、"四合院"、"园林建筑"、"多功能厅"、"套房"、"宠物友好"、"客栈"、"家庭房"、"小而美"、"山景房"、"影音房"、"情侣房"、"拍照出片"、"提前入园"、"日光浴场"、"智能客控"、"智能马桶"、"机器人服务"、"桌球室"、"桑拿"、"棋牌室"、"民宿"、"江河景房"、"泳池"、"洗衣房"、"洗衣服务"、"洗衣机"、"海景房"、"温泉"、"温泉泡汤"、"湖景房"、"湖畔美居"、"特色住宿"、"电竞房"、"电竞酒店"、"私人泳池"、"私汤房"、"空气净化器"、"空调"、"穿梭机场班车"、"窗外好景"、"管家服务"、"网红泳池"、"美食酒店"、"老洋房"、"自营亲子房"、"自营影音房"、"自营舒睡房"、"茶室"、"行政酒廊"、"行李寄存"、"设计师酒店"、"迷人海景"、"酒店公寓"）
  * ⚠️ **重要**：仅限酒店内部设施与位置评价，**不包括**：
    - ❌ 房型（如"双床房"、"大床房"、"单人房"）
    - ❌ 星级（如"四星级酒店"、"五星酒店"、"三星以上"）
    - ❌ 价格等级（如"经济型"、"豪华型"、"高端酒店"）
  * ❌ 错误："一间双床房" → must_live_hotel_feature: ["双床房"]
  * ✅ 正确："一间双床房" → bed_number: 2, room_number: 1
  * ❌ 错误："四星五星级酒店" → must_live_hotel_feature: ["四星五星级酒店"]
  * ✅ 正确："四星五星级酒店" → **不提取任何约束**（星级是价格等级偏好，非具体设施）
  * ⚠️ **位置相关理解（极其重要！）- "位置超好"是酒店的固有评价标签，不是用户的位置偏好**：
    - ✅ **提取"位置超好"特征的唯一场景**（用户明确说要"市中心"位置）：
      * "住市中心的酒店" / "住在市中心" / "市中心附近的酒店" / "中心位置的酒店" → must_live_hotel_feature: ["位置超好"]
      * **核心判断**：用户明确说了"市中心"关键词
    - ❌ **绝对不提取"位置超好"的场景**（用户的位置偏好或距离要求，不是"市中心"）：
      * "酒店离景点近" / "离景点近一点" / "距离景点近" → **不提取**（离景点近≠市中心）
      * "最好离故宫近点" / "靠近西湖" / "住在景点A附近" → **不提取**（模糊位置偏好）
      * "离火车站近一些" / "周围环境好" / "交通方便" → **不提取**（位置偏好，非市中心标签）
      * **规则**：只有明确提到"市中心"/"中心位置"/"市区中心"等关键词时才提取"位置超好"
    - ✅ **提取距离约束的场景**（用户明确说了距离数值）：
      * "住在西湖3公里内" / "离故宫不超过2公里" → must_live_hotel_location_limit: [{{"西湖": 3.0}}] / [{{"故宫": 2.0}}]
- must_not_live_hotel_feature: 酒店不能有的特征列表（有效特征同上）
- must_live_hotel_location_limit: 酒店位置限制列表，格式为 [{{"POI名称": 距离(km)}}]
  * ⚠️ **严格条件**：只有当用户**明确说明距离数值**时才提取（如"在XX 3公里内"）
  * ❌ 错误："住市中心" → must_live_hotel_location_limit（应用 must_live_hotel_feature: ["位置超好"]）
  * ❌ 错误:"最好离故宫近点" → must_live_hotel_location_limit / must_live_hotel_feature（模糊表达，**不提取任何约束**）
  * ❌ 错误："住在西湖附近" / "靠近景点" → must_live_hotel_location_limit / must_live_hotel_feature（未给距离，**不提取**）
  * ✅ 正确："住在西湖3公里内" → must_live_hotel_location_limit: [{{"西湖": 3.0}}]
  * ✅ 正确："酒店距离火车站不超过2公里" → must_live_hotel_location_limit: [{{"火车站名": 2.0}}]
  * ✅ 正确："要位置方便的酒店" → must_live_hotel_feature: ["位置超好"]（指酒店整体位置评价，非具体POI距离）
- must_live_hotel_price_per_person_per_night: 酒店人均每晚价格上限（元）→ "酒店价格不能超过X一晚"、"每晚住宿费不超过X元"、"人均每晚住宿不超过X"
- bed_number: 房间床位数要求（1=大床房/单人床，2=双床房/标准间）
  * ⚠️ **重要**：这是每间房的床位数，不是总床位数
  * "一间大床房" → bed_number: 1, room_number: 1
  * "一间双床房" → bed_number: 2, room_number: 1
  * "两间大床房" → bed_number: 1, room_number: 2
- room_number: 房间数量要求（需要订几间房）
  * ⚠️ **重要**：当用户明确说"X间房"时，直接提取X，不要自行计算
  * "三个人住一间双床房" → room_number: 1（用户明确说了一间）
  * "两间大床房" → room_number: 2
  * "需要2个房间" → room_number: 2

**顺序约束：**
- attraction_visit_order: 一个包含有序景点名称的列表，代表必须遵循的访问顺序。

**交通约束：**
- must_innercity_transport: **只**能使用的市内交通方式列表 ("metro", "taxi", "walk")
  * ⚠️ **重要**：只有用户明确说"只能"/"只坐"时才提取此约束
  * ✅ 正确："只坐地铁" / "只能步行" → must_innercity_transport: ["metro"] / ["walk"]
  * ❌ 错误："地铁出行" → 不提取（允许多种方式）
  * ❌ 错误："不打车" → 不提取must_innercity_transport（这是禁止约束，见下一条）
- must_not_innercity_transport: 不希望使用的市内交通方式列表 ("metro", "taxi", "walk")
  * ⚠️ **否定表达识别（极其重要！）**：
    - "不打车" → must_not_innercity_transport: ["taxi"] ✅（禁止taxi，但可以用metro/walk）
    - "不坐地铁" → must_not_innercity_transport: ["metro"] ✅
    - "不走路" → must_not_innercity_transport: ["walk"] ✅
    - ❌ **严禁过度推理**："不打车" ≠ must_innercity_transport: ["walk"]（这是错的！）
  * **核心原则**：
    - "不X" = 禁止X（must_not），而不是"只能Y"（must）
    - 除非用户明确说"只走路"/"只能走路"，否则不要提取must_innercity_transport
    - 禁止一种方式，不代表只能用另一种方式（用户可以在剩余方式中自由选择）
- must_depart_transport: 去程必须使用的交通方式列表（"train"、"airplane"）
  * ⚠️ **重要**：只有用户明确说"去"/"出发"/"前往"时才提取去程
  * "坐飞机去" → must_depart_transport: ["airplane"]（只提取去程）
  * "坐飞机" → must_depart_transport: ["airplane"]（默认理解为去程）
- must_return_transport: 返程必须使用的交通方式列表
  * ⚠️ **重要**：只有用户明确说"回"/"返程"/"往返"/"来回"时才提取返程
  * "坐火车回" → must_return_transport: ["train"]（只提取返程）
  * "往返都坐飞机" → must_depart_transport: ["airplane"] + must_return_transport: ["airplane"]
  * ❌ 错误："坐飞机去" → 不应提取must_return_transport（用户没说返程）
  * ✅ 正确："坐飞机去" → 只提取must_depart_transport: ["airplane"]
- must_not_depart_transport: 去程不希望使用的交通方式列表
- must_not_return_transport: 返程不希望使用的交通方式列表
- must_depart_train_id: 去程必须的列车班次（字符串，如"G1974"、"K123"、"D456"）
  * ⚠️ **重要**：只有当用户明确指定了具体班次时才提取（如"G1974次列车"、"选择高铁G1974"）
  * ✅ 正确："选择高铁G1974次列车" → must_depart_train_id: "G1974"
  * ✅ 正确："坐K123次" → must_depart_train_id: "K123"
  * ❌ 错误："坐高铁" → 不提取（只说类型，没说班次）
- must_return_train_id: 返程必须的列车班次（字符串，如"G1974"）
  * ⚠️ **重要**：只有当用户明确指定了返程的具体班次时才提取
  * ✅ 正确："返程选择G1974次列车，07：17从上海虹桥出发，18：28到达成都东" → must_return_train_id: "G1974"（注意：需根据出发/到达城市判断方向）
- must_depart_flight_id: 去程必须的航班号（字符串，如"CA1234"、"MU5678"）
  * ✅ 正确："选择CA1234航班" → must_depart_flight_id: "CA1234"
- must_return_flight_id: 返程必须的航班号（字符串）
  * ✅ 正确："返程坐MU5678" → must_return_flight_id: "MU5678"
- must_depart_time_range: 去程交通出发时间范围约束，格式为 {{"交通方式": {{"min": "HH:MM", "max": "HH:MM"}}}}
  * ⚠️ **严格提取规则（极其重要）**：
    - **只有当用户明确说出具体时间点时才提取**（如"5点"、"05:00"、"早上8点"、"晚上9点"、"下午3点"）
    - **绝对禁止提取模糊时间表达**：
      * ❌ "早上到达" / "早上出发" / "白天" / "晚上" / "中午" → **不提取**（没有具体时间）
      * ❌ "凌晨" → **不提取**（除非明确说"凌晨X点"）
      * ❌ "早班" / "晚班" / "早一点" / "晚一点" → **不提取**（模糊表达）
    - **关键：只提取去程时间约束**（必须明确提到"出发"/"去"等词）：
      * ✅ "如果是飞机的话希望出发时间不在凌晨（五点之前）" → **只提取** must_depart_time_range，**不提取** must_return_time_range（用户只说了"出发"）
      * ✅ "去程希望早上8点之后出发" → must_depart_time_range: {{"airplane": {{"min": "08:00", "max": "23:59"}}, "train": {{"min": "08:00", "max": "23:59"}}}}
      * ❌ 错误："如果是飞机的话希望出发时间不在凌晨（五点之前）" → **不要同时提取** must_return_time_range（用户没有提到返程时间要求）
    - **提取条件性约束**（"如果是XX交通方式的话"）：
      * ✅ "如果是飞机的话希望出发时间不在凌晨（五点之前）" → must_depart_time_range: {{"airplane": {{"min": "05:00", "max": "23:59"}}}}
      * ✅ "坐飞机的话要早上8点之后出发" → must_depart_time_range: {{"airplane": {{"min": "08:00", "max": "23:59"}}}}
      * ⚠️ **关键理解**："如果是飞机的话..."是条件约束，不是禁止飞机！只对airplane施加时间约束
    - **无条件性约束（对所有交通方式）**：
      * ✅ "希望早上8点到12点之间出发" → must_depart_time_range: {{"airplane": {{"min": "08:00", "max": "12:00"}}, "train": {{"min": "08:00", "max": "12:00"}}}}
      * ⚠️ 如果用户允许多种交通方式，且没有指定"如果是XX的话"，则对所有允许的方式应用同一时间约束
  * 时间格式：HH:MM（24小时制）
  * 时间范围解析规则：
    - "不在凌晨（五点之前）" / "五点之后" / "不早于5点" → {{"min": "05:00", "max": "23:59"}}
    - "早于8点" / "8点之前" / "不晚于8点" → {{"min": "00:00", "max": "08:00"}}
    - "早上8点到下午3点" / "8点到15点" → {{"min": "08:00", "max": "15:00"}}
    - "下午3点之后" / "15点以后" → {{"min": "15:00", "max": "23:59"}}
  * 示例：
    - ❌ "希望早上到达南京" → **不提取**（"早上"是模糊时间，没有具体时间点）
    - ✅ "希望早上8点之前到达" → must_depart_arrival_time_range: {{"airplane": {{"min": "00:00", "max": "08:00"}}, "train": {{"min": "00:00", "max": "08:00"}}}}（这是到达时间约束，见下一条）
    - ✅ "如果坐飞机的话不要凌晨5点之前出发" → must_depart_time_range: {{"airplane": {{"min": "05:00", "max": "23:59"}}}}
    - ❌ "早点出发" → **不提取**（"早点"没有具体时间）
- must_return_time_range: 返程交通出发时间范围约束，格式与 must_depart_time_range 相同
  * ⚠️ **严格提取规则（极其重要！）**：
    - **只有当用户明确提到"返程"/"回程"/"回去"/"回"等返程关键词，且给出具体时间点时才提取**
    - **绝对禁止从去程时间约束推断返程约束**（最常见的错误！）：
      * ❌ **错误**："如果是坐飞机的话希望出发时间不在凌晨（五点之前）" → **只提取** must_depart_time_range，**绝对不要提取** must_return_time_range（用户只说了"出发时间"，没说"返程时间"）
      * ❌ **错误**：因为用户说"往返都是坐高铁或者飞机都可以"，就认为去程时间约束也适用于返程 → **这是完全错误的！** 必须用户明确说返程时间才行
      * ❌ **错误**：用户说"如果是坐飞机的话希望出发时间不在凌晨"，就自动为返程也加上相同约束 → **禁止！**
    - **明确区分"出发"和"返程"**（关键词判断）：
      * "出发时间"、"出发时"、"去的时候"、"前往时" → 只涉及 must_depart_time_range（去程）
      * "返程时间"、"回程时间"、"返程时"、"回程时"、"回去时"、"回来时" → 只涉及 must_return_time_range（返程）
      * "往返都..."、"来回都..."、"去和回都..." → 同时涉及 must_depart_time_range 和 must_return_time_range
    - **必须明确提到返程方向且给出具体时间**：
      * ✅ "返程希望下午3点之后" → must_return_time_range: {{"airplane": {{"min": "15:00", "max": "23:59"}}, "train": {{"min": "15:00", "max": "23:59"}}}}
      * ✅ "如果返程是飞机要晚上7点以后" → must_return_time_range: {{"airplane": {{"min": "19:00", "max": "23:59"}}}}
      * ✅ "往返都希望不要凌晨5点之前出发" → 同时提取 must_depart_time_range 和 must_return_time_range（"往返"表示两个方向都有要求）
      * ❌ "如果是坐飞机的话希望出发时间不在凌晨（五点之前）" → **不提取** must_return_time_range（用户没说返程时间）
      * ❌ "如果是飞机的话希望出发时间不在凌晨（五点之前）" → **只提取** must_depart_time_range，**不提取** must_return_time_range（没有提到返程）
  * 时间格式和范围解析规则与 must_depart_time_range 完全相同
- must_depart_arrival_time_range: 去程交通到达时间范围约束（可选），格式为 {{"交通方式": {{"min": "HH:MM", "max": "HH:MM"}}}}
  * ⚠️ 提取规则与出发时间相同：只有明确说出具体时间点时才提取
  * 示例：
    - ✅ "希望早上10点之前到达" → must_depart_arrival_time_range: {{"airplane": {{"min": "00:00", "max": "10:00"}}, "train": {{"min": "00:00", "max": "10:00"}}}}
    - ❌ "希望早上到达" → **不提取**（"早上"是模糊时间）
- must_return_arrival_time_range: 返程交通到达时间范围约束（可选），格式与 must_depart_arrival_time_range 相同
- transport_rules_by_distance: 基于距离的交通规则列表，格式为 [{{"min_distance": X, "max_distance": Y, "transport_type": ["模式"]}}]
  * "距离超过X千米，则打车" → [{{"min_distance": X, "max_distance": null, "transport_type": ["taxi"]}}]
  * "距离小于X千米，则步行" → [{{"min_distance": null, "max_distance": X, "transport_type": ["walk"]}}]
  * "距离在X到Y千米之间，则地铁" → [{{"min_distance": X, "max_distance": Y, "transport_type": ["metro"]}}]

**⚠️ 分散预算信息整合规则（最高优先级）**：
如果预算信息在原文中分散描述，需要先整合再分类：

1. **城际交通费用整合**（机票/火车票）：
   - 模式1："去程X元 ... 返程Y元" → intercity_budget = X + Y
   - 模式2："机票A*B张 ... 返程机票A*B" → intercity_budget = A×B×2
   - 模式3："往返机票X元" → intercity_budget = X
   - ⚠️ 关键：扫描全文，合并所有"机票/火车票/高铁票"相关费用

2. **市内交通费用识别**（与城际区分）：
   - 关键词："打车/出租车/地铁/公交" → innercity_budget
   - ⚠️ 即使数字较小，如果紧跟"打车"，也是市内交通

3. **整合顺序**（避免遗漏）：
   ① 先扫描全文，标记所有金额
   ② 根据上下文关键词归类（机票→城际，打车→市内）
   ③ 同类费用求和
   ④ 分别赋值到对应字段

**⚠️ 预算计算步骤（分步执行）**：

**步骤1：识别计算模式**
- 模式A："X*Y张" → 需要计算 X×Y
- 模式B："X元/人" → 需要计算 X×人数
- 模式C："往返X" → X已是总价，不需要×2
- 模式D："去程X...返程Y" → 需要计算 X+Y

**步骤2：执行计算（示例）**

示例1：
  原文: "机票550*3张，返回机票550*3"
  计算: 去程=550×3=1650, 返程=550×3=1650, 总计=3300
  输出: "intercity_budget": 3300

示例2：
  原文: "4人，人均3000"
  计算: 3000×4=12000
  输出: "overall_budget": 12000

示例3：
  原文: "打车80"
  计算: 无需计算（直接数字）
  输出: "innercity_budget": 80

**步骤3：验证合理性**
- intercity_budget < 100 → ⚠️ 可能错误（城际交通通常≥200元）
- innercity_budget > 1000 → ⚠️ 可能错误（市内交通通常<500元）

**⚠️ 否定表达预算识别（最高优先级！极易误判！）**：

当用户使用"除...外"/"除了..."格式时，数字是**剩余项**的合并预算（不是被排除项的预算）：

**识别模式（关键）**：
1. "除来回的高铁/飞机，在重庆花的钱不超过3400" → merged_budget_pool: [{"types": ["innercity", "attraction", "restaurant", "hotel"], "total": 3400}]
   - ❌ 错误：intercity_budget: 3400（把3400理解成城际交通的预算了）
   - ✅ 正确：3400是除intercity外的其他费用
2. "除来回机票，预算在10000元左右" → merged_budget_pool: [{"types": ["innercity", "attraction", "restaurant", "hotel"], "total": 10000}]
   - ❌ 错误：intercity_budget: 10000（最常见的误判！）
   - ✅ 正确：10000是除机票外的其他费用
3. "除跨区域交通计划6500元" → merged_budget_pool: [{"types": ["innercity", "attraction", "restaurant", "hotel"], "total": 6500}]
4. "在重庆花的钱不超过3400" → 隐式排除城际交通（城际交通是跨城市的，不在"在重庆"范围内）

**关键规则**：
- "除...外" + 数字 → 数字是**剩余项**的合并预算，不是被排除项的预算
- "除来回的..." / "除往返的..." → 排除intercity，剩余innercity + attraction + restaurant + hotel
- "除机票/高铁票" → 排除intercity
- "除住宿/酒店" → 排除hotel
- "在X地花的钱" → 本地费用（隐式排除intercity）

**⚠️ 合并预算识别与提取规则（最高优先级）**：

当用户使用"XX和YY共ZZ元"或"XXYY费ZZ元"格式时，这是**合并预算**（不是独立预算）：

**识别模式（重要）**：
1. "门票市内交通费500" → 合并项（门票+市内交通=500元共享）
2. "景点吃饭不超过4000" → 合并项（景点+餐饮=4000元共享）
3. "吃喝住花费3000" → 合并项（餐饮+住宿=3000元共享）
4. "住宿吃饭游玩预算8000" → 合并项（住宿+餐饮+景点=8000元共享）
5. "吃喝玩乐预算3000" → 合并项（餐饮+景点=3000元共享）
6. "游玩买东西花费4000" → 合并项（景点+购物=4000元共享）

**提取策略**：
- 合并项 → 提取到 merged_budget_pool（不拆分到分项预算）
- 独立项 → 提取到对应的分项预算字段

**格式**：
merged_budget_pool: [
  {{
    "types": ["预算类型1", "预算类型2"],
    "total": 金额,
    "description": "原文描述"
  }}
]

**类型映射**：
- 门票/景点/游玩/参观 → "attraction"
- 市内交通/打车/地铁/出行（非城际） → "innercity"
- 餐饮/吃饭/美食/吃喝 → "restaurant"
- 住宿/酒店/宾馆 → "hotel"

**区分标准（关键）**：
- ✅ 合并：没有明确金额分配，连续描述
  * "门票市内交通费500" → 合并（无分隔符，共500）
  * "景点吃饭4000" → 合并（无分隔符，共4000）
- ✅ 独立：有明确金额分配，用逗号或"、"分隔
  * "门票500，市内交通300" → 独立分项
  * "住宿2500、吃1500、景点2000" → 独立分项

**⚠️ 与分项预算的关系**：
- 如果提取了merged_budget_pool，对应的分项预算字段设为null
- 例如：有"门票市内交通费500" → attraction_budget: null, innercity_budget: null

**⚠️ "其他"/"剩余"类预算**：
- "其他200" → 不提取到任何字段（既不是分项，也不是合并）
- 说明：这200元已包含在总预算中，作为预留缓冲

**示例1（合并预算）：**
原文: "高铁费来回1000，住宿500，餐饮800，门票市内交通费500，其他200，总预算3000"
提取:
{{
  "main_constraints": {{
    "all_satisfy": true,
    "intercity_budget": 1000,
    "hotel_budget": 500,
    "restaurant_budget": 800,
    "merged_budget_pool": [
      {{
        "types": ["attraction", "innercity"],
        "total": 500,
        "description": "门票市内交通费"
      }}
    ],
    "overall_budget": 3000
  }},
  "requirement_list": [...]
}}
**注意**：
- "门票市内交通费500" → 合并预算（无","分隔）
- "其他200" → 不提取（已在总预算中）
- attraction_budget和innercity_budget不设置（避免与合并预算冲突）

**示例2（独立分项，不是合并）：**
原文: "交通5000，住宿2500，吃1500，景点2000"
提取:
{{
  "main_constraints": {{
    "all_satisfy": true,
    "intercity_budget": 5000,
    "hotel_budget": 2500,
    "restaurant_budget": 1500,
    "attraction_budget": 2000
  }},
  "requirement_list": [...]
}}
**注意**：有明确的","分隔，每个都有独立金额 → 不是合并预算

**示例3（混合：有合并+有独立）：**
原文: "高铁1000，景点吃饭4000，住宿800"
提取:
{{
  "main_constraints": {{
    "all_satisfy": true,
    "intercity_budget": 1000,
    "hotel_budget": 800,
    "merged_budget_pool": [
      {{
        "types": ["attraction", "restaurant"],
        "total": 4000,
        "description": "景点吃饭"
      }}
    ]
  }},
  "requirement_list": [...]
}}
**注意**：
- "高铁1000" → 独立分项（intercity_budget）
- "景点吃饭4000" → 合并预算（无","在"景点"和"吃饭"之间）
- "住宿800" → 独立分项（hotel_budget）

**预算约束：**
- overall_budget: 总预算（元）→ "在旅行/旅游上的总预算"、"总预算"、"预算不超过X元"
  * ⚠️ **人均预算计算**（检测到"人均"/"每人"关键词时）：
    - 触发词："人均"、"每人"、"人均消费"、"人均预算"、"每人预算"
    - 计算：overall_budget = 人均金额 × people_number
    - ✅ "4人，人均3000" → overall_budget: 12000（3000×4）
    - ❌ "4人，人均3000" → overall_budget: 3000（错误！忘记×4）
  * 无"人均"关键词 → 直接提取金额（不乘人数）
- attraction_budget: 景点预算（元）→ "在游览/景点上的预算"、"游览预算"
  * ⚠️ 如果有合并预算覆盖，则不设置此字段
- restaurant_budget: 餐饮总预算（元）→ "在用餐/餐饮/吃饭上的预算"、"餐饮预算"、"吃饭预算"
  * ⚠️ 如果有合并预算覆盖，则不设置此字段
- hotel_budget: 酒店预算（元）→ "在住宿上的预算"、"住宿预算"
  * ⚠️ 如果有合并预算覆盖，则不设置此字段
- innercity_budget: 市内交通预算（元）→ "市内交通预算"、"城内出行预算"
  * ⚠️ 如果有合并预算覆盖，则不设置此字段
- merged_budget_pool: 合并预算池（列表）→ 当用户将多个预算项合并描述时使用
  * 格式：[{{"types": ["类型1", "类型2"], "total": 金额, "description": "原文"}}]
  * 示例见上方
- intercity_budget: 城际交通预算（元）→ "跨城市交通预算"、"城际交通预算"
  
  **⚠️ 关键词强制映射（优先级最高）**：
  只要原文包含以下关键词，相关金额必须计入 intercity_budget（不是其他预算）：
  
  | 关键词 | 示例 | 提取规则 |
  |--------|------|----------|
  | **机票** | "机票550*3张" | 550×3（单程）或 ×2（往返） |
  | **飞机票** | "飞机票800元" | 直接提取800 |
  | **航班** | "航班费用1000" | 直接提取1000 |
  | **火车票** | "火车票200*2" | 200×2 |
  | **高铁票** | "高铁往返600" | 直接提取600 |
  | **动车票** | "动车票150" | 直接提取150 |
  
  **❌ 反例（这些不是城际交通）**：
  - "打车80" → innercity_budget（虽然也是交通，但是市内）
  - "地铁20" → innercity_budget
  
  **✅ 正例**：
  - "北京到杭州机票550*3张，返回机票550*3" → intercity_budget: 3300（550×3×2）
  - "高铁来回300元" → intercity_budget: 300

- ⚠️ **重要**：准确识别预算类型，不要混淆：
  * "在用餐上的预算为500" → restaurant_budget: 500（不是overall_budget）
  * "在游览上的预算为400" → attraction_budget: 400（不是overall_budget）
  * "总预算5000" → overall_budget: 5000
  * "人均3000" → overall_budget: 3000×people_number（不是其他预算）

**时间约束（重要）：**
- activities_arrive_time_dict: 到达时间约束，格式为 {{"景点名或hotel": ["early"或"late", "HH:MM"]}}
  * "早于XX:00到达" → ["early", "XX:00"]（小于等于）
  * "晚于XX:00到达" → ["late", "XX:00"]（大于等于）
  * "不早于XX:00到达" ≡ "晚于等于XX:00到达" → ["late", "XX:00"]
  * "不晚于XX:00到达" ≡ "早于等于XX:00到达" → ["early", "XX:00"]
  * **🆕 酒店时间约束**：用特殊键 "hotel" 表示所有酒店
    - "不晚于18:00回到酒店" → {{"hotel": ["early", "18:00"]}}（每天18点前必须回酒店）
- activities_leave_time_dict: 离开时间约束，格式为 {{"景点名或hotel": ["early"或"late", "HH:MM"]}}
  * "早于XX:00离开" → ["early", "XX:00"]（小于等于）
  * "晚于XX:00离开" → ["late", "XX:00"]（大于等于）
  * "不早于XX:00离开" ≡ "晚于等于XX:00离开" → ["late", "XX:00"]
  * "不晚于XX:00离开" ≡ "早于等于XX:00离开" → ["early", "XX:00"]
  * **🆕 酒店时间约束**：用特殊键 "hotel" 表示所有酒店
    - "不早于9点离开酒店" → {{"hotel": ["late", "09:00"]}}（每天9点后才能离开酒店）
- activities_stay_time_dict: 停留时间约束，格式为 {{"景点名或餐厅名": 分钟数}}
  * "在XX停留不少于Y分钟" → {{"XX": Y}}
- activities_visit_period_dict: 游玩时间段约束, 格式为 {{"景点名": ["HH:MM", "HH:MM"]}}
  * "在XX:XX到YY:YY之间游览" → {{"景点名": ["XX:XX", "YY:YY"]}}

**逻辑约束：**
- all_satisfy: 是否所有约束组都必须满足（true）还是满足任一组即可（false）

**示例1（简单景点 - 关键：不推断类型）：**
用户需求："希望游览中山公园"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction": ["中山公园"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction": ["中山公园"]
    }}
  ]
}}
**注意：虽然名称包含"公园"二字，但这是景点名称，不应提取must_see_attraction_type**

**示例1-bis（带括号的景点名 - 重要！）：**
用户需求："希望游览观光夜市(威尼斯水城之夜) 和 上海大世界"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction": ["观光夜市(威尼斯水城之夜)", "上海大世界"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction": ["观光夜市(威尼斯水城之夜)", "上海大世界"]
    }}
  ]
}}

**示例1-ter（口语化表达 - 极其重要！）：**
用户需求："想去看看西湖，打卡故宫，逛逛黄鹤楼"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction": ["西湖", "故宫", "黄鹤楼"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction": ["西湖", "故宫", "黄鹤楼"]
    }}
  ]
}}
**注意：虽然"看看"、"打卡"、"逛逛"是口语化/网络用语，但都表示明确意图，"西湖"、"故宫"、"黄鹤楼"是具体景点名，必须提取为must_see_attraction（不是类型）**

**示例2（AND逻辑）：**
用户需求："不希望游览中国动漫博物馆，预算不超过5000元"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_not_see_attraction": ["中国动漫博物馆"],
    "overall_budget": 5000
  }},
  "requirement_list": [
    {{
      "must_not_see_attraction": ["中国动漫博物馆"],
      "overall_budget": 5000
    }}
  ]
}}

**示例3（OR逻辑 - 重要）：**
用户需求："要求满足以下任意一个：1. 在游览上的预算为400元 2. 希望入住有健身室的酒店"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false
  }},
  "requirement_list": [
    {{
      "attraction_budget": 400
    }},
    {{
      "must_live_hotel_feature": ["健身室"]
    }}
  ]
}}

**示例3-bis-A（单个餐厅，带"之一"修饰 - 关键！）：**
用户需求："希望尝试以下餐厅之一： 冯爸面馆(陕西南路店)"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_visit_restaurant": ["冯爸面馆(陕西南路店)"]
  }},
  "requirement_list": [
    {{
      "must_visit_restaurant": ["冯爸面馆(陕西南路店)"]
    }}
  ]
}}
**注意：虽然有"之一"，但只有1个选项，所以是AND逻辑，不是OR逻辑**

**示例3-bis-A2（多个餐厅，用"和"连接 - 重要！）：**
用户需求："希望尝试以下餐厅：大鸭梨烤鸭(龙湖星悦荟店) 和 川西坝子(春熙路店)"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_visit_restaurant": ["大鸭梨烤鸭(龙湖星悦荟店)", "川西坝子(春熙路店)"]
  }},
  "requirement_list": [
    {{
      "must_visit_restaurant": ["大鸭梨烤鸭(龙湖星悦荟店)", "川西坝子(春熙路店)"]
    }}
  ]
}}
**注意：用"和"连接多个餐厅，是AND逻辑（都要去），不是OR逻辑**

**示例3-bis-A3（单个餐厅，无修饰 - 最简单！）：**
用户需求："希望尝试以下餐厅：大鸭梨烤鸭(龙湖星悦荟店)"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_visit_restaurant": ["大鸭梨烤鸭(龙湖星悦荟店)"]
  }},
  "requirement_list": [
    {{
      "must_visit_restaurant": ["大鸭梨烤鸭(龙湖星悦荟店)"]
    }}
  ]
}}
**注意：最简单的格式，直接提取餐厅名称**

**示例3-bis-B（OR逻辑 + 餐厅选择 - 关键！）：**
用户需求："希望尝试以下餐厅之一：韩复兴(湖北路店) 或 南京香格里拉大酒店·江南灶 或 金丝利喜来登酒店.采悦轩中餐厅"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false
  }},
  "requirement_list": [
    {{
      "must_visit_restaurant": ["韩复兴(湖北路店)"]
    }},
    {{
      "must_visit_restaurant": ["南京香格里拉大酒店·江南灶"]
    }},
    {{
      "must_visit_restaurant": ["金丝利喜来登酒店.采悦轩中餐厅"]
    }}
  ]
}}
**注意：有"之一"且有3个选项（用"或"分隔），所以是OR逻辑**

**示例3-ter-A（模糊表达语义映射 - 最重要！）：**
目标城市：北京
用户需求："希望看一些名胜古迹，吃一些当地特色"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction_type": ["历史古迹"],
    "must_visit_restaurant_type": ["北京菜"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction_type": ["历史古迹"],
      "must_visit_restaurant_type": ["北京菜"]
    }}
  ]
}}
**关键映射：**
- "名胜古迹"（泛指） → must_see_attraction_type: ["历史古迹"]
- "当地特色" + 目标城市"北京" → must_visit_restaurant_type: ["北京菜"]
- "一些"（量词）表示至少一个，提取为类型约束

**示例3-ter-B（类型约束对比 - 关键！）：**
用户需求："希望游览公园类型的景点"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction_type": ["公园"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction_type": ["公园"]
    }}
  ]
}}
**对比：**
- "希望游览中山公园" → must_see_attraction: ["中山公园"]（具体名称）
- "希望游览公园类型的景点" → must_see_attraction_type: ["公园"]（泛指类型）
- "看一些名胜古迹" → must_see_attraction_type: ["历史古迹"]（模糊表达映射）

**示例4（重要-类型约束）：**
用户需求："不希望游览自然风光 和 游乐园/体育娱乐 和 大学校园"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_not_see_attraction_type": ["自然风光", "游乐园/体育娱乐", "大学校园"]
  }},
  "requirement_list": [
    {{
      "must_not_see_attraction_type": ["自然风光", "游乐园/体育娱乐", "大学校园"]
    }}
  ]
}}

**示例5 (顺序约束):**
用户需求: "希望先去文宇奶酪店(南锣鼓巷店)，再去银河SOHO"
提取结果:
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction": ["文宇奶酪店(南锣鼓巷店)", "银河SOHO"],
    "attraction_visit_order": ["文宇奶酪店(南锣鼓巷店)", "银河SOHO"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction": ["文宇奶酪店(南锣鼓巷店)", "银河SOHO"],
      "attraction_visit_order": ["文宇奶酪店(南锣鼓巷店)", "银河SOHO"]
    }}
  ]
}}

**示例6-A（预算OR逻辑 - 重要！）：**
用户需求："要求满足以下任意一个：\n1. 在用餐上的预算为500.0\n2. 希望不早于14:00离开深圳湾公园-流花山"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false
  }},
  "requirement_list": [
    {{
      "restaurant_budget": 500
    }},
    {{
      "must_see_attraction": ["深圳湾公园-流花山"],
      "activities_leave_time_dict": {{"深圳湾公园-流花山": ["late", "14:00"]}}
    }}
  ]
}}
**注意：分支1只有预算，分支2只有景点+时间，不要混在一起！**

**示例6-B（交通约束+OR逻辑）：**
用户需求："要求满足以下任意一个：1. 不希望乘坐airplane前往目的地，不希望乘坐airplane返回 2. 希望不早于14:00离开中华门瓮城"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false
  }},
  "requirement_list": [
    {{
      "must_not_depart_transport": ["airplane"],
      "must_not_return_transport": ["airplane"]
    }},
    {{
      "must_see_attraction": ["中华门瓮城"],
      "activities_leave_time_dict": {{"中华门瓮城": ["late", "14:00"]}}
    }}
  ]
}}

**示例7（位置约束+OR逻辑）：**
用户需求："要求满足以下任意一个：1. 希望不早于14:00离开南山 2. 希望住宿地在小南山公园周围6.56千米内"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false
  }},
  "requirement_list": [
    {{
      "must_see_attraction": ["南山"],
      "activities_leave_time_dict": {{"南山": ["late", "14:00"]}}
    }},
    {{
      "must_live_hotel_location_limit": [{{"小南山公园": 6.56}}]
    }}
  ]
}}

**示例8（模糊表达-当地特色 - 重要！）：**
用户需求："我要从上海出发，到北京玩三天，希望看一些名胜古迹，吃一些当地特色，预算充分。"
目标城市：北京
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction_type": ["历史古迹"],
    "must_visit_restaurant_type": ["北京菜"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction_type": ["历史古迹"],
      "must_visit_restaurant_type": ["北京菜"]
    }}
  ]
}}
**注意：**
- "看一些名胜古迹" → 量词"一些"+泛指"名胜古迹" → must_see_attraction_type: ["历史古迹"]
- "吃一些当地特色" → 量词"一些"+泛指"当地特色" → 根据目标城市(北京) → must_visit_restaurant_type: ["北京菜"]
- "预算充分" → 无具体数字，设为null

**示例8-bis（模糊表达-成都）：**
用户需求："我想4个人去杭州2天进行历史文化遗址的考察顺带玩一下"
目标城市：杭州
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_see_attraction_type": ["历史古迹"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction_type": ["历史古迹"]
    }}
  ]
}}
**注意：**
- "历史文化遗址的考察" → "历史文化遗址"是泛指 → must_see_attraction_type: ["历史古迹"]
- "顺带玩一下" → 无具体约束，设为null

**示例9（停留时间约束+位置约束）：**
用户需求："希望在鱼四季创作日本料理(江宁金鹰店)停留不少于60分钟，希望住宿地在九龙湖周围2.87千米内"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_visit_restaurant": ["鱼四季创作日本料理(江宁金鹰店)"],
    "activities_stay_time_dict": {{"鱼四季创作日本料理(江宁金鹰店)": 60}},
    "must_live_hotel_location_limit": [{{"九龙湖": 2.87}}]
  }},
  "requirement_list": [
    {{
      "must_visit_restaurant": ["鱼四季创作日本料理(江宁金鹰店)"],
      "activities_stay_time_dict": {{"鱼四季创作日本料理(江宁金鹰店)": 60}},
      "must_live_hotel_location_limit": [{{"九龙湖": 2.87}}]
    }}
  ]
}}

**示例10（房型约束 - 重要！）：**
用户需求："三个同学需要住在一间双床房"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "bed_number": 2,
    "room_number": 1
  }},
  "requirement_list": [
    {{
      "bed_number": 2,
      "room_number": 1
    }}
  ]
}}
**注意：**
- "一间双床房" → bed_number: 2（双床）, room_number: 1（一间）
- ❌ 错误：must_live_hotel_feature: ["双床房"]（"双床房"不是酒店设施）
- ❌ 错误：bed_number: 2但缺少room_number（必须同时提取）

**示例11（房型约束-大床房）：**
用户需求："需要两间大床房，每间有SPA"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "bed_number": 1,
    "room_number": 2,
    "must_live_hotel_feature": ["SPA"]
  }},
  "requirement_list": [
    {{
      "bed_number": 1,
      "room_number": 2,
      "must_live_hotel_feature": ["SPA"]
    }}
  ]
}}
**注意：**
- "两间大床房" → bed_number: 1（大床=单人床）, room_number: 2（两间）
- "有SPA" → must_live_hotel_feature: ["SPA"]（SPA是酒店设施，正确）

**示例11-bis（星级酒店-不提取特征）：**
用户需求："四星五星级酒店大床房，地铁出行，总预算20000元"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "bed_number": 1,
    "room_number": 1,
    "must_innercity_transport": ["metro"],
    "overall_budget": 20000
  }},
  "requirement_list": [
    {{
      "bed_number": 1,
      "room_number": 1,
      "must_innercity_transport": ["metro"],
      "overall_budget": 20000
    }}
  ]
}}
**注意：**
- "四星五星级酒店" → **不提取任何约束**（星级是价格等级偏好，不是具体设施特征）
- ❌ 错误：must_live_hotel_feature: ["四星五星级酒店"]（数据库中无此特征）
- ❌ 错误：must_live_hotel_feature: ["四星级"]或["五星级"]（星级不是特征）
- 💡 原因：星级反映的是价格/服务水平，不是具体的设施（如泳池、SPA等）

**示例12（交通时间约束-条件性，极其重要！）：**
用户需求："我和我朋友一起从成都出发到南京去旅游，往返都是坐高铁或者飞机都可以，如果是坐飞机的话希望出发时间不在凌晨（五点之前）且不需要中转，想参观南京大屠杀纪念馆，品尝南京特色美食，两个人预算不超过6000元，住宿要求是价格300元以下的大床房，在市内出行方式地铁"
目标城市：南京
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_depart_transport": ["train", "airplane"],
    "must_return_transport": ["train", "airplane"],
    "must_depart_time_range": {{
      "airplane": {{"min": "05:00", "max": "23:59"}}
    }},
    "must_see_attraction": ["侵华日军南京大屠杀遇难同胞纪念馆"],
    "must_visit_restaurant_type": ["江浙菜"],
    "overall_budget": 6000,
    "must_live_hotel_price_per_person_per_night": 300,
    "bed_number": 1,
    "room_number": 1,
    "must_innercity_transport": ["metro", "taxi", "walk"]
  }},
  "requirement_list": [
    {{
      "must_depart_transport": ["train", "airplane"],
      "must_return_transport": ["train", "airplane"],
      "must_depart_time_range": {{
        "airplane": {{"min": "05:00", "max": "23:59"}}
      }},
      "must_see_attraction": ["侵华日军南京大屠杀遇难同胞纪念馆"],
      "must_visit_restaurant_type": ["江浙菜"],
      "overall_budget": 6000,
      "must_live_hotel_price_per_person_per_night": 300,
      "bed_number": 1,
      "room_number": 1,
      "must_innercity_transport": ["metro", "taxi", "walk"]
    }}
  ]
}}
**注意：**
- "往返都是坐高铁或者飞机都可以" → must_depart_transport: ["train", "airplane"], must_return_transport: ["train", "airplane"]（都可以用）
- "如果是坐飞机的话希望出发时间不在凌晨（五点之前）" → 这是**条件性时间约束**，只对airplane施加，不是禁止飞机
  * ✅ 正确：must_depart_time_range: {{"airplane": {{"min": "05:00", "max": "23:59"}}}}
  * ❌ 错误：must_not_depart_transport: ["airplane"]（这是禁止，不是条件约束）
- ⚠️ **关键**：用户只说了"出发时间"，没有说"返程时间"，所以**绝对不要提取** must_return_time_range
  * ❌ 错误：自动为返程也加上相同的时间约束 must_return_time_range（用户没说返程时间！）
  * ✅ 正确：只提取 must_depart_time_range，不提取 must_return_time_range
- "不需要中转" → **不提取**（数据中没有中转信息，无法实现此约束）
- "南京大屠杀纪念馆" → 提取为景点名 must_see_attraction（不是类型）
- "南京特色美食" → 根据目标城市（南京）映射为 must_visit_restaurant_type: ["江浙菜"]
- "价格300元以下" → must_live_hotel_price_per_person_per_night: 300（人均每晚）
- "在市内出行方式地铁" → **不提取任何约束**（"地铁出行"表示允许地铁，但不排除其他方式，不提取must_innercity_transport）

**示例12-bis（交通否定表达 - 极其重要！常见错误！）：**
用户需求："当前位置苏州，我和两个朋友一起想去深圳玩，玩个五天左右来回消费金额10,000rmb请给我一个旅行规划，不打车，住标间"
目标城市：深圳
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "overall_budget": 10000,
    "must_not_innercity_transport": ["taxi"],
    "bed_number": 2,
    "room_number": 1
  }},
  "requirement_list": [
    {{
      "overall_budget": 10000,
      "must_not_innercity_transport": ["taxi"],
      "bed_number": 2,
      "room_number": 1
    }}
  ]
}}
**注意：**
- "不打车" → must_not_innercity_transport: ["taxi"] ✅（禁止taxi，但可以用metro/walk）
- ❌ **严禁错误推理**："不打车" ≠ must_innercity_transport: ["walk"]（这是过度推理！）
- **核心原则**：
  * "不X" = 禁止X（must_not），而不是"只能Y"（must）
  * 禁止一种方式后，用户可以在剩余方式（metro/walk）中自由选择
  * 除非用户明确说"只走路"，否则不要提取must_innercity_transport
- "住标间" → bed_number: 2（双床房）
- "来回消费金额10,000" → overall_budget: 10000（总预算）

**示例13（交通时间约束-模糊时间，不提取）：**
用户需求："希望早上到达杭州，可以开始游玩，预算5000元"
目标城市：杭州
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "overall_budget": 5000
  }},
  "requirement_list": [
    {{
      "overall_budget": 5000
    }}
  ]
}}
**注意：**
- "希望早上到达杭州" → **不提取任何时间约束**（"早上"是模糊时间，没有具体时间点）
- ❌ 错误：must_depart_arrival_time_range: {{"airplane": {{"min": "00:00", "max": "10:00"}}}}（不应该自行定义"早上"=10点之前）
- ✅ 正确：不提取时间约束
- "可以开始游玩" → 无具体约束，不提取

**示例14（酒店位置约束 - 模糊表达不提取）：**
用户需求："需要标间，每晚每间预算不超过500元，最好离故宫近点"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "bed_number": 2,
    "room_number": 1,
    "must_live_hotel_price_per_person_per_night": 166.67
  }},
  "requirement_list": [
    {{
      "bed_number": 2,
      "room_number": 1,
      "must_live_hotel_price_per_person_per_night": 166.67
    }}
  ]
}}
**注意：**
- "最好离故宫近点" → **不提取任何约束**（模糊位置偏好，既不是酒店固有标签"位置超好"，也没有明确距离数值）
- ❌ 错误：must_live_hotel_feature: ["位置超好"]（"位置超好"是指"住市中心的酒店"/"位置方便的酒店"，不是"离某景点近"）
- ❌ 错误：must_live_hotel_location_limit: [{{"故宫": 数值}}]（未给出距离数值，不符合提取条件）
- ✅ 正确：不提取（忽略模糊位置偏好）

**示例15（人均预算计算-关键！）：**
用户需求："我们四人准备南京去深圳，时间是5天，双飞，住标准间，人均消费是3000，地铁出行"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "must_depart_transport": ["airplane"],
    "must_return_transport": ["airplane"],
    "must_innercity_transport": ["metro"],
    "bed_number": 2,
    "room_number": 2,
    "overall_budget": 12000
  }},
  "requirement_list": [
    {{
      "must_depart_transport": ["airplane"],
      "must_return_transport": ["airplane"],
      "must_innercity_transport": ["metro"],
      "bed_number": 2,
      "room_number": 2,
      "overall_budget": 12000
    }}
  ]
}}
**注意：**
- "人均消费是3000" → 检测到"人均"关键词，计算总预算：3000 × 4 = 12000
- ❌ 错误：overall_budget: 3000（忘记乘以人数，会导致预算严重不足）
- ✅ 正确：overall_budget: 12000
- "双飞" → must_depart_transport: ["airplane"], must_return_transport: ["airplane"]
- "标准间" → bed_number: 2（双床房）
- "四人" + "标准间" → room_number: 2（需要2间房）

**示例13（酒店位置约束 - "位置超好"vs距离约束）：**
用户需求："想住市中心的酒店，或者住在故宫3公里内"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false
  }},
  "requirement_list": [
    {{
      "must_live_hotel_feature": ["位置超好"]
    }},
    {{
      "must_live_hotel_location_limit": [{{"故宫": 3.0}}]
    }}
  ]
}}
**注意：**
- "住市中心的酒店" → must_live_hotel_feature: ["位置超好"]（酒店整体位置评价标签）
- "住在故宫3公里内" → must_live_hotel_location_limit: [{{"故宫": 3.0}}]（明确距离约束）
- 两者是OR逻辑 → all_satisfy: false，分两个分支

**示例14（基于距离的交通规则 - 打车）：**
用户需求："跨城市交通的预算为600元，若两地点间交通距离超过4.73千米，则打车出行"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "intercity_budget": 600,
    "transport_rules_by_distance": [
      {{
        "min_distance": 4.73,
        "max_distance": null,
        "transport_type": ["taxi"]
      }}
    ]
  }},
  "requirement_list": [
    {{
      "intercity_budget": 600,
      "transport_rules_by_distance": [
        {{
          "min_distance": 4.73,
          "max_distance": null,
          "transport_type": ["taxi"]
        }}
      ]
    }}
  ]
}}

**示例11（基于距离的交通规则 - 步行）：**
用户需求："若两地点间距离不超过2千米，则步行前往"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "transport_rules_by_distance": [
      {{
        "min_distance": null,
        "max_distance": 2,
        "transport_type": ["walk"]
      }}
    ]
  }},
  "requirement_list": [
    {{
      "transport_rules_by_distance": [
        {{
          "min_distance": null,
          "max_distance": 2,
          "transport_type": ["walk"]
        }}
      ]
    }}
  ]
}}

**示例12（餐厅识别 - 重要！）：**
用户需求："在旅行上的总预算为7500.0，希望不晚于11:00到达杭州JW万豪酒店·万豪中餐厅"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "overall_budget": 7500,
    "must_visit_restaurant": ["杭州JW万豪酒店·万豪中餐厅"],
    "activities_arrive_time_dict": {{
      "杭州JW万豪酒店·万豪中餐厅": ["early", "11:00"]
    }}
  }},
  "requirement_list": [
    {{
      "overall_budget": 7500,
      "must_visit_restaurant": ["杭州JW万豪酒店·万豪中餐厅"],
      "activities_arrive_time_dict": {{
        "杭州JW万豪酒店·万豪中餐厅": ["early", "11:00"]
      }}
    }}
  ]
}}

**示例12-bis（否定表达预算 - 极其重要！常见错误！）：**
用户需求："我和1个兄弟从上海去重庆玩4天，除来回的高铁/飞机，在重庆花的钱不超过3400"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "merged_budget_pool": [
      {{
        "types": ["innercity", "attraction", "restaurant", "hotel"],
        "total": 3400,
        "description": "除城际交通外的费用"
      }}
    ]
  }},
  "requirement_list": [
    {{
      "merged_budget_pool": [
        {{
          "types": ["innercity", "attraction", "restaurant", "hotel"],
          "total": 3400,
          "description": "除城际交通外的费用"
        }}
      ]
    }}
  ]
}}
**关键理解：**
- "除来回的高铁/飞机" → **排除**城际交通（intercity）
- "在重庆花的钱不超过3400" → 3400是**剩余项**的合并预算（不包括城际交通）
- ❌ 错误：intercity_budget: 3400（把3400理解成城际交通的预算了）
- ✅ 正确：merged_budget_pool包含除intercity外的所有类型
- **识别规则**：
  * "除...外" + 数字 → 数字是**剩余项**的预算，不是被排除项的预算
  * "除来回的..." → 排除intercity
  * "在X地花的钱" → 本地费用（不包括城际交通）

**示例12-ter（否定表达预算-变体）：**
用户需求："我和女友从广州去上海玩5天，除来回机票，预算在10000元左右"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": true,
    "merged_budget_pool": [
      {{
        "types": ["innercity", "attraction", "restaurant", "hotel"],
        "total": 10000,
        "description": "除城际交通外的费用"
      }}
    ]
  }},
  "requirement_list": [
    {{
      "merged_budget_pool": [
        {{
          "types": ["innercity", "attraction", "restaurant", "hotel"],
          "total": 10000,
          "description": "除城际交通外的费用"
        }}
      ]
    }}
  ]
}}
**关键理解：**
- "除来回机票" → 排除城际交通
- "预算在10000元左右" → 10000是除机票外的其他费用（合并预算）
- ❌ 错误：intercity_budget: 10000（最常见的误判！）
- ✅ 正确：merged_budget_pool: [{"types": ["innercity", "attraction", "restaurant", "hotel"], "total": 10000}]

**示例15（复合逻辑 - AND 与 OR 嵌套 - 关键！）：**
用户需求："希望游览上海海洋水族馆和朱家角古镇景区，并且希望尝试以下餐厅之一：上海王宝和大酒店·上海餐厅 或 大壶春(四川中路店)"
提取结果：
{{
  "main_constraints": {{
    "all_satisfy": false,
    "must_see_attraction": ["上海海洋水族馆", "朱家角古镇景区"],
    "must_visit_restaurant": ["上海王宝和大酒店·上海餐厅", "大壶春(四川中路店)"]
  }},
  "requirement_list": [
    {{
      "must_see_attraction": ["上海海洋水族馆", "朱家角古镇景区"],
      "must_visit_restaurant": ["上海王宝和大酒店·上海餐厅"]
    }},
    {{
      "must_see_attraction": ["上海海洋水族馆", "朱家角古镇景区"],
      "must_visit_restaurant": ["大壶春(四川中路店)"]
    }}
  ]
}}

**关键提示（POI识别规则）：**
1. **餐厅识别（最重要！）：**
   - 提到"希望尝试"/"希望去"/"想吃"/"就餐" + 具体名称 → must_visit_restaurant: ["名称"]
   - ⚠️ 特别注意："希望尝试以下餐厅之一：XXX" → 必须提取XXX，不要遗漏！
   - 餐厅名称通常包含：店名、分店标识"(XX店)"、餐饮关键词"餐厅/料理/食府/酒楼/面馆"等
   - 例如："冯爸面馆(陕西南路店)" → must_visit_restaurant: ["冯爸面馆(陕西南路店)"]
   
2. **实体类型判定（严格，基于@database）：**
   - 先查城市POI库：若名称在餐厅表→餐厅；仅在酒店表→酒店；仅在attraction表->景点；皆命中→结合上下文动词（"入住/住在/订房"与"用餐/吃/尝试/餐厅/就餐/品尝"）与"·餐厅/餐厅/料理/酒楼/食府"后缀判定。
   - 若名称含"酒店·中餐厅/餐厅/料理/酒楼/食府"，默认判为餐厅（酒店内餐饮），除非明确"入住"且餐厅库未命中。
   - 不得同时归为酒店与餐厅，或者酒店与景点，或者景点与餐厅，仅能划为一类。

3. **景点识别（严禁混淆名称与类型）：**
   - 提到"游览XXX"/"参观XXX"/"去看XXX"/"看看XXX"/"想去看看XXX"/"打卡XXX"/"逛逛XXX"，XXX是具体名称 → must_see_attraction: ["XXX"]
   - ⚠️ **口语化动词规则（极其重要！）**：
     * "看看"、"逛逛"、"打卡"等**重叠动词或网络用语**也表示**明确意图**
     * "想去看看西湖" → must_see_attraction: ["西湖"]（不是类型，是具体名称）
     * "打卡故宫" → must_see_attraction: ["故宫"]
     * "逛逛黄鹤楼" → must_see_attraction: ["黄鹤楼"]
   - **仅当明确说"游览公园"/"想去博物馆"等泛指表述时** → must_see_attraction_type: ["公园"/"博物馆/纪念馆"]
   - ❌ 严禁从名称推断类型："游览中山公园" ≠ must_see_attraction_type: ["公园"]
   - ✅ 正确提取："游览中山公园" = must_see_attraction: ["中山公园"]（类型字段为null）

4. **酒店识别：**
   - 提到"入住XXX"/"住在XXX"，且名称不包含餐饮后缀 → must_live_hotel

5. **顺序识别：**
   - 识别"先...再..."、"然后"、"之后"等词语，提取为 attraction_visit_order
- 如果提到"在XX停留不少于Y分钟" → activities_stay_time_dict: {{"XX": Y}} + must_see_attraction或must_visit_restaurant: ["XX"]
- 如果提到"不早于XX:00离开某景点" → activities_leave_time_dict: {{"景点名": ["late", "XX:00"]}} + must_see_attraction: ["景点名"]
- 如果提到"不晚于/早于XX:00离开某景点" → activities_leave_time_dict: {{"景点名": ["early", "XX:00"]}} + must_see_attraction: ["景点名"]
- 如果提到"不早于XX:00到达某景点" → activities_arrive_time_dict: {{"景点名": ["late", "XX:00"]}} + must_see_attraction: ["景点名"]
- 如果提到"不晚于/早于XX:00到达某景点" → activities_arrive_time_dict: {{"景点名": ["early", "XX:00"]}} + must_see_attraction: ["景点名"]
- 如果提到"在XX:XX到YY:YY之间游览某景点" → activities_visit_period_dict: {{"景点名": ["XX:XX", "YY:YY"]}} + must_see_attraction: ["景点名"]
- **🆕 酒店时间约束**（用特殊键 "hotel" 表示，支持"XX:00"和"XX点"两种格式）：
  * "不早于XX:00/XX点离开酒店/出发" → activities_leave_time_dict: {{"hotel": ["late", "XX:00"]}}
  * "能够XX:00/XX点(后)出发" → activities_leave_time_dict: {{"hotel": ["late", "XX:00"]}}
  * 示例："能够9点后出发" → activities_leave_time_dict: {{"hotel": ["late", "09:00"]}}
  * "不晚于XX:00/XX点回到酒店" → activities_arrive_time_dict: {{"hotel": ["early", "XX:00"]}}
  * "XX:00/XX点(前)回到酒店" → activities_arrive_time_dict: {{"hotel": ["early", "XX:00"]}}
  * 示例："6点前回到酒店" → activities_arrive_time_dict: {{"hotel": ["early", "18:00"]}}（注意：6点前通常指18:00，除非上下文明确是早上6点）
- ⚠️ **酒店位置约束的严格判定**（"位置超好"是酒店固有标签，不是用户位置偏好）：
  * ✅ 提取距离约束："住宿地在XX周围Y千米内" / "酒店距离XX不超过Y公里" → must_live_hotel_location_limit: [{{"XX": Y}}]
  * ✅ 提取"位置超好"特征："住市中心的酒店" / "要位置好的酒店" / "位置方便的酒店" → must_live_hotel_feature: ["位置超好"]（指酒店整体位置评价）
  * ❌ 不提取任何约束："最好离故宫近点" / "住在西湖附近" / "靠近景点A" / "离火车站近一些" → **不提取**（模糊位置偏好，非酒店固有标签，也无明确距离）
- 如果提到"距离超过/大于X千米，则打车/乘地铁/步行" → transport_rules_by_distance: [{{"min_distance": X, "max_distance": null, "transport_type": ["taxi"或"metro"或"walk"]}}]
- 如果提到"距离小于/不超过X千米，则..." → transport_rules_by_distance: [{{"min_distance": null, "max_distance": X, "transport_type": [...]}}]
- 酒店特征（must_live_hotel_feature/must_not_live_hotel_feature）仅限酒店内部设施：泳池、健身室、免费停车、停车场等，不包括地理位置相关的描述
  * "希望入住有泳池的酒店" → must_live_hotel_feature: ["泳池"]
  * "不希望入住有免费停车的酒店" → must_not_live_hotel_feature: ["免费停车"]
- 如果提到"酒店价格不能超过X一晚"/"每晚住宿费不超过X元"/"人均每晚住宿不超过X" → must_live_hotel_price_per_person_per_night: X（人均每晚价格上限）
  * ⚠️ 重要：这与hotel_budget（住宿总预算）不同，must_live_hotel_price_per_person_per_night是单人单晚的价格上限
  * "酒店价格不能超过450一晚" → must_live_hotel_price_per_person_per_night: 450
  * "在住宿上的预算为2000" → hotel_budget: 2000（这是总预算，不是人均每晚）

**实体类型判定（优先级）**
- 实体类型判定（严格）：查城市POI库；如名称含"酒店·中餐厅/餐厅/料理/酒楼/食府"，默认判为餐厅（酒店内餐饮），除非明确"入住"且餐厅库未命中；不得同时归为酒店与餐厅。

**活动描述转景点名称（重要）**
- 识别活动描述，转换为景点名称：
  * "看/观看天安门升旗" → must_see_attraction: ["天安门广场"]
  * "看熊猫"/"看大熊猫" → must_see_attraction: ["成都大熊猫繁育研究基地"]（或当地对应的熊猫基地）
  * "爬长城"/"登长城" → must_see_attraction: ["长城"]（去除动词前缀）
  * "参观故宫"/"游览圆明园" → must_see_attraction: ["故宫", "圆明园"]（去除动词前缀）
- ⚠️ 关键：活动描述不是景点名称，需要提取核心地点
  * ⚠️ 特别注意："看XX动物" 必须映射到对应动物场馆（如动物园、熊猫基地）

**名称保真（严格）**
- 名称与原文完全一致（含括号、空格与"·"），不得裁剪或改写。
- 但对于活动描述（如"爬XXX"、"看XXX升旗"），应提取核心地点名称

**顺序约束**
- 识别"先…再…/然后/之后"，输出 attraction_visit_order，并把涉及实体加入相应 must 列表。

现在请提取上述用户需求的约束，只返回JSON，不要其他文字：
【输出要求（严格）】
1) 必须输出一个单独的 JSON 对象（object），不能是数组或多个对象；
2) 顶层必须包含 "main_constraints"(object) 与 "requirement_list"(array)；
3) 字段未提及则置为 null；禁止输出解释性文字。

【时间语义（严格）】
- 不早于 T → ["late","T"]；不晚于 T → ["early","T"]；统一 HH:MM（零填充）。
- 在 A 到 B 之间游览 X → activities_visit_period_dict: {{"X":["A","B"]}}。

【去程和返程时间约束检查清单（极其重要！）】
如果用户需求包含交通时间约束：
✓ 如果用户只说"出发时间..."（没有提到"返程"）：
  ✓ 只提取 must_depart_time_range
  ✗ 绝对不要提取 must_return_time_range（用户没说返程时间）
✓ 如果用户明确说"返程时间..."或"返程时..."：
  ✓ 提取 must_return_time_range
✓ 如果用户说"往返都..."或"来回都..."：
  ✓ 同时提取 must_depart_time_range 和 must_return_time_range
✗ 禁止从去程时间约束推断返程约束
✗ 禁止因为用户说"往返都可以坐飞机/高铁"就认为去程时间约束也适用于返程

【人均预算计算检查清单（极其重要！避免预算错误）】
如果用户需求包含"人均"/"每人"关键词：
✓ 检测关键词："人均"、"每人"、"人均消费"、"人均预算"、"每人预算"
✓ 计算总预算：overall_budget = 人均金额 × people_number
✓ 示例："4人，人均3000" → overall_budget: 12000（3000×4）
✗ 错误：overall_budget: 3000（忘记乘以人数）
✗ 错误：提取到其他预算字段（restaurant_budget/hotel_budget等）

【OR 拆分（严格）】
- 出现"任意一个/之一/或/满足其一/编号 1.,2."时，设置 main_constraints.all_satisfy=false；
- 仅对发生 OR 的键拆分 requirement_list 分支（实体名与类型字段均适用）。
- **编号OR逻辑（1. 2. 格式）分支独立性要求：**
  * 每个编号条目必须创建为独立的requirement分支
  * 每个分支只包含该编号下的约束，不得包含其他编号的约束
  * 例如："1. 预算500 2. 景点X" → 分支1包含预算，分支2包含景点
  * ❌ 错误：分支1包含预算和景点（混入了分支2的内容）
  * ✅ 正确：分支1只有预算，分支2只有景点和时间约束（完全独立）

【实体类型判定（优先级）】
- 实体类型判定（严格）：查城市POI库；如名称含"酒店·中餐厅/餐厅/料理/酒楼/食府"，默认判为餐厅（酒店内餐饮），除非明确"入住"且餐厅库未命中；不得同时归为酒店与餐厅。

【活动描述转景点名称（重要）】
- 识别活动描述，转换为景点名称：
  * "看/观看天安门升旗" → must_see_attraction: ["天安门广场"]
  * "爬长城"/"登长城" → must_see_attraction: ["长城"]（去除动词前缀）
  * "参观故宫"/"游览圆明园" → must_see_attraction: ["故宫", "圆明园"]（去除动词前缀）
- ⚠️ 关键：活动描述不是景点名称，需要提取核心地点

【名称保真（严格）】
- 名称与原文完全一致（含括号、空格与"·"），不得裁剪或改写。
- 但对于活动描述（如"爬XXX"、"看XXX升旗"），应提取核心地点名称

【顺序约束】
- 识别"先…再…/然后/之后"，输出 attraction_visit_order，并把涉及实体加入相应 must 列表。

【距离规则格式】
- 超过 X km → {{"min_distance": X, "max_distance": null, "transport_type":[...] }}
- 不超过 Y km → {{"min_distance": null, "max_distance": Y, "transport_type":[...] }}

只返回 JSON。

【模糊表达检查清单（提取前必须执行！优先级从高到低）】
在提取约束之前，先按优先级检查用户需求：
✓ **优先级1：具体菜系类型**（最高优先级）
  - 如果用户明确提到具体菜系名称（如"快餐"、"火锅"、"川菜"、"日本料理"、"小吃"、"烧烤"等），直接提取该类型
  - ⚠️ **严禁将具体菜系泛化为地方菜**：
    * ❌ 错误："想火锅" → must_visit_restaurant_type: ["川菜"]（火锅是独立菜系）
    * ✅ 正确："想火锅" → must_visit_restaurant_type: ["火锅"]
    * ❌ 错误："吃烧烤" → must_visit_restaurant_type: ["东北菜"]（烧烤是独立菜系）
    * ✅ 正确："吃烧烤" → must_visit_restaurant_type: ["烧烤"]
  - 例如："当地的快餐" → must_visit_restaurant_type: ["快餐简餐"]（不是"本帮菜"）
  - 例如："尝试火锅" → must_visit_restaurant_type: ["火锅"]（不是"川菜"）
✓ **优先级2：当地特色映射**（仅在未指定具体菜系时生效）
  - "当地特色/地方特色/本地美食/特色美食/地方美食/当地菜/本地菜"（且未提及具体菜系） → 根据目标城市映射到对应菜系（目标城市：{target_city}）
✓ **红色旅游**："红色旅游/红色线路/红色景点/红色文化/革命遗址/革命纪念" → must_see_attraction_type: ["红色景点"]
  - ⚠️ 关键："红色"是独立类型，不要映射为"历史古迹"
✓ **历史相关（最高优先级）**："名胜古迹/历史遗址/历史文化遗产/历史古迹/历史景点/古代遗迹/历史人文/有历史的地方/历史底蕴/历史文化" → must_see_attraction_type: ["历史古迹"]
  - ⚠️ 关键：只要包含"历史"关键词，优先识别为"历史古迹"
  - ⚠️ 不包括"红色"相关（红色旅游 → "红色景点"）
✓ **纯文化相关（无"历史"修饰）**："文化特色/文化氛围/当地文化/文化底蕴/文化景点/有文化特色的地方" → must_see_attraction_type: ["文化旅游区"]
  - ⚠️ 关键：只有在**不包含"历史"词时**才映射为"文化旅游区"
✓ **购物相关表达** → must_see_attraction_type: ["商业街区"]
  - 包含购物意图：想购物、逛街、买东西、购物中心、商场、商业区、逛商场
  - ⚠️ 不包括具体商场名称（如"北京SKP"应归为景点名）
✓ "博物馆/展览馆"（泛指） → must_see_attraction_type: ["博物馆/纪念馆"]
✓ "自然风景/山水/自然景观/自然风光/大好河山" → must_see_attraction_type: ["自然风光"]
✓ "人文景观/人文风情/人文气息"（无"历史"修饰） → must_see_attraction_type: ["人文景观"]
  - ⚠️ "历史人文" → must_see_attraction_type: ["历史古迹"]（历史优先）
✓ "看一些/吃一些/逛几个/玩几个" + 类型词 → 提取为类型约束（不是具体名称）
✗ 不要忽略量词（"一些"/"几个"）修饰的约束

【输出要求（严格）】
1) 必须输出一个单独的 JSON 对象（object），不能输出列表/数组或多个对象。
2) 顶层必须包含键："main_constraints"（object）与 "requirement_list"（array）。
3) ⚠️ **禁止输出值为 null 的字段**：只输出有明确值的约束字段，未提及的字段直接省略（不要写 "field": null）
4) 不要输出任何解释性文字或额外字段。

【编号OR逻辑检查清单（1. 2. 格式）】
如果用户需求包含"1. ... 2. ..."格式：
✓ main_constraints 只包含 all_satisfy: false
✓ requirement_list 包含N个分支（N=编号数量）
✓ 分支1只包含编号1的约束
✓ 分支2只包含编号2的约束
✓ 分支之间完全独立，无交叉
✗ 不要把所有约束都放在每个分支里
✗ 不要在main_constraints里放具体约束（除了all_satisfy）

【单选项"之一"检查清单】
如果用户需求包含"以下餐厅之一：A"（只有1个选项）：
✓ all_satisfy: true（不是OR逻辑）
✓ must_visit_restaurant: ["A"]
✓ requirement_list: [{{"must_visit_restaurant": ["A"]}}]
✗ 不要设置 all_satisfy: false

【交通否定表达检查清单（极其重要！避免过度推理）】
如果用户需求包含否定表达（"不打车"、"不坐地铁"等）：
✓ 识别否定词："不" + 交通方式
✓ 提取为must_not_innercity_transport（禁止约束）
✗ **严禁推理为must_innercity_transport**（只能约束）
示例：
✓ "不打车" → must_not_innercity_transport: ["taxi"]
✗ "不打车" → must_innercity_transport: ["walk"]（这是错的！）
✓ "只走路" → must_innercity_transport: ["walk"]
✗ "地铁出行" → **不提取任何约束**（允许地铁，但不排除其他方式）
"""
    return prompt
