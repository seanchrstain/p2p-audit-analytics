# Purchase-to-Pay Control Testing and Continuous Monitoring

Audit analytics on a real purchase-to-pay (P2P) event log: five automated control tests run over the full population of 251,268 purchase order items, a month-by-month monitoring pipeline that tracks exceptions until they are resolved, and a Power BI dashboard with drill-through from summary to individual transaction.

**Tools:** Python (pandas, pm4py, PyYAML), Power BI
**Data:** BPI Challenge 2019 event log (1,595,923 events, 251,734 PO items)

![Overview page](images/overview.png)

---

## Contents

1. [Why this project](#why-this-project)
2. [Data](#data)
3. [Approach](#approach)
4. [The five control tests](#the-five-control-tests)
5. [Key findings](#key-findings)
6. [Continuous monitoring](#continuous-monitoring)
7. [Dashboard](#dashboard)
8. [Limitations](#limitations)
9. [Repository structure and how to run](#repository-structure-and-how-to-run)
10. [Acknowledgements](#acknowledgements)

---

## Why this project

Traditional control testing samples 25 to 60 transactions and extrapolates. With the full event log, every transaction can be tested, so every exception is found rather than estimated.

This project does that in two stages:

1. **One-time analysis:** test all 2018 purchase orders against five controls, and find where the exceptions are concentrated.
2. **Continuous monitoring:** feed the same data in month by month, as if it were arriving live, and track each exception from the month it is found until it is resolved or escalated.

## Data

The BPI Challenge 2019 event log records the purchasing process of a large multinational: purchase order creation, goods receipts, invoices, payments, price changes and the user who performed each step. Vendor and user names are anonymised.

> van Dongen, B.F., Dataset BPI Challenge 2019. 4TU.Centre for Research Data. https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1

The raw data is not included in this repository. Download it from the DOI above.

### Cleaning

| Step | Items |
|---|---|
| PO items in the raw log | 251,734 |
| Excluded: first event before 2017, implausible dates (e.g. 1948) | 80 |
| Excluded: first event in 2017 or 2019, outside the dataset's 2018 scope | 386 |
| **PO items analysed** | **251,268** |

Excluded items were saved with the reason for exclusion rather than deleted, so the population can be reconciled. Items that started in 2018 keep all their later events, including those in 2019. Activity drops to zero after 18 January 2019, which is treated as the end of the data.

## Approach

1. **Process walkthrough (variant analysis).** 11,912 distinct process paths were found, and the ten most common cover 59.6% of items. The standard path is *create PO → goods receipt → invoice → payment*. This step plays the role of an audit walkthrough: understanding the normal process before testing it.
2. **Control tests.** Five tests, each written as a reusable Python function with its thresholds in a config file (`config.yaml`).
3. **Severity bands.** Each test ranks its exceptions (e.g. by how many days early a payment was made), so the most serious cases can be reviewed first. The bands are professional judgment and are documented below.
4. **Reconciliation.** Every refactored test was checked against the original notebook results, and the dashboard totals were reconciled to the Python output (14,321 items with exception and €486.69M approximate value at risk in both).

## The five control tests

| Test | Control being tested | Rule | Severity |
|---|---|---|---|
| **T1** Paid before goods receipt | Three-way match | 3-way match item where the invoice was cleared before the first goods receipt | Same day = timing (not counted); 1–30 days = Medium; over 30 days = High |
| **T2** Price changed after invoice, no payment block | Change control over PO prices | Last price change after the invoice was recorded, with no payment block removed | Up to 30 days after invoice = Medium; over 30 days = High |
| **T3** Segregation of duties | Separation of incompatible duties | The same named user performed both steps of an incompatible pair on one item (system and batch accounts excluded) | Item value ≥ €100,000 = High; otherwise Medium |
| **T4** More invoices than goods receipts | Duplicate billing (proxy) | 3-way item with more invoices (net of cancellations) than goods receipts | 1 extra = Low; 2 extra = Medium; 3 or more = High |
| **T5** Goods received, not invoiced | Completeness of liabilities (GR/IR) | 3-way item with goods received and no invoice, aged to the end of the data | Up to 30 days = timing (not counted); 31–90 = Medium; over 90 = High |

T3 tested four step pairs: *Create PO + Record goods receipt*, and *Change price* paired with *Record invoice*, *Remove payment block* and *Clear invoice*.

## Key findings

**Overall:** 15,320 exceptions across 14,321 PO items (5.70% of all items), with an approximate value at risk of €486.69M. Exceptions are red flags that warrant follow-up, not conclusions of error or fraud.

| Test | Exceptions | Notes |
|---|---|---|
| T1 Paid before goods receipt | 89 (70 excluding same-day timing) | 0.049% of 182,565 paid 3-way items |
| T2 Price change after invoice | 350 | 211 were changed more than 30 days after the invoice |
| T3 Segregation of duties | 5,118 | All from *Create PO + Record goods receipt* |
| T4 More invoices than receipts | 1,498 | 93% have a single extra invoice |
| T5 Goods received, not invoiced | 11,681 (8,284 excluding timing) | 5,396 waiting more than 90 days |

### 1. The three-way match control works for almost every purchase

Fewer than 0.05% of paid three-way match items were paid before the goods arrived. The value at risk in T1 is concentrated rather than spread out: two consecutive POs from one vendor (1023), with identical values of €358,488 and paid 14 days early, account for about €717k of the roughly €941k in the 1–30 day band. Two near-identical orders created back to back are a possible duplicate order and warrant investigation.

### 2. Pricing and invoice duties are properly separated

No user who changed a PO price also recorded the invoice, removed a payment block or cleared the invoice on the same item. Price changes are 100% performed by named users and invoice steps about 96%, so the test could see every case. This is a positive finding.

### 3. One logistics user both orders and confirms receipt at large scale

One user (user_200) created the PO and recorded the goods receipt on 535 logistics items, worth about €219M. These items sit with a group of logistics vendors (0534–0541), which together account for about €220M, or 45%, of all value at risk. The pattern recurs every month of 2018 rather than in one period, which points to how the process is set up rather than to isolated transactions.

These are service orders, where the person managing the contract is often the only one able to confirm delivery. That may be accepted practice, but it concentrates control in one person, and a compensating control (e.g. independent review of logistics service confirmations) should be confirmed.

### 4. Price changes after invoicing bypass review across the business

85.2% of price changes made after an invoice went through the normal SAP payment-block route, which is the control working. The remaining 350 did not, and they are spread across spend areas (Logistics 29%, then Packaging, Trading, Additives and Sales). This suggests a process-level gap rather than one problem area. Whether these changes were approved outside the system cannot be determined from the event log.

### 5. Service-related spend areas show the highest exception rates

Logistics (72%), Workforce Services (68%) and Enterprise Services (56%) lead on exception rate. This partly reflects how services work rather than a failure rate: the requester often confirms the service (which triggers T3), and services are often billed through consolidated invoices that may not link back to each PO item (which triggers T5). Counts mislead here. Packaging has the most T4 exceptions only because it is a large area, and its rate is below 1%.

### 6. Aged goods receipts without invoices are concentrated in logistics

5,396 items had goods received more than 90 days before the end of the data, with no invoice recorded. Logistics holds 81% of their approximate value. These should be checked to confirm whether amounts are owed and recorded as liabilities.

## Continuous monitoring

The second stage turns the five tests into a pipeline that runs every month.

### How it works

- The raw log was split into 13 monthly batches (January 2018 to January 2019). Each batch holds only the events from that month, as a controls team would receive new data.
- `run_controls.py` processes one month at a time:
  1. **Data-quality checks** on the incoming batch
  2. Add the batch to the history received so far
  3. Keep PO items that started on or after 1 January 2018
  4. Run all five tests as at the last day of the month
  5. Update the **exceptions log**: add new exceptions, refresh those found again, resolve items that cleared
  6. Record a summary of the run
- **Auto-clearing:** only T4 and T5 can resolve on their own (an invoice arrives, or an extra invoice is cancelled). T1, T2 and T3 describe events that already happened and stay open until reviewed.
- **Ageing by review cycle:** an exception still open one monthly run after it was found is *Overdue*, and after two or more runs it is *Escalate*. Counting cycles rather than days avoids results that flip depending on whether a month has 30 or 31 days.

### Results (13 runs, status as at 31 January 2019)

| Measure | Value |
|---|---|
| Exceptions raised | 38,274 |
| Exceptions resolved | 22,779 |
| Clearance rate | 59.5% |
| Open at 31 January 2019 | 15,696 |
| of which escalated | 11,633 (74%) |

- More exceptions were raised than resolved in 11 of 13 months, so the open backlog grew through the year.
- The largest escalated group is **T5, goods received but never invoiced (5,376)**, ahead of T3 (4,722). These items could clear themselves, but two or more months later no invoice has been recorded.
- **The main finding of the monitoring stage:** without a review process, red flags accumulate faster than they are resolved.

### Data-quality checks

| Check | Rows | Action |
|---|---|---|
| Event dated before monitoring start | 318 | Kept; the item is excluded by the scope rule |
| Event dated after the run date | 9 | Quarantined |
| Identical invoice or payment event | 635 | Reported for review (possible double posting) |
| Identical event, other steps | 132,113 | Reported only (mostly system-posted service entries and batch goods receipts) |

About 9% of events are identical to another event at minute level. The event log records time only to the minute and has no event ID, so partial deliveries posted in the same minute look identical. These are treated as a data limitation. Identical invoice and payment events are separated out because a duplicated payment would matter. Duplicates are reported rather than removed, so that a genuine double posting is not hidden.

### Why monitoring totals differ from the one-time analysis

The two stages answer different questions, so their totals do not match exactly. Monitoring includes POs started in January 2019 (out of scope for the one-time analysis), ages T5 items to 31 January rather than 18 January, and records exceptions that were found and then resolved during the year. In addition, 201 items were resolved and later flagged again. The runner reopens them without counting them as new, which is why raised minus resolved (15,495) is 201 below the open total (15,696).

## Dashboard

Four pages in Power BI, with drill-through from summary to transaction.

| Page | Purpose |
|---|---|
| **Overview** | KPIs, exceptions by test, exception rate by spend area, top vendors by value at risk, key findings |
| **Vendor detail** (drill-through) | One vendor's exceptions by test and by month, with the list of flagged PO items |
| **Case timeline** (drill-through) | Every step of one PO item in order, who performed it, and its monitoring status |
| **Monitoring** | Backlog by age each month, raised vs resolved, open exceptions by test and age, data-quality results |

Right-click a vendor on the Overview to open its detail page, then right-click a PO item to see its timeline. On the Overview, the Test slicer filters exceptions but not the item count, so the exception rate with one test selected is that test's share of all PO items.

![Vendor detail](images/vendor_detail.png)
![Case timeline](images/case_timeline.png)
![Monitoring](images/monitoring.png)

## Limitations

- **Values are approximate.** The log has no "amount paid" field. Item value is the maximum of the cumulative net worth field, which changes when a PO is edited.
- **T4 is a proxy for duplicate invoices.** There are no invoice numbers, so the test counts invoices against goods receipts. Some flagged items will be split or correction invoices.
- **No approval records.** T2 shows price changes that bypassed the payment-block review. It cannot show whether they were authorised outside the system.
- **Anonymised IDs.** Vendor and user IDs are anonymised, so nothing can be concluded from their numbering (e.g. whether vendors 0534–0541 are related).
- **Thresholds are judgment.** Severity bands (30 and 90 days, €100,000, review cycles) were chosen to be reasonable and are stated above. They are set in `config.yaml` and easy to change.
- **The monitoring is a simulation.** There is no reviewer closing T1–T3 items, so they age through every run. The exceptions log has a status column that a reviewer would update.
- **Red flags, not conclusions.** Analytics identifies items that warrant follow-up. Determining error or fraud requires evidence the data does not contain, such as documents and interviews.

## Repository structure and how to run

```
p2p-audit/
├── config.yaml                 # test thresholds, paths, monitoring rules
├── p2p_controls.py             # the five control tests as functions
├── run_controls.py             # monthly monitoring pipeline
├── notebooks/
│   ├── 01_cleaning_and_control_tests.ipynb   # loading, cleaning, walkthrough, original tests
│   └── 04_refactor_check.ipynb               # regression checks, batch split, pipeline runs
├── p2p-audit-power-bi.pbix     # dashboard
├── p2p_theme.json              # Power BI colour theme
└── images/                     # dashboard screenshots
```

The `data/` folder is excluded from the repository (`.gitignore`).

**To reproduce:**

1. Install Python packages: `pip install pm4py pandas pyarrow pyyaml`
2. Download the event log (DOI above) and place `BPI_Challenge_2019.xes.gz` in `data/raw/`.
3. Run `notebooks/01_cleaning_and_control_tests.ipynb` to create `data/processed/events.parquet` and `events_clean.parquet`.
4. Run the batch-split cell in `notebooks/04_refactor_check.ipynb` to create the 13 monthly files in `data/batches/`.
5. Run the pipeline: `python run_controls.py`. Results are written to `data/monitor/`.
6. Update the paths in `config.yaml` if your folder is not `C:/projects/p2p-audit`.

## Acknowledgements

Dataset: B.F. van Dongen, BPI Challenge 2019, 4TU.Centre for Research Data.

Built with Claude (Anthropic) as a coding and analysis assistant. I chose the project scope, questioned and checked each step, verified every result against the source data, and made the final calls on test design, thresholds and how findings are worded.

---

**Author:** Sean · [LinkedIn](https://www.linkedin.com/in/seanchristain) · [Portfolio](https://seanchrstain.github.io)
