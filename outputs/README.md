# outputs 目录说明

本目录存放数据处理流水线 **阶段 1～3** 的标准产出（CSV / JSON）。根目录 `README.md` 中列出但未在本文件夹中出现的文件（例如 Parquet 明细、去重观测表）需以脚本实际写出为准；脚本默认写入项目根下的 `stage*_outputs/`，若你看到本目录仅有 CSV/JSON，多为手动拷贝或历史交付subset。

---

## 目录结构


| 子目录                       | 含义                         |
| ------------------------- | -------------------------- |
| `stage1_data_profile/`    | FIS/IVA 字段字典、字段覆盖率、数据剖面摘要  |
| `stage2_area_timeslice/`  | 设备→区域映射、区域客流时间片（5/15 分钟）   |
| `stage3_feature_dataset/` | 航班快照、航站楼×时间航班特征、与区域对齐的建模宽表 |


数据流：**stage1（解析+剖面）** → **stage2（IVA 人流→区域时间片）** → **stage3（FIS 航班特征 + 与区域对齐 + 未来窗）**。

---

## 构造逻辑（按阶段）

### 阶段 1：`stage1_profile.py` → `stage1_outputs/`（本目录对应摘要与字典）

1. **输入**：`raw_data/fis.csv`、`raw_data/iva.csv`，每行一条记录，`content` 为 JSON。
2. **FIS**：解析 `SysInfo`、`FlightInfo`（PrimaryKey / FlightData / ResourceData / LoadData），展平后统计字段非空次数；为每条消息生成消息级行，为每条消息生成航班级展平行（同一航班在多消息中重复出现）。
  - **航班键** `flight_key`：`FlightScheduledDate | FlightIdentity | FlightDirection` 拼接。
  - **计划时刻**：`FlightScheduledDateTime` 解析为 `flight_scheduled_datetime`。
  - **旅客与行李（业务量口径）**：来自 `LoadData` 的 `TotalPassengers`、`CheckInPassengerCount`、`SecurityCheckPassengerCount`、`OnboardPassengerCount`、`BaggageNumber`、`BaggageWeight`（整型化，缺失为 `None`）。这些是 **航班保障系统上报的载客/值机安检等计数**，不是摄像头点数。
3. **IVA**：解析 `POPDensityInfo.POPDensity` 数组，**一条数组元素 = 一条点位观测**。
  - 每条观测抽出：`DeviceID`、`DeviceName`、`WriteTime`→`write_time`、`ActualNum`→`actual_num`、`Terminal`、`Area`，以及消息级 `MessageTime`。
  - `scene_guess`：仅用于阶段 1 剖面统计，按 `DeviceID` 中文关键词猜测场景（与阶段 2 的英文 `business_scene` 规则类似但独立）。
  - **原始重复**：剖面里统计 `(device_id, write_time 原始字符串)` 重复次数，反映同源多点上报风险。
4. **写出**：Parquet 明细（消息/航班/观测）+ `field_dictionary.csv`、分数据集覆盖率 CSV、`fis_profile_summary.json`、`iva_profile_summary.json`。

本目录 `stage1_data_profile/` 通常保留 **字典、覆盖率、摘要**；不含明细 Parquet 时，仍以阶段 1 完整跑出为准。

---

### 阶段 2：`stage2_area_timeslice.py` → `stage2_outputs/`（与本目录 `stage2_*` 对应）

**输入**：阶段 1 的 `iva_observation_detail.parquet`（列包含 `device_id`、`write_time`、`actual_num`、`terminal`、`area` 等）。

