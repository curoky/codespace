---
name: plan-data-refactor
description: 仅在用户明确点名时使用：以“只为已知输入写最直接的代码”为导向，分析数据拉取、备份、转换类项目，生成一份重构清单 REFACTOR.md。关注去除兜底与防御性代码、校验与处理分离、每步读旧文件写新文件、用目录树说明读写关系，并主动提出能大幅减少代码的数据调整。只分析和出清单，不修改代码与数据。
disable-model-invocation: true
---

# Plan Data Refactor

分析一个数据处理项目，产出一份**重构清单**。只读项目，除清单文件外不修改任何代码、数据和文档；清单由用户审阅后另行执行。

**总原则**：只为已知输入写最直接的代码。可读性与可维护性 > 健壮性、通用性、扩展性。

## How to Use

P1–P9 是指导意见，不是硬性规定。它们给出默认做法和背后的理由，哪些值得写进清单，由 agent 结合项目情况判断。

- **默认照做，有具体理由就偏离**。理由应来自项目的实际情况，如数据量、运行耗时、来源的行为、用户的使用方式。“最佳实践”“以防万一”“将来可能需要”不算理由，这正是本文要纠正的习惯。
- **照做反而更复杂时，不照做**。目的是让项目更容易理解和维护，不是符合条文。现有写法与本文不同，但简单清楚且没有造成问题时，可以保留。
- **原则之间有冲突时**，选改完之后更容易看懂的做法。
- **影响结构或行为的偏离**，写入清单的“保留现状”并用一句话说明理由；小的取舍不必列出。拿不准且影响较大的，写入“待用户决定”。

以下底线不随情况变化，清单中的任何一项都不能违反：

1. **不牺牲正确性**：可以停下报错，不得产出错误、残缺或过期的结果而不报告。
2. **不丢失数据**：人工数据，以及既无法从 Git 恢复也无法重新拉取的数据，删除前单独征得用户同意。
3. **不泄露凭据**：凭据不提交到 Git，不出现在日志和错误信息中。

## Concepts

**前提**：本地文件是确定的，网络不是。因此只有 `pull_*` 读取外部数据，数据落盘之后的所有步骤都按确定输入处理。

- **存量数据**：当前已有的全部输入数据，以及外部接口当前的稳定行为。它是判断某种情况是否存在的唯一依据。
- **兜底**：为存量数据中不存在的情况编写的默认值、判空、分支、重试或降级。
- **处理脚本**：读取输入并写出新文件。`pull_*` 拉取外部数据，`build_*` 离线转换，`export_*` 生成最终产物。
- **校验脚本**：`verify_*`，只读数据并报告问题。

## Workflow

1. **盘点**：列出每个脚本读写的路径、每个数据文件的写入者和读取者，标出人工数据和无法重新拉取的数据。
2. **扫描存量数据**：用放在项目外的只读脚本，统计各字段的空值、缺失和取值范围，作为判断兜底是否多余的依据。
3. **找问题**：对照 P1–P9 和 Inspection Checklist，记下位置、依据和改动的收益。收益不明显的不列。
4. **设计目标**：只有当前这些需求、从零开始，会怎么设计？画出目标代码目录树和数据目录树（P7）。不把现有数据结构和输入形式当作前提，调整它们能省掉大段代码时主动提出（P9）。用户同时提出了新需求或要删除需求时，一并纳入。
5. **写清单**：按下面的格式写入项目根目录的 `REFACTOR.md`，不提交。在回复中概括结论、最值得先做的几项和待用户决定的问题。

需要实际运行脚本才能确认的，在项目副本中运行，并且只运行离线脚本，不触发拉取或上传。不确定的结论写明未验证，不当作事实。

## Output Format

清单的读者可能没有看过本文，因此每一项都要能独立看懂、独立执行、独立验收：

- **按执行顺序排列**：沿数据流从上游到下游，被依赖的在前。每完成一项，项目仍能运行。
- **粒度适中**：一项对应一次可以单独审查的提交。同一类问题出现多处时合并为一项，列出全部位置。
- **写具体**：给出文件与行号、存量统计和改法，不写“优化结构”“提升可读性”这类无法验收的描述。
- **结构调整与行为变化分成不同的项**，并标明产出是否会变。

