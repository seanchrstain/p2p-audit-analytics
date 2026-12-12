from pathlib import Path

import pandas as pd
import yaml

import p2p_controls as pc

ROOT = Path(__file__).resolve().parent

LOG_COLUMNS = ["key", "case_id", "test", "test_name", "severity", "detail",
               "vendor", "spend_area", "value_eur",
               "first_flagged", "last_seen", "status", "resolved_on"]


def load_config():
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def month_end(month):
    # Last moment of the month, e.g. "2018-03" -> 2018-03-31 23:59:59 UTC
    start = pd.Timestamp(month + "-01", tz="UTC")
    return start + pd.offsets.MonthEnd(1) + pd.Timedelta(hours=23, minutes=59, seconds=59)


def clean_history(history, cfg):
    # Keep only PO items that started on or after the monitoring start date
    start = pd.Timestamp(cfg["monitoring"]["start"], tz="UTC")
    first_event = history.groupby(pc.CASE)[pc.TS].min()
    keep = first_event[first_event >= start].index
    return history[history[pc.CASE].isin(keep)]


def check_data_quality(batch, cfg, as_of, month):
    # Check the incoming batch before it is added to the history
    start = pd.Timestamp(cfg["monitoring"]["start"], tz="UTC")

    # Check 1: events missing a case ID, activity name or date
    missing = batch[[pc.CASE, pc.ACT, pc.TS]].isna().any(axis=1)

    # Check 2: events dated before monitoring started (e.g. 1948)
    too_early = batch[pc.TS] < start

    # Check 3: events dated after this run's date (future-dated)
    future = batch[pc.TS] > as_of

    # Check 4: identical events (same item, activity, minute, user and value)
    duplicates = batch.duplicated()
    money_step = batch[pc.ACT].isin(["Record Invoice Receipt", "Clear Invoice"])

    results = [
        {"month": month, "check": "Missing case, activity or date", "rows": int(missing.sum()),
         "action": "Quarantined"},
        {"month": month, "check": "Dated before monitoring start", "rows": int(too_early.sum()),
         "action": "Kept; item excluded by scope rule"},
        {"month": month, "check": "Dated after run date", "rows": int(future.sum()),
         "action": "Quarantined"},
        {"month": month, "check": "Identical invoice or payment event", "rows": int((duplicates & money_step).sum()),
         "action": "Reported for review (possible double posting)"},
        {"month": month, "check": "Identical event, other steps", "rows": int((duplicates & ~money_step).sum()),
         "action": "Reported only (likely partial deliveries or batch postings)"},
    ]

    # Missing and future-dated events are set aside instead of being added to the history
    bad = missing | future
    return batch[~bad], batch[bad], pd.DataFrame(results)


def run_tests(df, cfg, as_of):
    # Run all five tests and keep only real exceptions (not timing)
    steps = pc.build_steps(df)
    results = [
        pc.test_t1_paid_before_gr(steps, cfg),
        pc.test_t2_price_change_after_invoice(df, steps, cfg),
        pc.test_t3_segregation_of_duties(df, steps, cfg),
        pc.test_t4_extra_invoices(df, steps, cfg),
        pc.test_t5_gr_not_invoiced(df, steps, cfg, as_of),
    ]
    found = pd.concat(results, ignore_index=True)
    found = found[found["is_exception"]].copy()

    # A key that identifies the same exception from one month to the next
    # (T3 also includes the user and step pair, since one item can have several conflicts)
    keys = []
    for case_id, test, detail in zip(found["case_id"], found["test"], found["detail"]):
        if test == "T3":
            keys.append(f"{case_id}|{test}|{detail}")
        else:
            keys.append(f"{case_id}|{test}")
    found["key"] = keys
    return found


def update_log(log, found, cfg, as_of):
    auto_clear = cfg["monitoring"]["auto_clear_tests"]
    log = log.set_index("key")
    found = found.set_index("key")

    seen_again = log.index.intersection(found.index)
    new_keys = found.index.difference(log.index)
    gone = (log["status"] == "Open") & ~log.index.isin(found.index) & log["test"].isin(auto_clear)

    # 1. Found again: refresh the details and keep it open
    for col in ["severity", "detail", "value_eur"]:
        log.loc[seen_again, col] = found.loc[seen_again, col]
    log.loc[seen_again, "last_seen"] = as_of
    log.loc[seen_again, "status"] = "Open"
    log.loc[seen_again, "resolved_on"] = pd.NaT

    # 2. No longer found, and the test can clear itself: resolved
    log.loc[gone, "status"] = "Resolved"
    log.loc[gone, "resolved_on"] = as_of

    # 3. Found for the first time: add as new open exceptions
    new = found.loc[new_keys, ["case_id", "test", "test_name", "severity", "detail",
                               "vendor", "spend_area", "value_eur"]].copy()
    new["first_flagged"] = as_of
    new["last_seen"] = as_of
    new["status"] = "Open"
    new["resolved_on"] = pd.NaT

    log = pd.concat([log, new]).reset_index()
    for col in ["first_flagged", "last_seen", "resolved_on"]:
        log[col] = pd.to_datetime(log[col], utc=True)

    counts = {"new": len(new_keys), "resolved": int(gone.sum())}
    return log, counts