1. **类型处理**：`write_time` 转时间类型；`actual_num` 强制为数值，非法或缺失 **填 0**（后续聚合均在此口径下）。
2. **设备维表 `dim_device_area`**：按 `device_id` 分组聚合。
  - **航站楼 `terminal`**：优先观测里的 `terminal` 非空；否则用 `device_id` 规则：`T1`/`S1`→视为 T1 片区、`T2`/`S2`→T2；形如登机口 `^[A-Z]\d{2,3}`→`UNKNOWN_GATE_AREA`；其余→`UNKNOWN`。
  - **业务场景 `business_scene`**：由 `device_id` 中文关键词映射为 `security`、`baggage_claim`、`boarding_gate`、`transfer`、`arrival`、`checkin`、`corridor`、`counter`、`unknown`，并有中文列 `business_scene_cn`。
  - **区域标签 `area_label`**：优先原始 `area`；否则按场景从 `device_id` 用正则抽取（如「X岛」「N号转盘」「登机口编号」「国内/国际安检」等），抽不到则为「未识别」等。
  - `**area_id**`：`{terminal}_{business_scene}_{area_label}` 拼键后空白规整为 `_`。
  - **设备级人流统计**：`observation_count_raw`（该设备原始观测条数）、`actual_num_mean` / `actual_num_max`（设备维度上 `actual_num` 的均值与最大值）。
  - `**mapping_method`**：若该设备在原始数据中出现过非空的 `terminal` 或 `area`，记 `source_field`，否则 `device_id_rule`。
3. **观测去重 `deduplicate_observations`**（人流防双计的关键步骤）：
  - 对同一 `(device_id, write_time)` 可能有多条观测（例如重复 PicURL/IP 上报）。
  - **只保留 `actual_num` 最大的那条**，其余丢弃（代码注释：保留更强的一条观测，避免双计）。
4. **区域时间片 `aggregate_timeslice`**：
  - 将每条去重后观测的 `write_time` **向下取整**到时间桶：`floor` 为 `5min` 或 `15min`，得到 `time_slice`。
  - 标记 `is_nonzero = actual_num > 0`。
  - 按 `**time_slice`、`terminal`（维表合并后的航站楼）、`business_scene`、`business_scene_cn`、`area_label`、`area_id`** 分组聚合：


| 输出列                    | 聚合含义                                                                                                  |
| ---------------------- | ----------------------------------------------------------------------------------------------------- |
| `actual_flow`          | 组内所有观测 `**actual_num` 之和**。在人流量解释上：**同一时间桶、同一区域维度下，各设备贡献的「瞬时人数/计数」加总**（数据源为 IVA 的 `ActualNum`，非 FIS）。 |
| `actual_num_mean`      | 组内 `actual_num` **算术平均**（除以组内观测条数，不是除以设备数）。                                                           |
| `actual_num_max`       | 组内 `actual_num` **最大值**。                                                                              |
| `device_count`         | 组内 **不同 `device_id` 个数**。                                                                             |
| `observation_count`    | 组内 **观测条数**（去重后的行数）。                                                                                  |
| `nonzero_device_count` | 组内 `actual_num > 0` 的观测条数上对 `is_nonzero` 求和（等价于：在该桶该区域下，有多少条「非零计数」的观测；若一设备多条观测会计多条，但以去重后为准）。          |
| `freq`                 | `5min` 或 `15min` 标签。                                                                                  |


1. **写出**：`dim_device_area.csv`、`iva_observation_dedup.parquet`、`fact_area_timeslice_*.{parquet,csv}`、`stage2_summary.json`。

---

### 阶段 3：`stage3_flight_features.py` → `stage3_outputs/`（与本目录 `stage3_*` 对应）

**输入**：`fis_flight_detail.parquet`；`fact_area_timeslice_{5min,15min}.parquet`（阶段 2；脚本默认路径为 `stage2_outputs/`）。

1. **航班快照 `build_flight_snapshot`**：
  - 按 `flight_key` 分组，按 `message_time` 排序。
  - 每条快照：**时间字段取最小/最大消息时间**；其余字段在 SNAPSHOT_FIELDS 中取 **最后一次非空出现**（后覆盖策略）。
  - `**terminal_norm`**：`flight_terminal_id` 若为 `T1/T2/S1/S2` 则规范化，`S1→T1`、`S2→T2`，否则 `UNKNOWN`。后续所有「按航站楼合并」都用该列。
