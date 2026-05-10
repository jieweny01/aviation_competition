from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd


BASE_DIR = Path(".")
STAGE1_DIR = BASE_DIR / "stage1_outputs"
OUTPUT_DIR = BASE_DIR / "stage2_outputs"

IVA_OBSERVATION_PATH = STAGE1_DIR / "iva_observation_detail.parquet"


def ensure_output_dir() -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)


def infer_terminal(device_id: Any, terminal: Any) -> str:
    if isinstance(terminal, str) and terminal.strip():
        return terminal.strip()

    dev = str(device_id or "")
    if dev.startswith("T1") or dev.startswith("S1"):
        return "T1"
    if dev.startswith("T2") or dev.startswith("S2"):
        return "T2"

    # Gate-like names such as H184, G149 are usually boarding gate points.
    if re.match(r"^[A-Z]\d{2,3}", dev):
        return "UNKNOWN_GATE_AREA"

    return "UNKNOWN"


def infer_business_scene(device_id: Any) -> str:
    dev = str(device_id or "")
    if "安检" in dev:
        return "security"
    if "转盘" in dev:
        return "baggage_claim"
    if "登机口" in dev:
        return "boarding_gate"
    if "中转" in dev:
        return "transfer"
    if "到达" in dev:
        return "arrival"
    if "岛" in dev:
        return "checkin"
    if "走道" in dev or "通道" in dev:
        return "corridor"
    if "柜台" in dev:
        return "counter"
    return "unknown"


def infer_scene_cn(scene: str) -> str:
    names = {
        "security": "安检",
        "baggage_claim": "行李转盘",
        "boarding_gate": "登机口",
        "transfer": "中转",
        "arrival": "到达",
        "checkin": "值机岛/办票区",
        "corridor": "走道/通道",
        "counter": "柜台",
        "unknown": "其他/未识别",
    }
    return names.get(scene, "其他/未识别")


def infer_area_label(device_id: Any, area: Any, scene: str) -> str:
    if isinstance(area, str) and area.strip():
        return area.strip()

    dev = str(device_id or "")

    if scene == "checkin":
        match = re.search(r"([A-Z])岛", dev)
        if match:
            return f"{match.group(1)}岛"
    if scene == "baggage_claim":
        match = re.search(r"(\d+)号转盘", dev)
        if match:
            return f"{match.group(1)}号转盘"
    if scene == "boarding_gate":
        match = re.search(r"([A-Z]\d{2,3})", dev)
        if match:
            return match.group(1)
    if scene == "security":
        if "国际" in dev:
            return "国际安检"
        if "国内" in dev:
            return "国内安检"
        return "安检"
    if scene == "arrival":
        if "国际" in dev:
            return "国际到达"
        if "国内" in dev:
            return "国内到达"
        return "到达"
    if scene == "transfer":
        return "中转"
    if scene == "corridor":
        return "走道/通道"
    if scene == "counter":
        return "柜台"

    return "未识别"


def make_area_id(terminal_final: str, business_scene: str, area_label: str) -> str:
    raw = f"{terminal_final}_{business_scene}_{area_label}"
    return re.sub(r"\s+", "_", raw)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_device_dimension(df: pd.DataFrame) -> pd.DataFrame:
    records = []
    grouped = df.groupby("device_id", dropna=False)

    for device_id, g in grouped:
        first = g.iloc[0]
        terminal_final = infer_terminal(device_id, first.get("terminal"))
        business_scene = infer_business_scene(device_id)
        business_scene_cn = infer_scene_cn(business_scene)
        area_label = infer_area_label(device_id, first.get("area"), business_scene)
        area_id = make_area_id(terminal_final, business_scene, area_label)

        terminal_non_null = int(g["terminal"].notna().sum())
        area_non_null = int(g["area"].notna().sum())

        records.append(
            {
                "device_id": device_id,
                "device_name": first.get("device_name"),
                "terminal_source": first.get("terminal"),
                "area_source": first.get("area"),
                "terminal": terminal_final,
                "business_scene": business_scene,
                "business_scene_cn": business_scene_cn,
                "area_label": area_label,
                "area_id": area_id,
                "observation_count_raw": int(len(g)),
                "first_write_time": g["write_time"].min(),
                "last_write_time": g["write_time"].max(),
                "actual_num_mean": round(float(g["actual_num"].mean()), 4),
                "actual_num_max": int(g["actual_num"].max()),
                "terminal_source_non_null_count": terminal_non_null,
                "area_source_non_null_count": area_non_null,
                "mapping_method": "source_field" if terminal_non_null or area_non_null else "device_id_rule",
            }
        )

    return pd.DataFrame(records).sort_values(["terminal", "business_scene", "area_label", "device_id"])


