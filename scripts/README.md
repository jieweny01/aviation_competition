# `scripts/` 流水线说明

本目录为 **FIS（航班） + IVA（客流点位）** 数据处理与特征构建的专用脚本集合。三段顺序执行，后一阶段依赖前一阶段的产出。

## 环境与依赖

- Python 3.10+（建议）
- 第三方库：`pandas`；写出 Parquet 时需 `pyarrow` 或 `fastparquet`
- 原始数据路径（相对**项目根目录**）：`raw_data/fis.csv`、`raw_data/iva.csv`

## 工作目录（重要）

三个脚本均使用 `Path(".")` 作为项目根，**必须在仓库根目录**执行，例如：

```bash
cd /path/to/数据处理及特征构建
python -X utf8 scripts/stage1_profile.py
python -X utf8 scripts/stage2_area_timeslice.py
python -X utf8 scripts/stage3_flight_features.py
```

Windows 下建议加 `-X utf8`，减少控制台与 CSV 编码问题。

## 执行顺序与数据流

```mermaid
flowchart LR
  A[raw_data/*.csv] --> B[stage1_profile.py]
  B --> C[stage1_outputs/]
  C --> D[stage2_area_timeslice.py]
  D --> E[stage2_outputs/]
  C --> F[stage3_flight_features.py]
  E --> F
  F --> G[stage3_outputs/]
```

| 顺序 | 脚本 | 输入 | 输出目录（均在项目根下） |
|:--:|------|------|--------------------------|
| 1 | `stage1_profile.py` | `raw_data/fis.csv`, `raw_data/iva.csv` | `stage1_outputs/` |
| 2 | `stage2_area_timeslice.py` | `stage1_outputs/iva_observation_detail.parquet` | `stage2_outputs/` |
| 3 | `stage3_flight_features.py` | `stage1_outputs/fis_flight_detail.parquet`、`stage2_outputs/fact_area_timeslice_{5min,15min}.parquet` | `stage3_outputs/` |

---

## `stage1_profile.py` — 阶段 1：解析与数据剖面

**作用：** 扫描原始 CSV，解析每行 `content` 中的 JSON；展平 FIS/IVA 字段统计非空次数；生成消息级/航班级或观测级明细，并输出剖面摘要。

**要点：**

- FIS：按 `SysInfo`、`FlightInfo`（PrimaryKey / FlightData / ResourceData / LoadData）展平；统计消息类型、航站楼、每航班键消息数分位数、载客相关字段覆盖率等。
- IVA：消息级 + `POPDensity` 每条观测；根据 `DeviceID` 关键字推断业务场景（安检、转盘、登机等）；统计 `ActualNum` 分布、设备写入去重键重复率等。

**主要写出文件（`stage1_outputs/`）：**

| 文件 | 说明 |
|------|------|
| `fis_message_detail.parquet` / `fis_flight_detail.parquet` | FIS 消息行、航班展平行 |
| `iva_message_detail.parquet` / `iva_observation_detail.parquet` | IVA 消息行、点位观测行 |
| `field_dictionary.csv` | FIS+IVA 字段与非空计数 |
| `fis_field_coverage.csv` / `iva_field_coverage.csv` | 分数据集字段覆盖 |
| `fis_profile_summary.json` / `iva_profile_summary.json` | 剖面统计摘要 |

---

## `stage2_area_timeslice.py` — 阶段 2：设备维表、去重与区域时间片

**作用：** 读取阶段 1 的 IVA 观测 Parquet，构建 **设备 → 航站楼 / 业务场景 / 区域标签 / `area_id`**；对同一 `device_id` + `write_time` 保留 `actual_num` 最大的一条（避免重复上报）；按 **5 分钟、15 分钟** 对区域聚合客流指标。

**规则摘要：**

- 航站楼：优先原始 `terminal`；否则从 `device_id` 推断（如 T1/S1、T2/S2；登机口样式 `^[A-Z]\d{2,3}` 记为 `UNKNOWN_GATE_AREA` 等）。
- 业务场景：`device_id` 中文关键词 → `security`、`boarding_gate`、`baggage_claim` 等。
- 时间片字段：`actual_flow`、`actual_num_mean/max`、`device_count`、`nonzero_device_count` 等。

**主要写出文件（`stage2_outputs/`）：**

| 文件 | 说明 |
|------|------|
| `dim_device_area.csv` | 设备区域维表 |
| `iva_observation_dedup.parquet` | 去重后观测 |
| `fact_area_timeslice_5min.parquet`（及 `.csv`） | 5 分钟区域事实表 |
| `fact_area_timeslice_15min.parquet`（及 `.csv`） | 15 分钟区域事实表 |
| `stage2_summary.json` | 去重前后条数、区域数等 |

---

## `stage3_flight_features.py` — 阶段 3：航班快照、时间片特征与建模宽表

**作用：**

1. 按 `flight_key` 将 FIS 多消息折叠为 **航班快照**（各字段取最后一次非空；`terminal_norm` 将 S1/S2 映射到 T1/T2）。
2. 按 **计划起飞/到达时间** `flight_scheduled_datetime` 对齐到 5/15 分钟切片，统计航班量、国际国内、取消/延误、旅客与行李汇总等。
3. 将区域时间片与航班时间片在 **`time_slice` + 航站楼** 上合并；再构造 **未来 15/30/60 分钟** 窗口内的航班与旅客统计（`future_*`）；按 `business_scene` 生成 **场景相关** 列（`relevant_*`），得到 `model_dataset_*`。

**主要写出文件（`stage3_outputs/`）：**

| 文件 | 说明 |
|------|------|
| `fact_flight_snapshot.parquet`（及 `.csv`） | 航班级快照 |
| `feature_flight_timeslice_{5min,15min}.parquet`（及 `.csv`） | 纯航班侧时间片特征 |
| `model_dataset_{5min,15min}.parquet`（及 `.csv`） | 区域 + 航班 + 未来窗 + 场景相关特征（建模主表） |
| `stage3_summary.json` | 行数与时间范围摘要 |

---

## 与根目录 `README.md` / `README2.md` 的路径说明

根目录文档中的交付路径写法为 `outputs/stage1_data_profile/`、`outputs/stage2_area_timeslice/`、`outputs/stage3_feature_dataset/`。**当前脚本实现将产物直接写在项目根下的 `stage1_outputs/`、`stage2_outputs/`、`stage3_outputs/`。**

若需与 `outputs/stage*` 目录结构一致，可在跑完后移动/拷贝目录，或在各脚本中把 `OUTPUT_DIR` / `STAGE1_DIR` / `STAGE2_DIR` 改为目标路径（三处需保持一致衔接）。

## 相关文档

- 全仓库交付清单与总览：项目根目录 **`README.md`**、**`README2.md`**
