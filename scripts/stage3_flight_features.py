from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd


BASE_DIR = Path(".")
STAGE1_DIR = BASE_DIR / "stage1_outputs"
STAGE2_DIR = BASE_DIR / "stage2_outputs"
OUTPUT_DIR = BASE_DIR / "stage3_outputs"

FIS_DETAIL_PATH = STAGE1_DIR / "fis_flight_detail.parquet"
AREA_5MIN_PATH = STAGE2_DIR / "fact_area_timeslice_5min.parquet"
AREA_15MIN_PATH = STAGE2_DIR / "fact_area_timeslice_15min.parquet"


SNAPSHOT_FIELDS = [
    "flight_key",
    "flight_scheduled_date",
    "flight_identity",
    "flight_direction",
    "flight_route",
    "base_airport_iata",
    "base_airport_icao",
    "flight_scheduled_datetime",
    "airline_iata_code",
    "airline_icao_code",
    "airline_cn",
    "aircraft_iata_code",
    "aircraft_icao_code",
    "flight_country_type",
    "flight_status",
    "flight_status_cn",
    "operation_status",
    "operation_status_cn",
    "flight_terminal_id",
    "concourse",
    "gates",
    "stand_id",
    "current_stand_id",
    "total_passengers",
    "checkin_passenger_count",
    "securitycheck_passenger_count",
    "onboard_passenger_count",
    "baggage_number",
    "baggage_weight",
]


NUMERIC_PASSENGER_FIELDS = [
    "total_passengers",
    "checkin_passenger_count",
    "securitycheck_passenger_count",
    "onboard_passenger_count",
    "baggage_number",
    "baggage_weight",
]


def ensure_output_dir() -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_terminal(value: Any) -> str:
    if isinstance(value, str) and value.strip() in {"T1", "T2", "S1", "S2"}:
        value = value.strip()
        if value == "S1":
            return "T1"
        if value == "S2":
            return "T2"
        return value
    return "UNKNOWN"


def build_flight_snapshot(fis: pd.DataFrame) -> pd.DataFrame:
    fis = fis.copy()
    fis = fis.sort_values(["flight_key", "message_time"])

    rows: list[dict[str, Any]] = []
    for flight_key, g in fis.groupby("flight_key", sort=False):
        row: dict[str, Any] = {"flight_key": flight_key}
        row["first_message_time"] = g["message_time"].min()
        row["last_message_time"] = g["message_time"].max()
        row["message_count"] = int(len(g))

        for field in SNAPSHOT_FIELDS:
            if field == "flight_key":
                continue
            non_null = g[field].dropna()
            if len(non_null) == 0:
                row[field] = None
            else:
                row[field] = non_null.iloc[-1]

        row["terminal_norm"] = normalize_terminal(row.get("flight_terminal_id"))
        rows.append(row)

    snapshot = pd.DataFrame(rows)

    for col in ["flight_scheduled_date", "flight_scheduled_datetime", "first_message_time", "last_message_time"]:
        snapshot[col] = pd.to_datetime(snapshot[col], errors="coerce")
    for col in NUMERIC_PASSENGER_FIELDS:
        snapshot[col] = pd.to_numeric(snapshot[col], errors="coerce")

    return snapshot.sort_values(["flight_scheduled_datetime", "flight_key"])


