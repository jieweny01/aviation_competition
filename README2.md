# 项目结构与内容说明（README2）

本文档在 `README.md` 交付清单基础上，对仓库目录、流水线与产出做一次结构化梳理，便于快速上手与对照。

## 项目定位

本仓库是一个 **数据处理与特征构建交付包**：将原始 **FIS（航班）** 与 **IVA（客流/点位）** 数据，按三个阶段加工成数据剖面、区域时间片以及可用于建模的融合特征集。

## 目录结构

| 路径 | 作用 |
|------|------|
| `raw_data/` | 原始输入：`fis.csv`、`iva.csv` |
| `scripts/` | 三段流水线脚本 |
| `outputs/stage1_data_profile/` | FIS/IVA 解析与数据剖面 |
| `outputs/stage2_area_timeslice/` | 设备→区域映射、IVA 去重、5/15 分钟区域客流时间片 |
| `outputs/stage3_feature_dataset/` | 航班快照、航班时间片特征、最终 `model_dataset_*` |

## 流水线脚本与运行顺序

在项目根目录 **依次** 执行（建议带 `-X utf8`，减少 Windows 下编码问题）：

```bash
python -X utf8 scripts/stage1_profile.py
python -X utf8 scripts/stage2_area_timeslice.py
python -X utf8 scripts/stage3_flight_features.py
```

| 脚本 | 阶段 | 主要职责 |
|------|------|----------|
| `scripts/stage1_profile.py` | 阶段1 | 数据解析与剖面（字段字典、覆盖率、摘要 JSON 等） |
| `scripts/stage2_area_timeslice.py` | 阶段2 | 区域映射与时间片聚合 |
| `scripts/stage3_flight_features.py` | 阶段3 | FIS 航班特征融合与建模数据集 |

数据流：**原始 CSV** → **stage1 剖面** → **stage2 区域时间片** → **stage3 航班特征 + 建模宽表**。

## 核心产出（与 README 交付清单对应）

### 阶段1：数据解析与剖面

- Parquet：FIS/IVA 消息级与航班级/观测明细等（见 `README.md` 表格）
- CSV：`field_dictionary.csv`、`*_field_coverage.csv`
- JSON：`*_profile_summary.json`

### 阶段2：区域映射与时间片聚合

- `dim_device_area.csv`：DeviceID → 航站楼、业务区域、区域 ID
- `iva_observation_dedup.parquet`：IVA 点位观测去重结果
- `fact_area_timeslice_5min.csv`、`fact_area_timeslice_15min.csv`
- `stage2_summary.json`

### 阶段3：航班特征融合与建模数据集

- `fact_flight_snapshot.csv`
- `feature_flight_timeslice_5min.csv`、`feature_flight_timeslice_15min.csv`
- `model_dataset_5min.csv`、`model_dataset_15min.csv`
- `stage3_summary.json`

完整文件名与说明仍以根目录 **`README.md`** 中的表格为准。

## 与仓库实际文件的提示

若本地 `outputs/` 中缺少 `README.md` 所列的部分 Parquet（例如阶段1 明细、阶段2 去重结果），可能是尚未重新跑完全部脚本、交付包未包含中间产物，或脚本输出路径曾调整。需要与清单完全一致时，请在项目根目录按顺序执行上述三条命令，并核对各脚本中的写出路径。

## 相关文档

- 交付文件逐项清单与命令：见 **`README.md`**