```markdown
# 重构清单

## 结论

两三句话：项目目前的主要问题、重构后的变化、不做会怎样。

## 目标结构

（目标代码目录树与数据目录树，格式见 P7；与现状相同时写“不变”）

## 执行约定

- 开始前确认现有数据已提交到 Git，按顺序逐项执行，每项单独提交。
- 每项完成后重跑受影响的脚本，用 `git diff` 核对产出是否符合该项的“产出变化”。
- 原始数据和人工数据的格式变化用一次性脚本转换，不重新拉取；脚本放在项目外，用完即删。
- 不保留旧格式、旧参数的兼容代码。

## 清单

### 1. [ ] 删除订单加载中从未触发的兜底

- **位置**：`src/build_report.py:42`、`src/build_ranking.py:18`
- **问题**：`amount` 和 `currency` 有默认值，读者会误以为数据中有空值。
- **依据**：存量 12000 条订单，`amount` 为空 0 条，`currency` 为空 0 条。
- **改法**：在 `Order` 中声明为必填，删除默认值和后续判断。
- **产出变化**：无。
- **数据迁移**：无。
- **验收**：重跑 `build_report.py`、`build_ranking.py` 后 `git diff data/` 为空。

### 2. [ ] 把商品分类从报表脚本中拆出

- **位置**：`src/build_report.py:60-130`
- **问题**：分类错误时，只能读完整个报表脚本才能定位。
- **依据**：分类规则有 70 行，且排行榜脚本中重复了一份。
- **改法**：新增 `src/build_categories.py`，写入 `data/categories.json`；报表和排行榜改为读取它。
- **产出变化**：新增 `data/categories.json`，报表和排行榜不变。
- **数据迁移**：无。
- **验收**：`data/report.csv`、`data/ranking.csv` 无差异；分类规则只存在于一个文件中。

## 待用户决定

- 是否仍需要支持多币种？存量订单全部为人民币。如果不需要，可以再删除汇率拉取与换算。
- 是否愿意人工维护供应商商品名到商品 ID 的对照表？现有 63 个名称，初次约半小时，之后每月新增两三个；可删除 `src/match_products.py` 中约 180 行模糊匹配。

## 保留现状

- `pull_products.py` 中固定的 1 秒请求间隔：接口有稳定限流，不是多余的兜底。
```

没有内容的部分省略。如果项目已经足够简单，直接说明不需要重构，不为凑数列出条目。

## P1. 只处理存量数据中存在的情况

**推荐**

- 写判空、默认值或分支之前，先扫描存量数据，确认该情况存在。
- 存在的情况作为正常逻辑处理。接口对部分条目稳定返回 404，也属于存在的情况。
- 不存在的情况一旦出现，应当报错，而不是静默流入下游：
  - 默认在加载时校验，不符合则整个任务失败。
  - 校验逻辑较多或需要跨文件比对时，写成校验脚本（P3）。
- 取值有限的字段（状态、类型、币种）用 `Literal` 或枚举声明全部存量取值，出现新值即报错。

**避免**

- 仅因类型或逻辑上“可能为空”而写 `or default`、`.get(key, default)`、`if x is None`。
- 用 `else`、`case _` 处理未声明的取值，使新值被当成已有的某一种。
- 为将来可能的数据、来源或格式预留参数、分支或抽象。

**案例**：存量订单全部有金额，状态只有已付款和已退款两种，一部分没有优惠券。

```python
# Bad：金额的兜底从未触发；一旦出现新状态，会被悄悄当成退款
order = json.loads(path.read_bytes())
amount = order.get("amount") or 0
if order["status"] == "paid":
    total += amount
else:
    total -= amount

# Good：加载时声明必填字段和全部取值，空金额和新状态都会报错，后续代码不再判断
class Order(BaseModel):
    amount: Decimal
    status: Literal["paid", "refunded"]
    coupon: str | None  # 空值真实存在，正常处理

order = Order.model_validate_json(path.read_bytes())
total += order.amount if order.status == "paid" else -order.amount
```

## P2. 意外失败时整个任务失败

**推荐**