def add_ageing(log, cfg, as_of):
    # Days open, and how many monthly review cycles an open exception has been waiting
    m = cfg["monitoring"]
    end = log["resolved_on"].fillna(as_of)
    log["days_open"] = (end - log["first_flagged"]).dt.days

    flagged_month = log["first_flagged"].dt.year * 12 + log["first_flagged"].dt.month
    current_month = as_of.year * 12 + as_of.month
    log["cycles_open"] = current_month - flagged_month

    is_open = log["status"] == "Open"
    log["age_band"] = "Resolved"
    log.loc[is_open, "age_band"] = "Open"
    log.loc[is_open & (log["cycles_open"] >= m["overdue_cycles"]), "age_band"] = "Overdue"
    log.loc[is_open & (log["cycles_open"] >= m["escalate_cycles"]), "age_band"] = "Escalate"
    return log


def save_for_powerbi(log, path):
    # Power BI reads plain dates more easily than dates with a time zone
    out = log.copy()
    for col in ["first_flagged", "last_seen", "resolved_on"]:
        out[col] = out[col].dt.tz_localize(None)
    out.to_csv(path, index=False)


def run_month(month):
    cfg = load_config()
    batches = Path(cfg["paths"]["batches"])
    monitor = Path(cfg["paths"]["monitor"])
    monitor.mkdir(parents=True, exist_ok=True)

    history_file = monitor / "history.parquet"
    log_file = monitor / "exceptions_log.parquet"
    runs_file = monitor / "runs.csv"

    # Do not process the same month twice
    runs = pd.read_csv(runs_file, dtype={"month": str}) if runs_file.exists() else pd.DataFrame()
    if len(runs) and month in runs["month"].values:
        print(f"{month}: already processed, skipped")
        return

    as_of = month_end(month)

    # Step 1: receive the new batch and run data-quality checks on it
    batch = pd.read_parquet(batches / f"events_{month}.parquet")
    batch, quarantined, dq = check_data_quality(batch, cfg, as_of, month)
    quarantined_now = quarantined

    dq_file = monitor / "dq_log.csv"
    if dq_file.exists():
        dq = pd.concat([pd.read_csv(dq_file, dtype={"month": str}), dq], ignore_index=True)
    dq.to_csv(dq_file, index=False)

    quarantine_file = monitor / "quarantine.parquet"
    if len(quarantined):
        if quarantine_file.exists():
            quarantined = pd.concat([pd.read_parquet(quarantine_file), quarantined], ignore_index=True)
        quarantined.to_parquet(quarantine_file, index=False)

    # Step 2: add the checked batch to the history
    if history_file.exists():
        history = pd.concat([pd.read_parquet(history_file), batch], ignore_index=True)
    else:
        history = batch
    history.to_parquet(history_file, index=False)

    # Step 3: keep only PO items within the monitoring scope
    clean = clean_history(history, cfg)

    # Step 4: run all five tests
    found = run_tests(clean, cfg, as_of)

    # Step 5: update the exceptions log
    log = pd.read_parquet(log_file) if log_file.exists() else pd.DataFrame(columns=LOG_COLUMNS)
    log, counts = update_log(log, found, cfg, as_of)
    log = add_ageing(log, cfg, as_of)
    log.to_parquet(log_file, index=False)
    save_for_powerbi(log, monitor / "exceptions_log.csv")

    # Step 6: record a summary of this run
    summary = {
        "month": month,
        "as_of": as_of.strftime("%Y-%m-%d"),
        "events_received": len(batch) + len(quarantined_now),
        "events_quarantined": len(quarantined_now),
        "new": counts["new"],
        "resolved": counts["resolved"],
        "open": int((log["status"] == "Open").sum()),
        "overdue": int((log["age_band"] == "Overdue").sum()),
        "escalate": int((log["age_band"] == "Escalate").sum()),
    }
    runs = pd.concat([runs, pd.DataFrame([summary])], ignore_index=True)
    runs.to_csv(runs_file, index=False)

    print(f"{month}: {summary['new']:>6,} new | {summary['resolved']:>5,} resolved | "
          f"{summary['open']:>6,} open | {summary['overdue']:>5,} overdue | {summary['escalate']:>5,} escalate | "
          f"{summary['events_quarantined']:>3,} quarantined")


def run_all():
    # Process every monthly batch in date order
    cfg = load_config()
    for f in sorted(Path(cfg["paths"]["batches"]).glob("events_*.parquet")):
        run_month(f.stem.replace("events_", ""))


def reset():
    # Delete the monitoring results so the simulation can start again from scratch
    cfg = load_config()
    monitor = Path(cfg["paths"]["monitor"])
    for name in ["history.parquet", "exceptions_log.parquet", "exceptions_log.csv", "runs.csv",
                 "dq_log.csv", "quarantine.parquet"]:
        (monitor / name).unlink(missing_ok=True)
    print("Monitoring results cleared")


if __name__ == "__main__":
    run_all()