def deduplicate_observations(df: pd.DataFrame, dim: pd.DataFrame) -> pd.DataFrame:
    # Keep max ActualNum when the same device/time is reported more than once.
    # This avoids double-counting duplicated PicURL/IP reports while retaining the stronger observation.
    idx = df.groupby(["device_id", "write_time"], dropna=False)["actual_num"].idxmax()
    dedup = df.loc[idx].copy()

    dim_cols = [
        "device_id",
        "terminal",
        "business_scene",
        "business_scene_cn",
        "area_label",
        "area_id",
        "mapping_method",
    ]
    dedup = dedup.merge(dim[dim_cols], on="device_id", how="left", suffixes=("", "_mapped"))
    dedup = dedup.drop(columns=["dedup_key", "raw_json"], errors="ignore")
    return dedup.sort_values(["write_time", "device_id"])


def aggregate_timeslice(dedup: pd.DataFrame, freq: str) -> pd.DataFrame:
    working = dedup.copy()
    working["time_slice"] = working["write_time"].dt.floor(freq)
    working["is_nonzero"] = working["actual_num"] > 0

    grouped = (
        working.groupby(["time_slice", "terminal", "business_scene", "business_scene_cn", "area_label", "area_id"], dropna=False)
        .agg(
            actual_flow=("actual_num", "sum"),
            actual_num_mean=("actual_num", "mean"),
            actual_num_max=("actual_num", "max"),
            device_count=("device_id", "nunique"),
            observation_count=("actual_num", "size"),
            nonzero_device_count=("is_nonzero", "sum"),
        )
        .reset_index()
    )
    grouped["actual_num_mean"] = grouped["actual_num_mean"].round(4)
    grouped["freq"] = freq
    return grouped.sort_values(["time_slice", "terminal", "business_scene", "area_label"])


def main() -> None:
    ensure_output_dir()

    df = pd.read_parquet(IVA_OBSERVATION_PATH)
    df["write_time"] = pd.to_datetime(df["write_time"], errors="coerce")
    df["actual_num"] = pd.to_numeric(df["actual_num"], errors="coerce").fillna(0).astype(int)

    dim = build_device_dimension(df)
    dedup = deduplicate_observations(df, dim)
    ts_5min = aggregate_timeslice(dedup, "5min")
    ts_15min = aggregate_timeslice(dedup, "15min")

    dim.to_csv(OUTPUT_DIR / "dim_device_area.csv", index=False, encoding="utf-8-sig")
    dedup.to_parquet(OUTPUT_DIR / "iva_observation_dedup.parquet", index=False)
    ts_5min.to_parquet(OUTPUT_DIR / "fact_area_timeslice_5min.parquet", index=False)
    ts_15min.to_parquet(OUTPUT_DIR / "fact_area_timeslice_15min.parquet", index=False)
    ts_5min.to_csv(OUTPUT_DIR / "fact_area_timeslice_5min.csv", index=False, encoding="utf-8-sig")
    ts_15min.to_csv(OUTPUT_DIR / "fact_area_timeslice_15min.csv", index=False, encoding="utf-8-sig")

    summary = {
        "raw_observations": int(len(df)),
        "dedup_observations": int(len(dedup)),
        "removed_duplicates": int(len(df) - len(dedup)),
        "device_count": int(dim["device_id"].nunique(dropna=True)),
        "area_count": int(dim["area_id"].nunique(dropna=True)),
        "business_scene_counts": dim["business_scene_cn"].value_counts().to_dict(),
        "terminal_counts": dim["terminal"].value_counts().to_dict(),
        "timeslice_5min_rows": int(len(ts_5min)),
        "timeslice_15min_rows": int(len(ts_15min)),
        "time_min": str(dedup["write_time"].min()),
        "time_max": str(dedup["write_time"].max()),
    }
    write_json(OUTPUT_DIR / "stage2_summary.json", summary)

    print("Stage 2 outputs written to:", OUTPUT_DIR.resolve())


if __name__ == "__main__":
    main()