def aggregate_flight_features(snapshot: pd.DataFrame, freq: str) -> pd.DataFrame:
    flights = snapshot.copy()
    flights = flights[pd.notna(flights["flight_scheduled_datetime"])].copy()
    flights["time_slice"] = flights["flight_scheduled_datetime"].dt.floor(freq)
    flights["is_arrival"] = flights["flight_direction"].eq("A")
    flights["is_departure"] = flights["flight_direction"].eq("D")
    flights["is_domestic"] = flights["flight_country_type"].eq("D")
    flights["is_international"] = flights["flight_country_type"].isin(["I", "R", "M"])
    flights["is_cancelled"] = flights["operation_status"].eq("CNCL") | flights["flight_status"].eq("X")
    flights["is_delayed"] = flights["operation_status"].eq("DELAY")

    for col in NUMERIC_PASSENGER_FIELDS:
        flights[col] = flights[col].fillna(0)

    grouped = (
        flights.groupby(["time_slice", "terminal_norm"], dropna=False)
        .agg(
            flight_count=("flight_key", "nunique"),
            arrival_flight_count=("is_arrival", "sum"),
            departure_flight_count=("is_departure", "sum"),
            domestic_flight_count=("is_domestic", "sum"),
            international_flight_count=("is_international", "sum"),
            cancelled_flight_count=("is_cancelled", "sum"),
            delayed_flight_count=("is_delayed", "sum"),
            total_passengers_sum=("total_passengers", "sum"),
            checkin_passenger_sum=("checkin_passenger_count", "sum"),
            securitycheck_passenger_sum=("securitycheck_passenger_count", "sum"),
            onboard_passenger_sum=("onboard_passenger_count", "sum"),
            baggage_number_sum=("baggage_number", "sum"),
            baggage_weight_sum=("baggage_weight", "sum"),
        )
        .reset_index()
        .rename(columns={"terminal_norm": "terminal"})
    )

    grouped["freq"] = freq
    return grouped.sort_values(["time_slice", "terminal"])


def build_future_window_features(snapshot: pd.DataFrame, keys: pd.DataFrame, windows_minutes: list[int]) -> pd.DataFrame:
    flights = snapshot.copy()
    flights = flights[pd.notna(flights["flight_scheduled_datetime"])].copy()
    flights["is_arrival"] = flights["flight_direction"].eq("A")
    flights["is_departure"] = flights["flight_direction"].eq("D")
    flights["is_domestic"] = flights["flight_country_type"].eq("D")
    flights["is_international"] = flights["flight_country_type"].isin(["I", "R", "M"])
    flights["is_cancelled"] = flights["operation_status"].eq("CNCL") | flights["flight_status"].eq("X")
    flights["is_delayed"] = flights["operation_status"].eq("DELAY")
    for col in NUMERIC_PASSENGER_FIELDS:
        flights[col] = flights[col].fillna(0)

    feature_rows: list[dict[str, Any]] = []
    keys = keys[["time_slice", "terminal_join"]].drop_duplicates().copy()

    for key in keys.itertuples(index=False):
        time_slice = key.time_slice
        terminal = key.terminal_join
        row: dict[str, Any] = {"time_slice": time_slice, "terminal_join": terminal}
        terminal_flights = flights[flights["terminal_norm"].eq(terminal)]

        for window in windows_minutes:
            start = time_slice
            end = time_slice + pd.Timedelta(minutes=window)
            window_flights = terminal_flights[
                (terminal_flights["flight_scheduled_datetime"] >= start)
                & (terminal_flights["flight_scheduled_datetime"] < end)
            ]
            prefix = f"future_{window}m"
            row[f"{prefix}_flight_count"] = int(window_flights["flight_key"].nunique())
            row[f"{prefix}_arrival_flight_count"] = int(window_flights["is_arrival"].sum())
            row[f"{prefix}_departure_flight_count"] = int(window_flights["is_departure"].sum())
            row[f"{prefix}_domestic_flight_count"] = int(window_flights["is_domestic"].sum())
            row[f"{prefix}_international_flight_count"] = int(window_flights["is_international"].sum())
            row[f"{prefix}_cancelled_flight_count"] = int(window_flights["is_cancelled"].sum())
            row[f"{prefix}_delayed_flight_count"] = int(window_flights["is_delayed"].sum())
            row[f"{prefix}_total_passengers_sum"] = float(window_flights["total_passengers"].sum())
            row[f"{prefix}_checkin_passenger_sum"] = float(window_flights["checkin_passenger_count"].sum())
            row[f"{prefix}_securitycheck_passenger_sum"] = float(window_flights["securitycheck_passenger_count"].sum())
            row[f"{prefix}_onboard_passenger_sum"] = float(window_flights["onboard_passenger_count"].sum())
            row[f"{prefix}_baggage_number_sum"] = float(window_flights["baggage_number"].sum())
            row[f"{prefix}_baggage_weight_sum"] = float(window_flights["baggage_weight"].sum())

        feature_rows.append(row)

    return pd.DataFrame(feature_rows)


