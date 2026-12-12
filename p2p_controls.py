import pandas as pd

CASE = "case:concept:name"
ACT = "concept:name"
TS = "time:timestamp"


def build_steps(df):
    # One row per PO item: first date of each activity, plus item info and value
    steps = df.pivot_table(index=CASE, columns=ACT, values=TS, aggfunc="min")
    info = (df.drop_duplicates(CASE).set_index(CASE)
              [["case:Item Category", "case:Vendor", "case:Spend area text"]])
    steps = steps.join(info)
    steps["value_eur"] = df.groupby(CASE)["Cumulative net worth (EUR)"].max()
    return steps


def _col(steps, name):
    # Return an activity column, or an empty one if it never occurs in this batch
    if name in steps:
        return steps[name]
    return pd.Series(pd.NaT, index=steps.index)


def test_t1_paid_before_gr(steps, cfg):
    # T1: invoice paid before the goods were received (3-way match items only)
    settings = cfg["t1"]

    # Step 1: keep only 3-way match items
    is_three_way = steps["case:Item Category"].str.startswith("3-way", na=False)

    # Step 2: get the payment date and goods receipt date for each item
    paid_date = _col(steps, "Clear Invoice")
    gr_date = _col(steps, "Record Goods Receipt")

    # Step 3: flag items that were paid before the goods arrived
    has_both = paid_date.notna() & gr_date.notna()
    paid_early = paid_date < gr_date
    flagged = steps[is_three_way & has_both & paid_early].copy()

    # Step 4: count how many days early the payment was
    flagged["metric"] = (gr_date[flagged.index] - paid_date[flagged.index]).dt.days

    # Step 5: assign severity (0 days = timing, up to high_days = Medium, above = High)
    flagged["severity"] = pd.cut(
        flagged["metric"],
        bins=[-1, 0, settings["high_days"], float("inf")],
        labels=["Timing", "Medium", "High"],
    ).astype(str)

    # Step 6: put the result into the standard output format
    result = pd.DataFrame()
    result["case_id"] = flagged.index
    result["test"] = "T1"
    result["test_name"] = settings["name"]
    result["severity"] = flagged["severity"].values
    result["detail"] = [f"Paid {m} days before goods receipt" for m in flagged["metric"]]
    result["metric"] = flagged["metric"].values
    result["vendor"] = flagged["case:Vendor"].values
    result["spend_area"] = flagged["case:Spend area text"].values
    result["value_eur"] = flagged["value_eur"].values
    result["is_exception"] = result["severity"] != "Timing"

    return result


def test_t2_price_change_after_invoice(df, steps, cfg):
    # T2: price changed after the invoice was recorded, with no payment block review
    settings = cfg["t2"]

    # Step 1: find the date of the LAST price change for each item
    price_changes = df[df[ACT] == "Change Price"]
    last_change = price_changes.groupby(CASE)[TS].max()

    # Step 2: keep only items that had a price change
    flagged = steps.loc[last_change.index].copy()
    flagged["last_change"] = last_change

    # Step 3: get the invoice date and whether a payment block was removed
    invoice_date = _col(flagged, "Record Invoice Receipt")
    block_removed = _col(flagged, "Remove Payment Block")

    # Step 4: flag items changed after the invoice, with no payment block
    after_invoice = invoice_date.notna() & (flagged["last_change"] > invoice_date)
    no_block = block_removed.isna()
    flagged = flagged[after_invoice & no_block].copy()

    # Step 5: count days from invoice to last price change, then assign severity
    flagged["metric"] = (flagged["last_change"] - _col(flagged, "Record Invoice Receipt")).dt.days
    flagged["severity"] = pd.cut(
        flagged["metric"],
        bins=[-1, settings["high_days"], float("inf")],
        labels=["Medium", "High"],
    ).astype(str)

    # Step 6: put the result into the standard output format
    result = pd.DataFrame()
    result["case_id"] = flagged.index
    result["test"] = "T2"
    result["test_name"] = settings["name"]
    result["severity"] = flagged["severity"].values
    result["detail"] = [f"Price changed {m} days after invoice, no payment block" for m in flagged["metric"]]
    result["metric"] = flagged["metric"].values
    result["vendor"] = flagged["case:Vendor"].values
    result["spend_area"] = flagged["case:Spend area text"].values
    result["value_eur"] = flagged["value_eur"].values
    result["is_exception"] = True

    return result


