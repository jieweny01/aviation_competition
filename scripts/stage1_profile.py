from __future__ import annotations

import csv
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd


BASE_DIR = Path(".")
OUTPUT_DIR = BASE_DIR / "stage1_outputs"

RAW_DATA_DIR = BASE_DIR / "raw_data"

FIS_PATH = RAW_DATA_DIR / "fis.csv"
IVA_PATH = RAW_DATA_DIR / "iva.csv"


def ensure_output_dir() -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)


def parse_dt(value: Any) -> pd.Timestamp | pd.NaT:
    if value in (None, ""):
        return pd.NaT
    try:
        return pd.to_datetime(str(value), format="%Y-%m-%d %H:%M:%S", errors="coerce")
    except Exception:
        return pd.NaT


def parse_date(value: Any) -> pd.Timestamp | pd.NaT:
    if value in (None, ""):
        return pd.NaT
    try:
        return pd.to_datetime(str(value), format="%Y-%m-%d", errors="coerce")
    except Exception:
        return pd.NaT


def safe_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except Exception:
        return None


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def flatten_dict(prefix: str, payload: dict[str, Any], out: dict[str, Any]) -> None:
    for key, value in payload.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flatten_dict(full_key, value, out)
        else:
            out[full_key] = value


def field_dictionary_to_df(counter: Counter[str]) -> pd.DataFrame:
    rows = [{"field_name": key, "non_null_count": value} for key, value in sorted(counter.items())]
    return pd.DataFrame(rows)