- 让异常直接抛出并终止任务，通过重跑恢复。
- 逐条拉取内容不变的实体时，跳过已存在的文件（P4），让重跑从中断处继续。请求越多，一次全部成功的概率越低，这是能够完成任务的前提。
- 接口稳定限流时，按已知限额设置固定的请求间隔。
- 反复重跑仍失败的条目，由用户确认后写入人工名单，拉取时排除。下游读取该名单并明确处理缺少的条目，校验脚本列出受影响的结果，避免悄悄漏算。

**避免**

- 编写重试、失败计数、失败汇总或部分成功逻辑。
- 用 `try/except` 吞掉异常后继续执行。

**案例**：逐个拉取已关闭的订单，关闭后不能再付款或退款，内容不再变化。

```python
# Bad：为偶发错误引入错误分类、失败列表和汇总
for order_id in order_ids:
    try:
        response = http.get(f"{API}/orders/{order_id}")
        response.raise_for_status()
    except httpx.HTTPError as error:
        if not is_skippable(error):
            raise
        failed.append(order_id)
        continue
    write_json(ORDERS / f"{order_id}.json", response.json())
print_summary(failed)

# Good：失败即停，重跑时继续；unavailable 读自人工名单 config/unavailable_orders.json
for order_id in order_ids:
    path = ORDERS / f"{order_id}.json"
    if path.is_file() or order_id in unavailable:
        continue
    response = http.get(f"{API}/orders/{order_id}")
    response.raise_for_status()
    write_json(path, response.json())
```

汇总销售额时，名单中的订单没有金额：

- Bad：只遍历已有的订单文件，总额偏低，报表上看不出来。
- Good：报表增加“缺少数据的订单数”一列，由名单得出。

## P3. 校验与处理分离

**推荐**

- 处理脚本只包含“读取 → 转换 → 写出”，并假定输入已经合法。
- 完整性、一致性、跨文件比对和可疑值检查写进独立的 `verify_*` 脚本，只读数据，发现问题时报告并以非零状态退出。仅供人工判断的可疑项只列出，不影响退出状态。
- 导出、上传和提交数据之前，先通过全部校验（P4 的全量构建与校验）。
- 解析、换算等容易算错的函数，用少量构造数据写单元测试。校验只能证明数据合规，对比产出只能证明结果没变，都不能证明算法正确。

**处理脚本中适合保留的检查**

- 加载时的格式校验（P1）。
- 不增加代码行的断言，如用 `users[user_id]` 代替 `users.get(user_id)`，用 `zip(a, b, strict=True)` 代替 `zip(a, b)`。
- `pull_*` 覆盖旧文件前，确认响应完整（P4）。

**避免**

- 给处理脚本增加 `--check` 这类切换为校验的模式。

**案例**：按用户汇总订单金额。

```python
# Bad：检查淹没了处理逻辑
for order in orders:
    if order.user_id not in users:
        raise ValueError(f"用户不存在：{order.id}")
    if order.amount != sum(item.price * item.count for item in order.items):
        raise ValueError(f"金额与明细不符：{order.id}")
    totals[order.user_id] += order.amount

# Good：build_totals.py
for order in orders:
    totals[order.user_id] += order.amount

# Good：verify_orders.py
problems = [f"用户不存在：{order.id}" for order in orders if order.user_id not in users]
problems += [
    f"金额与明细不符：{order.id}"
    for order in orders
    if order.amount != sum(item.price * item.count for item in order.items)
]
if problems:
    sys.exit("\n".join(problems))

# Good：test_prices.py，单独验证算法
def test_parse_price() -> None:
    assert parse_price("1,299.00 元") == Decimal("1299.00")
```

## P4. 每一步读旧文件，写新文件

数据文件视为不可变，每次拉取或转换由一个独立脚本完成：`a.json → x.py → b.json → y.py → c.json`。

**推荐**

- 每个文件只有一个写入者（一个脚本，或人工）。
- 脚本无状态、可重入、幂等，可以任意重跑。
- 先写临时文件再重命名，保证已存在的文件都是完整的。
- 按输出类型决定重跑时的行为：

| 输出 | 例子 | 重跑时 |
| --- | --- | --- |
| 拉取的清单 | 店铺的商品列表 | 全量覆盖；写入前确认响应完整，如条数与接口声明的总数一致 |
| 内容不变的实体 | 已关闭的订单、过去某一天的汇率 | 已存在则跳过 |
| 内容会变的实体 | 商品的当前价格 | 全量覆盖；耗时过长时按批次写入新目录，只在同一批次内跳过 |
| `build_*` 的结果 | 商品分类、报表 | 全量覆盖，并清除不再属于结果的旧文件 |
| `export_*` 的产物 | 转码后的视频 | 全量覆盖；耗时过长时按输入哈希跳过，见下方案例 |