def test_t3_segregation_of_duties(df, steps, cfg):
    # T3: the same person did both steps of an incompatible pair on one item
    settings = cfg["t3"]

    # Step 1: keep only events done by real people (not system or batch users)
    people = df[df["org:resource"].str.startswith(settings["person_prefix"], na=False)]

    # Step 2: for each pair of steps, find items where the same person did both
    hits = []
    for step_a, step_b in settings["pairs"]:
        a = people[people[ACT] == step_a][[CASE, "org:resource"]]
        b = people[people[ACT] == step_b][[CASE, "org:resource"]]
        both = a.merge(b, on=[CASE, "org:resource"]).drop_duplicates()
        both["conflict"] = step_a + " + " + step_b
        hits.append(both)
    flagged = pd.concat(hits, ignore_index=True)

    # Step 3: add vendor, spend area and value for each flagged item
    flagged = flagged.join(steps[["case:Vendor", "case:Spend area text", "value_eur"]], on=CASE)

    # Step 4: assign severity by item value
    flagged["severity"] = "Medium"
    flagged.loc[flagged["value_eur"] >= settings["high_value_eur"], "severity"] = "High"

    # Step 5: put the result into the standard output format
    result = pd.DataFrame()
    result["case_id"] = flagged[CASE].values
    result["test"] = "T3"
    result["test_name"] = settings["name"]
    result["severity"] = flagged["severity"].values
    result["detail"] = [f"{u} did both: {c}" for u, c in zip(flagged["org:resource"], flagged["conflict"])]
    result["metric"] = None
    result["vendor"] = flagged["case:Vendor"].values
    result["spend_area"] = flagged["case:Spend area text"].values
    result["value_eur"] = flagged["value_eur"].values
    result["is_exception"] = True

    return result

def test_t4_extra_invoices(df, steps, cfg):
    # T4: 3-way match items invoiced more times than goods were received
    settings = cfg["t4"]

    # Step 1: count invoices, cancelled invoices and goods receipts per item
    wanted = ["Record Invoice Receipt", "Cancel Invoice Receipt", "Record Goods Receipt"]
    events = df[df[ACT].isin(wanted)]
    counts = pd.crosstab(events[CASE], events[ACT])
    counts = counts.reindex(index=steps.index, columns=wanted, fill_value=0)

    # Step 2: invoices left after cancellations, and number of goods receipts
    invoices = counts["Record Invoice Receipt"] - counts["Cancel Invoice Receipt"]
    receipts = counts["Record Goods Receipt"]

    # Step 3: flag 3-way items with goods received but more invoices than receipts
    is_three_way = steps["case:Item Category"].str.startswith("3-way", na=False)
    is_flagged = is_three_way & (receipts > 0) & (invoices > receipts)
    flagged = steps[is_flagged].copy()
    flagged["invoices"] = invoices[is_flagged]
    flagged["receipts"] = receipts[is_flagged]
    flagged["metric"] = flagged["invoices"] - flagged["receipts"]

    # Step 4: assign severity by number of extra invoices
    flagged["severity"] = pd.cut(
        flagged["metric"],
        bins=[0, settings["medium_extra"] - 1, settings["high_extra"] - 1, float("inf")],
        labels=["Low", "Medium", "High"],
    ).astype(str)

    # Step 5: put the result into the standard output format
    result = pd.DataFrame()
    result["case_id"] = flagged.index
    result["test"] = "T4"
    result["test_name"] = settings["name"]
    result["severity"] = flagged["severity"].values
    result["detail"] = [f"{i} invoices vs {r} goods receipts" for i, r in zip(flagged["invoices"], flagged["receipts"])]
    result["metric"] = flagged["metric"].values
    result["vendor"] = flagged["case:Vendor"].values
    result["spend_area"] = flagged["case:Spend area text"].values
    result["value_eur"] = flagged["value_eur"].values
    result["is_exception"] = True

    return result


def test_t5_gr_not_invoiced(df, steps, cfg, as_of):
    # T5: 3-way items with goods received but no invoice, aged up to the as_of date
    settings = cfg["t5"]

    # Step 1: count invoices, cancelled invoices and goods receipts per item
    wanted = ["Record Invoice Receipt", "Cancel Invoice Receipt", "Record Goods Receipt"]
    events = df[df[ACT].isin(wanted)]
    counts = pd.crosstab(events[CASE], events[ACT])
    counts = counts.reindex(index=steps.index, columns=wanted, fill_value=0)

    invoices = counts["Record Invoice Receipt"] - counts["Cancel Invoice Receipt"]
    receipts = counts["Record Goods Receipt"]

    # Step 2: flag 3-way items with goods received but no invoice left
    is_three_way = steps["case:Item Category"].str.startswith("3-way", na=False)
    is_flagged = is_three_way & (receipts > 0) & (invoices <= 0)
    flagged = steps[is_flagged].copy()

    # Step 3: days from the last goods receipt to the as_of date
    last_gr = df[df[ACT] == "Record Goods Receipt"].groupby(CASE)[TS].max()
    flagged["metric"] = (as_of - last_gr[flagged.index]).dt.days

    # Step 4: assign severity by how long the goods have waited for an invoice
    flagged["severity"] = pd.cut(
        flagged["metric"],
        bins=[float("-inf"), settings["timing_days"], settings["high_days"], float("inf")],
        labels=["Timing", "Medium", "High"],
    ).astype(str)

    # Step 5: put the result into the standard output format
    result = pd.DataFrame()
    result["case_id"] = flagged.index
    result["test"] = "T5"
    result["test_name"] = settings["name"]
    result["severity"] = flagged["severity"].values
    result["detail"] = [f"Goods received {d} days ago, no invoice" for d in flagged["metric"]]
    result["metric"] = flagged["metric"].values
    result["vendor"] = flagged["case:Vendor"].values
    result["spend_area"] = flagged["case:Spend area text"].values
    result["value_eur"] = flagged["value_eur"].values
    result["is_exception"] = result["severity"] != "Timing"

    return result