def percent(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return round(numerator / denominator * 100.0, 4)


@dataclass
class FisProfile:
    messages: pd.DataFrame
    flights: pd.DataFrame
    field_counts: Counter[str]
    summary: dict[str, Any]


@dataclass
class IvaProfile:
    messages: pd.DataFrame
    observations: pd.DataFrame
    field_counts: Counter[str]
    summary: dict[str, Any]


def profile_fis() -> FisProfile:
    message_rows: list[dict[str, Any]] = []
    flight_rows: list[dict[str, Any]] = []
    field_counts: Counter[str] = Counter()

    operation_counts: Counter[str] = Counter()
    message_type_counts: Counter[str] = Counter()
    direction_counts: Counter[str] = Counter()
    terminal_counts: Counter[str] = Counter()
    scheduled_date_counts: Counter[str] = Counter()

    min_message_time = pd.NaT
    max_message_time = pd.NaT
    min_sched_dt = pd.NaT
    max_sched_dt = pd.NaT

    loaddata_messages = 0
    resource_messages = 0
    unique_flight_keys: Counter[tuple[Any, Any, Any]] = Counter()

    passenger_fields = [
        "TotalPassengers",
        "CheckInPassengerCount",
        "SecurityCheckPassengerCount",
        "OnboardPassengerCount",
        "BaggageNumber",
        "BaggageWeight",
    ]
    passenger_counts: Counter[str] = Counter()

    with FIS_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            content = json.loads(row["content"])
            sys_info = content.get("SysInfo", {})
            flight_info = content.get("FlightInfo", {})
            primary = flight_info.get("PrimaryKey", {})
            flight_data = flight_info.get("FlightData", {})
            resource = flight_info.get("ResourceData", {})
            load = flight_info.get("LoadData", {})

            flat_fields: dict[str, Any] = {}
            flatten_dict("SysInfo", sys_info, flat_fields)
            flatten_dict("FlightInfo.PrimaryKey", primary, flat_fields)
            flatten_dict("FlightInfo.FlightData", flight_data, flat_fields)
            flatten_dict("FlightInfo.ResourceData", resource, flat_fields)
            flatten_dict("FlightInfo.LoadData", load, flat_fields)
            for key, value in flat_fields.items():
                if value not in (None, ""):
                    field_counts[key] += 1

            msg_time = parse_dt(sys_info.get("MessageTime"))
            sched_dt = parse_dt(flight_data.get("FlightScheduledDateTime"))
            sched_date = primary.get("FlightScheduledDate")

            if pd.notna(msg_time):
                min_message_time = msg_time if pd.isna(min_message_time) or msg_time < min_message_time else min_message_time
                max_message_time = msg_time if pd.isna(max_message_time) or msg_time > max_message_time else max_message_time
            if pd.notna(sched_dt):
                min_sched_dt = sched_dt if pd.isna(min_sched_dt) or sched_dt < min_sched_dt else min_sched_dt
                max_sched_dt = sched_dt if pd.isna(max_sched_dt) or sched_dt > max_sched_dt else max_sched_dt

            op = sys_info.get("OperationMode", "")
            msg_type = sys_info.get("MessageType", "")
            direction = primary.get("FlightDirection", "")
            terminal = resource.get("FlightTerminalID", "")

            operation_counts[op] += 1
            message_type_counts[msg_type] += 1
            direction_counts[direction] += 1
            terminal_counts[terminal] += 1
            scheduled_date_counts[str(sched_date)] += 1

            flight_key = (
                primary.get("FlightScheduledDate"),
                primary.get("FlightIdentity"),
                primary.get("FlightDirection"),
            )
            unique_flight_keys[flight_key] += 1

            if load:
                loaddata_messages += 1
            if resource:
                resource_messages += 1

            for field in passenger_fields:
                if load.get(field) not in (None, ""):
                    passenger_counts[field] += 1

            message_rows.append(
                {
                    "message_id": row["message_id"],
                    "message_time": msg_time,
                    "message_type": msg_type,
                    "operation_mode": op,
                    "source": sys_info.get("Source"),
                    "station": sys_info.get("Station"),
                    "raw_id": row["id"],
                }
            )

            flight_rows.append(
                {
                    "message_id": row["message_id"],
                    "message_time": msg_time,
                    "flight_key": "|".join(str(x or "") for x in flight_key),
                    "flight_scheduled_date": parse_date(primary.get("FlightScheduledDate")),
                    "flight_identity": primary.get("FlightIdentity"),
                    "flight_direction": direction,
                    "flight_route": primary.get("FlightRoute"),
                    "base_airport_iata": primary.get("BaseAirportIATACode"),
                    "base_airport_icao": primary.get("BaseAirportICAOCode"),
                    "flight_scheduled_datetime": sched_dt,
                    "airline_iata_code": flight_data.get("AirlineIATACode"),
                    "airline_icao_code": flight_data.get("AirlineICAOCode"),
                    "airline_cn": flight_data.get("AirlineCN"),
                    "aircraft_iata_code": flight_data.get("AircraftIATACode"),
                    "aircraft_icao_code": flight_data.get("AircraftICAOCode"),
                    "flight_country_type": flight_data.get("FlightCountryType"),
                    "flight_status": flight_data.get("FlightStatus"),
                    "flight_status_cn": flight_data.get("FlightStatusCN"),
                    "operation_status": flight_data.get("OperationStatus"),
                    "operation_status_cn": flight_data.get("OperationStatusCN"),
                    "flight_terminal_id": resource.get("FlightTerminalID"),
                    "concourse": resource.get("Concourse"),
                    "gates": resource.get("Gates"),
                    "stand_id": resource.get("StandID"),
                    "current_stand_id": resource.get("CurrentStandID"),
                    "total_passengers": safe_int(load.get("TotalPassengers")),
                    "checkin_passenger_count": safe_int(load.get("CheckInPassengerCount")),
                    "securitycheck_passenger_count": safe_int(load.get("SecurityCheckPassengerCount")),
                    "onboard_passenger_count": safe_int(load.get("OnboardPassengerCount")),
                    "baggage_number": safe_int(load.get("BaggageNumber")),
                    "baggage_weight": safe_int(load.get("BaggageWeight")),
                    "raw_json": row["content"],
                }
            )

    messages_df = pd.DataFrame(message_rows)
    flights_df = pd.DataFrame(flight_rows)

    key_message_counts = sorted(unique_flight_keys.values())
    p50 = key_message_counts[len(key_message_counts) // 2] if key_message_counts else 0
    p95_index = max(0, math.ceil(len(key_message_counts) * 0.95) - 1) if key_message_counts else 0
    p95 = key_message_counts[p95_index] if key_message_counts else 0

    summary = {
        "row_count": len(messages_df),
        "message_time_min": str(min_message_time),
        "message_time_max": str(max_message_time),
        "flight_scheduled_datetime_min": str(min_sched_dt),
        "flight_scheduled_datetime_max": str(max_sched_dt),
        "message_types": dict(message_type_counts),
        "operation_modes": dict(operation_counts),
        "directions": dict(direction_counts),
        "terminals_top": terminal_counts.most_common(10),
        "scheduled_dates_top": scheduled_date_counts.most_common(10),
        "unique_flight_keys": len(unique_flight_keys),
        "messages_per_flight_key_p50": p50,
        "messages_per_flight_key_p95": p95,
        "messages_per_flight_key_max": max(key_message_counts) if key_message_counts else 0,
        "resource_messages": resource_messages,
        "loaddata_messages": loaddata_messages,
        "passenger_field_non_null_counts": dict(passenger_counts),
    }

    return FisProfile(messages=messages_df, flights=flights_df, field_counts=field_counts, summary=summary)


def profile_iva() -> IvaProfile:
    message_rows: list[dict[str, Any]] = []
    observation_rows: list[dict[str, Any]] = []
    field_counts: Counter[str] = Counter()

    operation_counts: Counter[str] = Counter()
    message_type_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    terminal_counts: Counter[str] = Counter()
    area_counts: Counter[str] = Counter()
    category_counts: Counter[str] = Counter()

    min_message_time = pd.NaT
    max_message_time = pd.NaT
    min_write_time = pd.NaT
    max_write_time = pd.NaT

    device_counter: Counter[str] = Counter()
    actual_values: list[int] = []
    duplicate_device_write = 0
    unique_device_write_seen: set[tuple[str | None, str | None]] = set()
    obs_per_message: list[int] = []

    def infer_scene(device_id: str | None) -> str:
        dev = device_id or ""
        if "安检" in dev:
            return "安检"
        if "转盘" in dev:
            return "行李转盘"
        if "登机口" in dev:
            return "登机口"
        if "中转" in dev:
            return "中转"
        if "到达" in dev:
            return "到达"
        if "岛" in dev:
            return "值机岛/办票区"
        if "走道" in dev or "通道" in dev:
            return "走道/通道"
        if "柜台" in dev:
            return "柜台"
        return "其他/未识别"

    with IVA_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            content = json.loads(row["content"])
            sys_info = content.get("SysInfo", {})
            pop_density_info = content.get("POPDensityInfo", {})
            observations = pop_density_info.get("POPDensity", []) or []

            flat_fields: dict[str, Any] = {}
            flatten_dict("SysInfo", sys_info, flat_fields)
            for key, value in flat_fields.items():
                if value not in (None, ""):
                    field_counts[key] += 1

            msg_time = parse_dt(sys_info.get("MessageTime"))
            if pd.notna(msg_time):
                min_message_time = msg_time if pd.isna(min_message_time) or msg_time < min_message_time else min_message_time
                max_message_time = msg_time if pd.isna(max_message_time) or msg_time > max_message_time else max_message_time

            op = sys_info.get("OperationMode", "")
            msg_type = sys_info.get("MessageType", "")
            source = sys_info.get("Source", "")

            operation_counts[op] += 1
            message_type_counts[msg_type] += 1
            source_counts[source] += 1
            obs_per_message.append(len(observations))

            message_rows.append(
                {
                    "message_id": row["message_id"],
                    "message_time": msg_time,
                    "message_type": msg_type,
                    "operation_mode": op,
                    "source": source,
                    "station": sys_info.get("Station"),
                    "observation_count": len(observations),
                    "raw_id": row["id"],
                }
            )

            for item in observations:
                item_fields: dict[str, Any] = {}
                flatten_dict("POPDensityInfo.POPDensity", item, item_fields)
                for key, value in item_fields.items():
                    if value not in (None, ""):
                        field_counts[key] += 1

                device_id = item.get("DeviceID")
                write_time_str = item.get("WriteTime")
                write_time = parse_dt(write_time_str)
                actual_num = safe_int(item.get("ActualNum"))
                terminal = item.get("Terminal")
                area = item.get("Area")
                scene = infer_scene(device_id)

                if pd.notna(write_time):
                    min_write_time = write_time if pd.isna(min_write_time) or write_time < min_write_time else min_write_time
                    max_write_time = write_time if pd.isna(max_write_time) or write_time > max_write_time else max_write_time

                device_counter[str(device_id)] += 1
                terminal_counts[str(terminal or "")] += 1
                area_counts[str(area or "")] += 1
                category_counts[scene] += 1

                if actual_num is not None:
                    actual_values.append(actual_num)

                dedup_key = (device_id, write_time_str)
                if dedup_key in unique_device_write_seen:
                    duplicate_device_write += 1
                else:
                    unique_device_write_seen.add(dedup_key)

                observation_rows.append(
                    {
                        "message_id": row["message_id"],
                        "message_time": msg_time,
                        "device_id": device_id,
                        "device_name": item.get("DeviceName"),
                        "terminal": terminal,
                        "area": area,
                        "write_time": write_time,
                        "actual_num": actual_num,
                        "pic_url": item.get("PicURL"),
                        "scene_guess": scene,
                        "dedup_key": f"{device_id}|{write_time_str}",
                        "raw_json": json.dumps(item, ensure_ascii=False),
                    }
                )

    messages_df = pd.DataFrame(message_rows)
    observations_df = pd.DataFrame(observation_rows)

    actual_values_sorted = sorted(actual_values)
    zero_count = sum(1 for x in actual_values_sorted if x == 0)

    def quantile(p: float) -> int:
        if not actual_values_sorted:
            return 0
        idx = max(0, min(len(actual_values_sorted) - 1, math.ceil(len(actual_values_sorted) * p) - 1))
        return actual_values_sorted[idx]

    summary = {
        "row_count": len(messages_df),
        "observation_count": len(observations_df),
        "message_time_min": str(min_message_time),
        "message_time_max": str(max_message_time),
        "write_time_min": str(min_write_time),
        "write_time_max": str(max_write_time),
        "message_types": dict(message_type_counts),
        "operation_modes": dict(operation_counts),
        "sources": dict(source_counts),
        "unique_devices": int(observations_df["device_id"].nunique(dropna=True)),
        "unique_device_write": len(unique_device_write_seen),
        "duplicate_device_write": duplicate_device_write,
        "duplicate_device_write_rate_pct": percent(duplicate_device_write, len(observations_df)),
        "terminal_counts_top": terminal_counts.most_common(10),
        "area_counts_top": area_counts.most_common(10),
        "scene_guess_counts": category_counts.most_common(),
        "obs_per_message_mean": round(sum(obs_per_message) / len(obs_per_message), 2) if obs_per_message else 0,
        "obs_per_message_median": float(pd.Series(obs_per_message).median()) if obs_per_message else 0,
        "actual_num_mean": round(sum(actual_values_sorted) / len(actual_values_sorted), 4) if actual_values_sorted else 0,
        "actual_num_median": quantile(0.5),
        "actual_num_p95": quantile(0.95),
        "actual_num_max": max(actual_values_sorted) if actual_values_sorted else 0,
        "actual_num_zero_rate_pct": percent(zero_count, len(actual_values_sorted)),
        "terminal_missing_pct": percent(int((observations_df["terminal"].fillna("") == "").sum()), len(observations_df)),
        "area_missing_pct": percent(int((observations_df["area"].fillna("") == "").sum()), len(observations_df)),
    }

    return IvaProfile(messages=messages_df, observations=observations_df, field_counts=field_counts, summary=summary)


def build_field_dictionary(fis: FisProfile, iva: IvaProfile) -> pd.DataFrame:
    rows = []
    for field_name, count in sorted(fis.field_counts.items()):
        rows.append({"dataset": "FIS", "field_name": field_name, "non_null_count": count})
    for field_name, count in sorted(iva.field_counts.items()):
        rows.append({"dataset": "IVA", "field_name": field_name, "non_null_count": count})
    return pd.DataFrame(rows)


def main() -> None:
    ensure_output_dir()

    fis = profile_fis()
    iva = profile_iva()

    fis.messages.to_parquet(OUTPUT_DIR / "fis_message_detail.parquet", index=False)
    fis.flights.to_parquet(OUTPUT_DIR / "fis_flight_detail.parquet", index=False)
    iva.messages.to_parquet(OUTPUT_DIR / "iva_message_detail.parquet", index=False)
    iva.observations.to_parquet(OUTPUT_DIR / "iva_observation_detail.parquet", index=False)

    field_dict_df = build_field_dictionary(fis, iva)
    field_dict_df.to_csv(OUTPUT_DIR / "field_dictionary.csv", index=False, encoding="utf-8-sig")

    field_dictionary_to_df(fis.field_counts).to_csv(OUTPUT_DIR / "fis_field_coverage.csv", index=False, encoding="utf-8-sig")
    field_dictionary_to_df(iva.field_counts).to_csv(OUTPUT_DIR / "iva_field_coverage.csv", index=False, encoding="utf-8-sig")

    write_json(OUTPUT_DIR / "fis_profile_summary.json", fis.summary)
    write_json(OUTPUT_DIR / "iva_profile_summary.json", iva.summary)

    print("Stage 1 outputs written to:", OUTPUT_DIR.resolve())


if __name__ == "__main__":
    main()