- 无法确定实体内容是否会变时，按会变处理。来源下架后，两类实体都保留已有文件，脚本不删除。
- 提供一个命令完成**全量构建与校验**：按依赖顺序运行全部 `build_*`，再运行全部 `verify_*`，任何一步失败即停止。上游数据、配置或代码变化后都用它重跑，不凭记忆挑选脚本，避免留下过期的结果。
- 实体目录会保留已不在清单中的条目，下游以清单确定处理范围，不以遍历实体目录代替。
- 人工数据（标注、确认结果、例外配置）放在独立文件中，脚本只读。它无法重新生成，迁移时优先保护。
- 原始数据、人工数据、中间结果和最终结果都提交到 Git。图片、音视频等大的二进制文件除外。

**避免**

- 修改其他脚本或人工写入的文件，或读取后写回同一个文件。
- 在已有输出上追加或局部更新。
- 用进度文件、状态字段或索引文件记录执行情况。产物旁的输入哈希除外，它描述产物由什么生成，不描述执行到哪一步。

**案例**：为商品补充分类，其中少数由人工指定。

```text
# Bad：两个脚本和人工都写同一个文件，重新拉取会丢失分类和人工修改
pull_products.py      → products.json
add_categories.py     products.json → products.json
人工                  直接修改 products.json 中的分类

# Good：各写各的，由下游合并
pull_products.py      → products.json
人工                  → config/categories.json
build_categories.py   products.json + config/categories.json → categories.json
build_catalog.py      products.json + categories.json → catalog.json
```

**案例**：视频转码耗时很长，需要跳过已完成的产物。

```python
# Bad：源文件替换后，旧产物仍被当成最新的
if target.is_file():
    continue
transcode(source, target)

# Good：输入哈希一致才跳过，源文件变化后自动重新生成
digest = hashlib.sha256(source.read_bytes()).hexdigest()
digest_path = target.with_name(f"{target.name}.input-sha256")
if target.is_file() and digest_path.is_file() and digest_path.read_text() == digest:
    continue
transcode(source, target)
digest_path.write_text(digest)
```

哈希应覆盖决定产物内容的全部输入，包括源文件、写入的元信息和转码参数。

## P5. 原始数据原样保存，加工只在本地做

**推荐**

- `pull_*` 保存来源返回的完整内容，不筛选字段、不修正、不分类，明显有误也照存。可以做不改变内容的机械处理，如合并分页、去掉凭据和临时地址。
- 所有业务规则写在 `build_*` 中，离线执行。

**判断方法**：修改一条业务规则后，如果需要重新拉取，说明规则放错了位置。

**案例**：接口返回的价格是 `"1,299.00 元"`。

```python
# Bad：pull_products.py，以后需要其他字段或解析有误时，只能重新拉取
write_json(path, {"id": raw["id"], "price": parse_price(raw["price"])})

# Good：pull_products.py
write_json(path, raw)

# Good：build_prices.py，离线解析，规则变了重跑即可
prices = {product.id: parse_price(product.price) for product in products}
```

## P6. 一个脚本只做一件事，一条规则只写一处

**推荐**

- 每个脚本的职责能用一句话说清，并写在文件开头的 docstring 中。
- 中间结果值得单独**查看、校验或重跑**时，拆成独立脚本，用文件交接。
- 中间结果没有单独价值时，只拆成同一脚本内的函数，不增加脚本和文件。
- 同一条业务规则只在一处实现，其他脚本读取它的结果。

**案例**：生成销售报表。

```text
# Bad：过粗。某个数字不对时，必须读完整个脚本才能定位
build_report.py         orders + rates + products → report.csv

# Bad：过碎。中间文件没有单独查看的价值，理解成本转移到了文件之间
strip_order_ids.py      orders → stripped_orders.json
sort_orders.py          stripped_orders → sorted_orders.json

# Good：每个中间文件都能回答一个具体问题
build_valid_orders.py   orders → valid_orders.json              # 哪些订单计入统计
build_amounts.py        valid_orders + rates → amounts.json     # 每单折合多少人民币
build_categories.py     products → categories.json              # 每个商品属于哪一类
build_report.py         amounts + categories → report.csv       # 汇总
```