2. **航班时间片 `aggregate_flight_features`**：
  - 丢弃没有 `flight_scheduled_datetime` 的记录。
  - `time_slice = flight_scheduled_datetime.floor(freq)`（5min 或 15min），按 `**time_slice` + `terminal_norm**` 分组。
  - **航班级计数**：`flight_key` 去重数、`arrival`/`departure`、`domestic`/`international`、`cancelled`、`delayed` 等布尔聚合。
  - **旅客与行李**：对 `total_passengers`、`checkin_passenger_count` 等 **缺失先填 0 再 sum**，得到 `*_sum` 列。注意：**这是全航站楼在该计划时刻桶内的航班业务量汇总**，不是摄像头人流。
3. **建模宽表 `merge_area_and_flight`**：
  - 读入区域时间片，`terminal_join = terminal`，并把 `**S1→T1`、`S2→T2**`；不在 `T1/T2` 的归为 `UNKNOWN`。
  - **左表为区域时间片**，在 `**(time_slice, terminal_join)`** 上与航班时间片 `**(time_slice, terminal)**` 外连接合并（区域行保留；航班特征缺失填 0）。
  - `**build_future_window_features**`：对每个 `(time_slice, terminal_join)`，统计 `**[time_slice, time_slice + Δ)**` 内、`terminal_norm` 匹配的航班子集（Δ∈{15,30,60} 分钟），聚合架次与旅客行李和，生成 `future_15m_*`、`future_30m_*`、`future_60m_*`。**区间为左闭右开**，基于 **计划时刻**。
  - `**add_scene_features`（场景相关的人流代理）**：根据区域行的 `business_scene`，把「全航班」统计收窄为更贴近业务的口径：
    - `checkin` / `security` / `boarding_gate`：**离港相关** → `relevant_flight_count` 用 `departure_flight_count`；`relevant_passenger_sum` 用 `checkin`、`securitycheck`、`onboard`、`total_passengers` 四列的 **逐行 max**（再对区域行已是汇总后的列取值）。
    - `baggage_claim` / `arrival`：**到港相关** → `relevant_*` 用到达侧计数与 `total_passengers_sum`。
    - `transfer` 及其他：**both** → `relevant_*` 与全量 `flight_count`、`total_passengers_sum` 及对应 `future_*` 一致。
    - 未来窗同理：`relevant_future_{15,30,60}m_flight_count` / `_passenger_sum` 按上述规则从 `future_*` 的到港/离港列中选。

---

## 人流 / 客流相关数据（区分了两类口径）

### 1. IVA 摄像头（点位）人流：`ActualNum` → `actual_num` → `actual_flow`


| 环节    | 含义                                                                                                                                              |
| ----- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| 数据源   | IVA `POPDensity` 每条观测的 `**ActualNum`**，代码字段 `**actual_num**`。通常表示该设备在该写入时刻检测到的人数或密度量化值（具体物理含义以业务定义为准）。                                          |
| 缺省与清洗 | 无法解析为数字时 **当作 0**；阶段 2 聚合基于该口径。                                                                                                                 |
| 去重    | 同一设备、同一 `**write_time`** 多条记录 → **只保留 `actual_num` 最大的一条**，减轻重复上报导致的 **人流高估**。                                                                  |
| 区域聚合  | `**actual_flow`** = 同一时间桶、同一 `area_id`（及航站楼、场景）下，各设备去重观测的 `**actual_num` 之和**。这是 **空间上多设备叠加** 的结果：若业务上同一区域设备有重叠视野，加总可能 **高估**；脚本未做视野去重叠。        |
| 辅助列   | `**actual_num_mean` / `actual_num_max`** 描述桶内观测强度分布；`**device_count**`、`**nonzero_device_count**`、`**observation_count**` 描述覆盖的设备数与上报频次，不等同于人数。 |