def scene_relevant_direction(scene: str) -> str:
    if scene in {"checkin", "security", "boarding_gate"}:
        return "departure"
    if scene in {"baggage_claim", "arrival"}:
        return "arrival"
    if scene == "transfer":
        return "both"
    return "both"


def add_scene_features(model_df: pd.DataFrame) -> pd.DataFrame:
    df = model_df.copy()

    direction = df["business_scene"].map(scene_relevant_direction)
    df["relevant_flight_count"] = df["flight_count"]
    df.loc[direction.eq("departure"), "relevant_flight_count"] = df.loc[direction.eq("departure"), "departure_flight_count"]
    df.loc[direction.eq("arrival"), "relevant_flight_count"] = df.loc[direction.eq("arrival"), "arrival_flight_count"]

    df["relevant_passenger_sum"] = df["total_passengers_sum"]
    departure_mask = direction.eq("departure")
    arrival_mask = direction.eq("arrival")
    df.loc[departure_mask, "relevant_passenger_sum"] = (
        df.loc[departure_mask, ["checkin_passenger_sum", "securitycheck_passenger_sum", "onboard_passenger_sum", "total_passengers_sum"]]
        .max(axis=1)
    )
    df.loc[arrival_mask, "relevant_passenger_sum"] = df.loc[arrival_mask, "total_passengers_sum"]

    for window in [15, 30, 60]:
        flight_col = f"future_{window}m_flight_count"
        arrival_col = f"future_{window}m_arrival_flight_count"
        departure_col = f"future_{window}m_departure_flight_count"
        passenger_col = f"future_{window}m_total_passengers_sum"
        checkin_col = f"future_{window}m_checkin_passenger_sum"
        security_col = f"future_{window}m_securitycheck_passenger_sum"
        onboard_col = f"future_{window}m_onboard_passenger_sum"
        if flight_col not in df.columns:
            continue

        relevant_flight_col = f"relevant_future_{window}m_flight_count"
        relevant_passenger_col = f"relevant_future_{window}m_passenger_sum"
        df[relevant_flight_col] = df[flight_col]
        df.loc[departure_mask, relevant_flight_col] = df.loc[departure_mask, departure_col]
        df.loc[arrival_mask, relevant_flight_col] = df.loc[arrival_mask, arrival_col]

        df[relevant_passenger_col] = df[passenger_col]
        df.loc[departure_mask, relevant_passenger_col] = (
            df.loc[departure_mask, [checkin_col, security_col, onboard_col, passenger_col]].max(axis=1)
        )
        df.loc[arrival_mask, relevant_passenger_col] = df.loc[arrival_mask, passenger_col]

    return df


def merge_area_and_flight(area_path: Path, flight_features: pd.DataFrame, snapshot: pd.DataFrame, freq: str) -> pd.DataFrame:
    area = pd.read_parquet(area_path)
    area["time_slice"] = pd.to_datetime(area["time_slice"], errors="coerce")
    area["terminal_join"] = area["terminal"].replace({"S1": "T1", "S2": "T2"})
    area.loc[~area["terminal_join"].isin(["T1", "T2"]), "terminal_join"] = "UNKNOWN"

    features = flight_features.copy()
    merged = area.merge(
        features,
        left_on=["time_slice", "terminal_join"],
        right_on=["time_slice", "terminal"],
        how="left",
        suffixes=("", "_flight"),
    )
    merged = merged.drop(columns=["terminal_flight"], errors="ignore")

    future_features = build_future_window_features(
        snapshot=snapshot,
        keys=area[["time_slice", "terminal_join"]],
        windows_minutes=[15, 30, 60],
    )
    merged = merged.merge(future_features, on=["time_slice", "terminal_join"], how="left")

    feature_cols = [
        "flight_count",
        "arrival_flight_count",
        "departure_flight_count",
        "domestic_flight_count",
        "international_flight_count",
        "cancelled_flight_count",
        "delayed_flight_count",
        "total_passengers_sum",
        "checkin_passenger_sum",
        "securitycheck_passenger_sum",
        "onboard_passenger_sum",
        "baggage_number_sum",
        "baggage_weight_sum",
    ]
    for window in [15, 30, 60]:
        prefix = f"future_{window}m"
        feature_cols.extend(
            [
                f"{prefix}_flight_count",
                f"{prefix}_arrival_flight_count",
                f"{prefix}_departure_flight_count",
                f"{prefix}_domestic_flight_count",
                f"{prefix}_international_flight_count",
                f"{prefix}_cancelled_flight_count",
                f"{prefix}_delayed_flight_count",
                f"{prefix}_total_passengers_sum",
                f"{prefix}_checkin_passenger_sum",
                f"{prefix}_securitycheck_passenger_sum",
                f"{prefix}_onboard_passenger_sum",
                f"{prefix}_baggage_number_sum",
                f"{prefix}_baggage_weight_sum",
            ]
        )
    for col in feature_cols:
        merged[col] = merged[col].fillna(0)

    merged["freq"] = freq
    merged = add_scene_features(merged)
    return merged.sort_values(["time_slice", "terminal", "business_scene", "area_label"])