**案例**：“有效订单”指已付款且未退款的订单，报表和排行榜都要用。

- Bad：`build_report.py` 和 `build_ranking.py` 各写一遍筛选条件，之后只改了其中一处，两边的数字对不上。
- Good：只在 `build_valid_orders.py` 中筛选，两者都读取 `valid_orders.json`。

## P7. 用两棵目录树描述项目

**推荐**

- `AGENTS.md` 或设计文档中包含以下两棵树，与脚本或路径的变化同步更新：
  - **代码目录树**：每个脚本的职责、读取路径（R）和写入路径（W）。
  - **数据目录树**：每个路径的写入者和内容。
- 每个脚本把读写的路径声明为文件开头的常量，不在函数中临时拼接根路径，以便与目录树核对。
- 两棵树互相吻合：代码树中的每个写入路径都出现在数据树中，且写入者一致。

**案例**

```python
"""得出每个商品的分类，人工指定优先于规则。"""

PRODUCTS = Path("data/products")              # R
OVERRIDES = Path("config/categories.json")    # R
CATEGORIES = Path("data/categories.json")     # W
```

```text
src/
├── pull_orders.py        # 拉取每个店铺的订单清单
│                         #   R: config/shops.json，订单接口
│                         #   W: data/orders/{shop_id}.json
├── pull_products.py      # 拉取订单中出现的商品详情
│                         #   R: data/orders/，商品接口
│                         #   W: data/products/{product_id}.json
├── build_categories.py   # 得出每个商品的分类，人工指定优先于规则
│                         #   R: data/products/，config/categories.json
│                         #   W: data/categories.json
├── build_report.py       # 按分类汇总销售额
│                         #   R: data/orders/，data/categories.json
│                         #   W: data/report.csv
└── verify_orders.py      # 检查订单金额与明细是否一致
                          #   R: data/orders/
                          #   W: 无
```

```text
config/
├── shops.json                   # [人工] 店铺名 → 店铺 ID
└── categories.json              # [人工] 商品 ID → 分类，只写规则得不出的
data/
├── orders/{shop_id}.json        # [pull_orders.py] 清单，全量覆盖，订单接口原始返回
├── products/{product_id}.json   # [pull_products.py] 会变的实体，全量覆盖，商品接口原始返回
├── categories.json              # [build_categories.py] 商品 ID → 分类
└── report.csv                   # [build_report.py] 分类、订单数、销售额
```

## P8. 每次改动都重新审视设计，需要变就彻底变

**推荐**

- 先问：只有当前这些需求、从零开始设计，脚本划分、数据布局或文件格式会和现在不同吗？不会就只做局部修改，不借机重写；会就按目标设计彻底改，不以改动最小为目标。
- 格式发生破坏性变化时，用一次性脚本迁移存量数据。脚本放在仓库外，用完即删。
- 删除需求时，依次清理：
  1. 直接实现该需求的代码、配置、加工结果和文档。
  2. 为支持它而引入的抽象、参数、中间文件和状态字段。
  3. 为迁就它而做的设计妥协，把剩余部分退回到更简单的结构。
- 结构调整与行为变化分开提交，让产出差异可以单独审查。

**避免**

- 设计已经不适用时仍在旧结构上打补丁，或让新旧两套逻辑并存。
- 保留旧格式的读取、旧参数、旧字段、别名或废弃标记。

**案例：设计不变**。新增一条规则，把名称含“咖啡”的商品归为饮品。

- Bad：借机重写整个分类模块，或为分类规则引入可配置的规则引擎。
- Good：在 `build_categories.py` 中加一条规则，重跑并审查 `categories.json` 的差异。

**案例：设计要变**。店铺配置由填写名称改为填写 ID。按名称配置时，需要调用搜索接口、匹配名称、处理重名，并缓存名称与 ID 的对应关系。

- Bad：增加 `shop_id` 字段，同时保留按名称查找。
- Good：只支持 ID，用一次性脚本转换现有配置，删除搜索、匹配、重名处理和缓存文件。

**案例：删除需求**。报表不再支持多币种，只统计人民币订单。