### 2. FIS 航班侧「人的数量」（业务量代理）：LoadData 旅客字段


| 环节      | 含义                                                                                                                                                                           |
| ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 数据源     | FIS `LoadData`：`**TotalPassengers`、`CheckInPassengerCount`、`SecurityCheckPassengerCount`、`OnboardPassengerCount**` 等，属 **航班运行/保障系统** 上报，与摄像头非同源。                             |
| 快照      | 同一 `flight_key` 多消息时取 **最后一次非空**。                                                                                                                                            |
| 时间对齐    | 按 `**flight_scheduled_datetime`** 落入 **5min/15min** 桶，在 **航站楼** 维度 **求和** 得到 `feature_flight_timeslice_*` 与并入 `model_dataset_*` 的 `*_sum` 列。                                 |
| 与摄像头的关系 | **不与 `actual_flow` 同源**；在 `model_dataset_*` 中作为 **解释变量或约束**，用于描述「该航站楼该时段计划侧运力/旅客规模」。`**relevant_passenger_sum`** 等是按区域 **业务场景** 对上述汇总做的筛选或 max 组合，仍是 **FIS 口径**，不是 IVA 实测人流。 |


### 3. `model_dataset_*` 里如何同时出现两类信息

- **左侧核心**：阶段 2 的 `**actual_flow` 等** = **IVA 区域实测人流聚合**（目标或特征取决于建模设定）。
- **右侧扩展**：同桶同 `**terminal_join`** 的 **航班架次、旅客行李、`future_*`、`relevant_*`** = **FIS 计划与业务量特征**，用于刻画航站楼层面的航班压力与未来窗口。
- **对齐键**：`**time_slice` + `terminal_join`**（`S1/S2` 已并入 T1/T2）；区域表的 `**terminal**` 与航班侧的 `**terminal_norm**` 通过 `terminal_join` 对齐。

---

## 各子目录文件一览（简要）

### stage1_data_profile/


| 文件                                                      | 说明                                |
| ------------------------------------------------------- | --------------------------------- |
| `field_dictionary.csv`                                  | FIS / IVA 字段及非空条数                 |
| `fis_field_coverage.csv` / `iva_field_coverage.csv`     | 分数据集字段非空计数                        |
| `fis_profile_summary.json` / `iva_profile_summary.json` | 剖面摘要（含 IVA `ActualNum` 分布、重复键比例等） |


### stage2_area_timeslice/


| 文件                                                               | 说明                              |
| ---------------------------------------------------------------- | ------------------------------- |
| `dim_device_area.csv`                                            | 设备→航站楼/场景/区域/`area_id` 及设备级人流统计 |
| `fact_area_timeslice_5min.csv` / `fact_area_timeslice_15min.csv` | 区域时间片，**人流主列为 `actual_flow`**   |
| `stage2_summary.json`                                            | 去重前后规模、时间范围等                    |


### stage3_feature_dataset/


| 文件                               | 说明                                            |
| -------------------------------- | --------------------------------------------- |
| `fact_flight_snapshot.csv`       | 航班级快照（含 FIS 旅客行李字段）                           |
| `feature_flight_timeslice_*.csv` | 航站楼×时间：航班量与 **FIS 旅客/行李 sum**                 |
| `model_dataset_*.csv`            | **IVA 区域人流 + FIS 航站楼特征 + 未来窗 + `relevant_*`** |
| `stage3_summary.json`            | 行数与时间范围摘要                                     |


---

## 与仓库其他说明的关系

- 运行命令与默认目录：`README.md`、`README2.md`、`scripts/README.md`。
- 实现细节以 `scripts/stage1_profile.py`、`stage2_area_timeslice.py`、`stage3_flight_features.py` 为准。

