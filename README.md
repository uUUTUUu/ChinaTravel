# ChinaTravel — 智能旅行规划求解器

面向第七届全球校园人工智能算法精英大赛“基于 AI 的智能旅行规划”赛题，基于 ChinaTravel 旅行沙盒和统一评测体系，实现神经符号旅行规划系统。

系统使用本地 Qwen3-14B 将自然语言转换为结构化约束，经实体定位、上下文二次校验和规则校正后，通过启发式 DFS 与回溯搜索生成多日旅行计划。

## 结构

```text
China_Travel-/
├── chinatravel/
│   ├── agent/
│   │   └── tpc_agent/
│   │       ├── tpc_agent.py       # 系统入口
│   │       ├── tpc_llm.py         # LLM 适配
│   │       ├── constraints/       # 约束抽取、实体检索、反思和规则
│   │       ├── solver/            # DFS、排序、验证、交通、E_rule
│   │       │   ├── planner.py    # SymbolicPlanner 求解器组装入口
│   │       │   ├── execution.py  # 独立执行与日志适配
│   │       │   └── constraint_keys.py # OR 分支约束字段
│   │       └── resources/         # 菜系与城市消费参考数据
│   ├── environment/             # 官方旅行沙盒接口
│   ├── evaluation/              # 评测
│   ├── symbol_verification/     # 符号验证
│   └── data/                    # 数据加载接口
├── scripts/                     # 可复用的数据统计脚本
├── tests/                       # 回归与单元测试
├── docs/                        # 重构说明
├── run_tpc.py
└── eval_tpc.py
```

## 核心设计

- **约束提取**：实体名称优先于类别；对歧义 POI 注入完整上下文进行二次校验；当地特色菜系按目标城市映射。默认 v2.1 Prompt，可通过 `CHINATRAVEL_CONSTRAINT_PROMPT=legacy` 切换。
- **符号求解**：启发式 DFS、回溯和规则验证，包括时间窗口、餐饮、住宿、交通、景点与预算约束。
- **预算池**：默认 E_rule 动态软预算；Safe-LB 以实际硬预算为准进行剪枝，独立验证多个重叠预算池。
- **模块化**：约束服务与求解器分别组织；TPCAgent 调用 solver/planner.py，执行适配与约束字段单独存放；保留必要官方基线。

## 运行

配置兼容 Linux/CUDA 的 Python 和模型推理环境（依赖见 `requirements.txt`），从官方 ChinaTravel 数据源取得环境数据库和查询集，分别放置在 `chinatravel/environment/database/` 和 `chinatravel/data/<split目录>/` 中；查询集对应的 ID 列表放置在 `chinatravel/evaluation/default_splits/<split>.txt`。仓库不包含原始查询集、数据库、生成的行程样例、私有日志或模型权重。使用 `human` 等官方 split 时，加载器从 LAMDA-NeSy/ChinaTravel 数据集读取查询；自定义 split 使用本地 JSON。旧官方基线程序如需 few-shot 样例，需从官方源单独配置，TPC 入口不依赖这些基线样例。

```bash
pip install -r requirements.txt
bash download_llm.sh
python run_tpc.py --splits human --agent TPCAgent --llm TPCLLM
```

模型默认放在 `chinatravel/agent/tpc_agent/Qwen3-14B/`。根据已准备的数据选择 split。

## 验证

```bash
python -m unittest discover -s tests -v
```

本次进一步拆分求解器后，15 项单元测试通过。E_rule 在使用真实十城数据库的受控预算实验中，55/55 个可行用例通过独立验证，5 个不可行对照均未被错误接受。该结果来自已结构化约束的实验，不是完整 LLM 端到端的 held-out 评测；本次目录归整后再次复测全部 60 个预算实验用例（55/55 个可行通过、5 个不可行对照均拒绝）。

详见 [重构与预算池说明](docs/REFACTOR.md)。

## 竞赛成绩

- 第七届全球校园人工智能算法精英大赛全国一等奖
- 复赛：89.73 分，排名第一
- 总决赛：80.64 分，排名第一

### 复赛榜单

![复赛排行榜，代码指南针排名第一](images/aic-2025-semifinal-leaderboard-redacted.png)

### 总决赛榜单

![总决赛排行榜，代码指南针排名第一](images/aic-2025-final-leaderboard-redacted.png)

### 总决赛一等奖拟获奖公示

![总决赛一等奖拟获奖名次，参赛编号和队员姓名已打码](images/aic-2025-award-notice-redacted-v2.png)

## 参考资料

ChinaTravel: *An Open-Ended Benchmark for Language Agents in Chinese Travel Planning*