- Bad：只删除报表中的外币列，加工后的金额仍是 `{"amount": 100, "currency": "CNY"}`，并继续经过换算函数。
- Good：同时删除汇率拉取脚本、汇率文件和换算步骤，加工后的金额退回为一个普通数字。原始订单保持不变。

## P9. 调整数据能大幅减少代码时，主动提出

代码复杂往往是因为数据的形状不合适。分析时不只看代码怎么写，也要看数据能不能换一种形式，让这段代码不再需要存在。用户通常不知道有这个选项，因此即使没有问到，也要提出。

**推荐**

- 遇到大段的解析、匹配、推断、消歧或格式转换代码时，先问两个问题：
  1. **换一种数据结构**，这段代码是否就不需要了？如改变键、拆分或合并文件、提前算好下游反复推导的字段。
  2. **人工提前处理一次输入**，这段代码是否就不需要了？如补一张对照表、统一命名、直接填写 ID、标注少数例外。
- 按影响范围决定写在哪里：
  - 只涉及脚本生成的中间数据：直接列为清单项。
  - 需要人工投入，或改变用户提供输入、使用产出的方式：写入“待用户决定”。
- 提出时写清**能删除哪些代码**（位置和大致行数）、**人工要做什么**（条目数、一次性还是持续），让用户可以直接权衡。
- 人工处理的结果写入独立的人工文件，不直接修改原始数据（P4、P5）。缺少对应条目时报错（P1），提醒人工补充。

**避免**

- 默认数据结构和输入形式不可改变，只在代码层面优化。
- 为少量、很少变化的条目编写通用的识别或匹配算法。
- 把数量大或频繁新增的工作转给人工，或为只省几行代码而提出调整。

**案例：人工提前处理**。供应商报价单只有商品名称，写法与店铺不一致，需要对应到商品 ID。存量共 63 个名称，每月新增两三个。

```python
# Bad：约 180 行的归一化、相似度计算和阈值判断，仍会匹配错
product_id = match_by_similarity(normalize(quote.name), products)

# Good：人工维护 config/supplier_products.json（供应商商品名 → 商品 ID），新名称直接报错
product_id = supplier_products[quote.name]
```

**案例：调整数据结构**。`categories.json` 由 `build_categories.py` 生成，下游都要按商品查分类。

```text
# Bad：按分类存放，每个下游脚本都要先反转，并处理同一商品出现在多个分类中的情况
{"饮品": ["p1", "p2"], "零食": ["p3"]}

# Good：按商品存放，下游直接查询，一个商品只能有一个分类由结构本身保证
{"p1": "饮品", "p2": "饮品", "p3": "零食"}
```

## Inspection Checklist

用于第 3 步查找问题。不满足且值得改的写入清单；有意保留的写入“保留现状”。

- [ ] 判空、默认值、异常处理（搜索 `.get(`、` or `、`is None`、`except`）有存量数据作为依据；`else`、`case _` 不会接收未声明的取值。（P1、P2）
- [ ] 人工排除的条目在下游有明确处理，并体现在结果或校验报告中。（P2）
- [ ] 处理脚本没有被检查逻辑淹没；解析与换算函数有单元测试。（P3）
- [ ] 一个命令可以完成全量构建与校验，导出前会先运行它。（P3、P4）
- [ ] 每个数据路径只有一个写入者，没有脚本写回自己的输入或修改人工数据。（P4）
- [ ] `build_*` 重复运行的产出相同，没有依赖当前时间、随机数或遍历顺序。（P4）
- [ ] 每处“已存在则跳过”都能说明内容为什么不会过期。（P4）
- [ ] 修改业务规则后不需要重新拉取。（P5）
- [ ] 每个脚本的职责能用一句话说清，同一条业务规则没有出现在多个脚本中。（P6）
- [ ] 两棵目录树存在，并与脚本实际读写的路径一致。（P7）
- [ ] 没有兼容旧格式、旧参数、旧字段的代码，没有无人读取的加工结果。原始数据和人工数据即使无人读取也保留。（P8）
- [ ] 没有为已经取消的需求保留的抽象、参数和中间文件。（P8）
- [ ] 没有本可通过调整数据结构或少量人工预处理省去的大段解析、匹配、推断代码。（P9）
