# 数据处理及特征构建

## 目录说明

| 目录 | 内容 |
| `raw_data/` | 原始输入数据 `fis.csv`、`iva.csv` |
| `scripts/` | 数据解析、区域聚合、航班特征融合脚本 |
| `outputs/stage1_data_profile/` | FIS/IVA 解析明细、字段覆盖率、数据剖面 |
| `outputs/stage2_area_timeslice/` | 点位区域映射、IVA 去重结果、5/15 分钟区域客流时间片 |
| `outputs/stage3_feature_dataset/` | 航班快照、航班时间片特征、最终特征融合数据集 |

## 核心交付文件

### 阶段1：数据解析与剖面

| 文件 | 说明 |
|---|---|
| `outputs/stage1_data_profile/fis_message_detail.parquet` | FIS 消息级解析明细 |
| `outputs/stage1_data_profile/fis_flight_detail.parquet` | FIS 航班级解析明细 |
| `outputs/stage1_data_profile/iva_message_detail.parquet` | IVA 消息级解析明细 |
| `outputs/stage1_data_profile/iva_observation_detail.parquet` | IVA 点位观测明细 |
| `outputs/stage1_data_profile/field_dictionary.csv` | 字段字典 |
| `outputs/stage1_data_profile/fis_field_coverage.csv` | FIS 字段覆盖率 |
| `outputs/stage1_data_profile/iva_field_coverage.csv` | IVA 字段覆盖率 |
| `outputs/stage1_data_profile/fis_profile_summary.json` | FIS 数据剖面摘要 |
| `outputs/stage1_data_profile/iva_profile_summary.json` | IVA 数据剖面摘要 |

### 阶段2：区域映射与时间片聚合

| 文件 | 说明 |
|---|---|
| `outputs/stage2_area_timeslice/dim_device_area.csv` | DeviceID 到航站楼、业务区域、区域ID的映射表 |
| `outputs/stage2_area_timeslice/iva_observation_dedup.parquet` | IVA 点位观测去重结果 |
| `outputs/stage2_area_timeslice/fact_area_timeslice_5min.csv` | 5 分钟区域客流时间片 |
| `outputs/stage2_area_timeslice/fact_area_timeslice_15min.csv` | 15 分钟区域客流时间片 |
| `outputs/stage2_area_timeslice/stage2_summary.json` | 阶段2处理摘要 |

### 阶段3：FIS航班特征融合与建模数据集

| 文件 | 说明 |
|---|---|
| `outputs/stage3_feature_dataset/fact_flight_snapshot.csv` | FIS 航班快照表 |
| `outputs/stage3_feature_dataset/feature_flight_timeslice_5min.csv` | 5 分钟航班时间片特征 |
| `outputs/stage3_feature_dataset/feature_flight_timeslice_15min.csv` | 15 分钟航班时间片特征 |
| `outputs/stage3_feature_dataset/model_dataset_5min.csv` | 5 分钟粒度最终特征融合数据集 |
| `outputs/stage3_feature_dataset/model_dataset_15min.csv` | 15 分钟粒度最终特征融合数据集 |
| `outputs/stage3_feature_dataset/stage3_summary.json` | 阶段3处理摘要 |

## 运行顺序

在项目根目录下依次运行：

```bash
python -X utf8 scripts/stage1_profile.py
python -X utf8 scripts/stage2_area_timeslice.py
python -X utf8 scripts/stage3_flight_features.py
```