def main() -> None:
    ensure_output_dir()

    fis = pd.read_parquet(FIS_DETAIL_PATH)
    for col in ["message_time", "flight_scheduled_date", "flight_scheduled_datetime"]:
        fis[col] = pd.to_datetime(fis[col], errors="coerce")

    snapshot = build_flight_snapshot(fis)
    flight_5min = aggregate_flight_features(snapshot, "5min")
    flight_15min = aggregate_flight_features(snapshot, "15min")
    model_5min = merge_area_and_flight(AREA_5MIN_PATH, flight_5min, snapshot, "5min")
    model_15min = merge_area_and_flight(AREA_15MIN_PATH, flight_15min, snapshot, "15min")

    snapshot.to_parquet(OUTPUT_DIR / "fact_flight_snapshot.parquet", index=False)
    snapshot.to_csv(OUTPUT_DIR / "fact_flight_snapshot.csv", index=False, encoding="utf-8-sig")

    flight_5min.to_parquet(OUTPUT_DIR / "feature_flight_timeslice_5min.parquet", index=False)
    flight_15min.to_parquet(OUTPUT_DIR / "feature_flight_timeslice_15min.parquet", index=False)
    flight_5min.to_csv(OUTPUT_DIR / "feature_flight_timeslice_5min.csv", index=False, encoding="utf-8-sig")
    flight_15min.to_csv(OUTPUT_DIR / "feature_flight_timeslice_15min.csv", index=False, encoding="utf-8-sig")

    model_5min.to_parquet(OUTPUT_DIR / "model_dataset_5min.parquet", index=False)
    model_15min.to_parquet(OUTPUT_DIR / "model_dataset_15min.parquet", index=False)
    model_5min.to_csv(OUTPUT_DIR / "model_dataset_5min.csv", index=False, encoding="utf-8-sig")
    model_15min.to_csv(OUTPUT_DIR / "model_dataset_15min.csv", index=False, encoding="utf-8-sig")

    summary = {
        "flight_snapshot_rows": int(len(snapshot)),
        "flight_5min_rows": int(len(flight_5min)),
        "flight_15min_rows": int(len(flight_15min)),
        "model_5min_rows": int(len(model_5min)),
        "model_15min_rows": int(len(model_15min)),
        "snapshot_terminal_counts": snapshot["terminal_norm"].value_counts().to_dict(),
        "snapshot_direction_counts": snapshot["flight_direction"].value_counts(dropna=False).to_dict(),
        "snapshot_time_min": str(snapshot["flight_scheduled_datetime"].min()),
        "snapshot_time_max": str(snapshot["flight_scheduled_datetime"].max()),
        "model_5min_time_min": str(model_5min["time_slice"].min()),
        "model_5min_time_max": str(model_5min["time_slice"].max()),
    }
    write_json(OUTPUT_DIR / "stage3_summary.json", summary)

    print("Stage 3 outputs written to:", OUTPUT_DIR.resolve())


if __name__ == "__main__":
    main()
