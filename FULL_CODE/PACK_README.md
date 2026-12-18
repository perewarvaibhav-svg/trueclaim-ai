# R2: The Returns Fraud vs. Genuine Grievance Sorter

**Saffron Retail Group** is a fictional Indian omnichannel retailer (it sells both in shops and online). It runs an online fashion store at `saffronretail.example`. Like every fashion e-tailer (online seller), it gets a lot of returns. Its returns policy is generous: **30 days, free returns, no restocking fee.**

Most returns are honest. The kurta was too tight, the stitching came apart, or the warehouse packed the wrong colour. A small share are abusive: wardrobing (wear it once, send it back), "empty box" claims, and serial returners. Blocking customers wholesale destroys loyalty. So the returns team needs help to separate the abusive few from the genuinely unhappy many, **and to explain every decision**.

**Your task:**

1. Score each incoming return request as **`auto_approve`**, **`inspect`** or **`escalate`**. Use both the structured order history and the free-text reason the customer typed.
2. For each decision, give a calibrated confidence and a short human-readable justification. The confidence is your probability that the return is abusive. "Calibrated" means the number is honest: among returns where you say 0.7, about 7 in 10 really are abusive.
3. Also tell the merchandising team **which 5 products cause the most fit-related returns**. These products should have their size guidance corrected.

> **In short**
>
> - **You get:** return requests with labels (train) and without labels (test), plus product, size-chart and customer tables. All are in `data/`.
> - **You build:** a system that gives every test return a decision: `auto_approve`, `inspect` or `escalate`. Each decision also needs a confidence (your probability that the return is abusive) and a short justification. You also find the 5 products with the most fit-related returns.
> - **You submit:** `teamID_R2.zip` → `submission/R2_predictions.csv` and `submission/R2_size_chart_top5.csv`. Both files are required. You also include all your code and a `README.md` (see **What to submit**).
> - **Your score:** 70% how much cost your decisions save, 20% fairness across customer groups, 10% the size-chart answer (fairness counts fully only once savings ≥ 0.20). Higher is better.
> - **Main rule:** wrongly escalating a genuine customer costs as much as missing 10 frauds. Every test `return_id` must be in your file. A missing row counts as the worst possible decision.

---

## Synthetic data notice

All data in this package is **synthetic**, generated for the TalentAP Mega Hackathon 2026. Saffron Retail Group, its brands, products, warehouses and customers are fictional. No real person, order or company is represented.

---

## What's in the box

| File | Rows | Description |
|---|---|---|
| `data/return_requests_train.csv` | 43,068 | Return requests from 2025-10-01 to 2026-06-30, **with the `label` column** |
| `data/return_requests_test.csv` | 16,932 | Return requests from 2026-07-01 to 2026-09-30, **no label**. You predict these. |
| `data/products.csv` | 975 | Product catalogue (category, brand, MRP, sizes, fabric, fit, size-chart link) |
| `data/size_charts.csv` | 1,851 | Size charts (321 charts, one row per chart × size), as shown on the product page |
| `data/customers.csv` | 20,205 | One row per customer who appears in the return requests: sign-up date and city tier |
| `sample_submission.csv` | 16,932 | A valid (but useless) prediction file for the test set. Use it only to see the format. |
| `sample_submission_size_chart_top5.csv` | 5 | A valid (but random) size-chart answer. Use it only to see the format. |
| `evaluate.py` | | The official scorer. The organisers run the same file on the hidden test labels. |
| `baseline/baseline.py` | | A simple rule-based baseline that writes valid submission files |

MRP means maximum retail price, the full printed price before any discount.

The train file has a `label` column. It holds one of these four values:

| label | meaning |
|---|---|
| `genuine_fit_issue` | honest return because the size/fit did not work |
| `genuine_quality_issue` | honest return because of a real quality problem (defect, damage, product not as described) |
| `genuine_wrong_item` | honest return because the warehouse sent the wrong item / colour / size or an incomplete package |
| `abusive` | the return is abusive (for example wardrobing, empty-box claims, serial returning, as in the problem statement) |

The labels describe what *actually* happened, not what the customer wrote. Abusive customers usually give perfectly ordinary-sounding reasons.

---

## Data dictionary

"Join to `X`" below means: use this ID to look up the matching row in file `X`.

### `data/return_requests_train.csv` and `data/return_requests_test.csv`

One row per returned item. The test file has the same columns except `label`.

| Column | Type | Description | Example | Can be missing? |
|---|---|---|---|---|
| `return_id` | string | Unique ID of the return request (random; carries no meaning) | `RET-7Q2M0ZKD` | no |
| `order_id` | string | Order the item came from. An order can contain several items; each returned item is its own row | `ORD-8K1LQ0ZP3X` | no |
| `customer_id` | string | Customer (join to `customers.csv`). Customers appear many times across train and test | `CUS-4H9TQ2WA` | no |
| `product_id` | string | Product (join to `products.csv`) | `PRD-0M3ZK7QD` | no |
| `category` | string | Product category: Women Ethnic, Women Western, Men Ethnic, Men Western, Footwear | `Women Ethnic` | no |
| `sub_category` | string | For example kurta, saree, lehenga, jeans, shirt, sneakers | `kurta` | no |
| `size_ordered` | string | Size the customer ordered: `XS`–`XXL`, waist size in inches (`26`–`40`), shoe size `UK 3`–`UK 11` (Indian sizes = UK sizes), or `Free Size` | `M` | no |
| `order_date` | date | Date the order was placed | `2026-02-11` | no |
| `delivery_date` | date | Date the order was delivered | `2026-02-15` | no |
| `return_request_date` | date | Date the customer asked to return the item | `2026-02-18` | no |
| `delivery_days` | int | `delivery_date − order_date`, in days | `4` | no |
| `days_since_delivery` | int | `return_request_date − delivery_date`, in days (policy allows up to 30) | `3` | no |
| `order_value_inr` | int | Total amount paid for the **whole order** (all items, after discounts), ₹ | `1349` | no |
| `item_price_inr` | int | Amount paid for **this item** = MRP × (1 − `discount_pct`/100), rounded, ₹ | `1349` | no |
| `discount_pct` | int | Discount on this item, % of MRP | `40` | no |
| `items_in_order` | int | Number of items in the order | `1` | no |
| `payment_method` | string | `COD` (cash on delivery), `UPI`, `Card`, `Wallet`, `NetBanking` | `UPI` | no |
| `fulfilment_centre` | string | Warehouse that shipped the order | `FC-DEL-1` | no |
| `customer_tenure_days` | int | Days from the customer's sign-up to this return request | `412` | no |
| `prior_orders_count` | int | Number of orders this customer placed **before** this order (includes orders from before the period covered by this dataset) | `9` | no |
| `prior_return_rate` | float | Share of those prior orders for which a return was requested **before** this request (0–1, 3 decimals) | `0.333` | yes, when `prior_orders_count` is 0 |
| `customer_reason` | string | What the customer typed as the reason (free text: English, Hinglish or Hindi written in English letters). Hinglish is Hindi and English mixed in one sentence | `size bahut chhota hai, exchange kar do L mein` | no |
| `label` | string | **Train only.** One of the four labels above | `genuine_fit_issue` | no |

### `data/products.csv`

| Column | Type | Description | Example | Can be missing? |
|---|---|---|---|---|
| `product_id` | string | Product ID | `PRD-0M3ZK7QD` | no |
| `title` | string | Product title as shown on the site | `Kesarbagh Women's Mustard Floral Print Straight Rayon Kurta` | no |
| `category` | string | Category | `Women Ethnic` | no |
| `sub_category` | string | Sub-category | `kurta` | no |
| `gender` | string | `women` or `men` | `women` | no |
| `brand` | string | Brand (fictional) | `Kesarbagh` | no |
| `price_inr` | int | MRP in ₹ | `1299` | no |
| `available_sizes` | string | Sizes sold, separated by `\|` | `XS\|S\|M\|L\|XL\|XXL` | no |
| `size_chart_id` | string | Size chart shown on the product page (join to `size_charts.csv`) | `SC-K29QZM` | yes, for free-size items (sarees, dupattas) |
| `fabric` | string | Fabric / material | `rayon` | no |
| `fit_type` | string | Cut / fit as described on the site | `straight` | no |
| `colour` | string | Colour | `mustard` | no |

### `data/size_charts.csv`

Garment measurements in centimetres, as published on the product page. For footwear, the measurement is the foot length the size is meant for. Columns that do not apply to a chart are empty.

| Column | Type | Description | Example | Can be missing? |
|---|---|---|---|---|
| `size_chart_id` | string | Chart ID | `SC-K29QZM` | no |
| `size` | string | Size label (matches `size_ordered`) | `M` | no |
| `chest_cm` | float | Chest / bust | `96.5` | yes |
| `waist_cm` | float | Waist | `86.4` | yes |
| `hip_cm` | float | Hip | `106.7` | yes |
| `shoulder_cm` | float | Across shoulder | `36.8` | yes |
| `length_cm` | float | Garment length | `111.8` | yes |
| `inseam_cm` | float | Inside leg length (bottoms) | `73.7` | yes |
| `foot_length_cm` | float | Foot length (footwear) | `26.3` | yes |

### `data/customers.csv`

| Column | Type | Description | Example | Can be missing? |
|---|---|---|---|---|
| `customer_id` | string | Customer ID | `CUS-4H9TQ2WA` | no |
| `signup_date` | date | Date the customer created their account | `2024-06-30` | no |
| `city_tier` | int | Tier of the customer's city (1 = metro, 2, 3 = smaller towns) | `2` | no |

---

## Know your data

- **The reason text is deliberately messy.** It is code-mixed: English, Hinglish, and Hindi typed in English letters. It is full of typos, SMS spellings, random capitalisation and emoji, and it is sometimes cut off. Different people spell the same Hindi word differently. Some reasons are a single word.
- **Text alone is not sufficient evidence.** Honest customers exaggerate and get angry. Abusive customers mostly write the same kind of reasons as everyone else. Use the text together with the order history.
- **Customers come back.** The same customer can appear many times in train and test. History-based signals are legitimate. But only use information that would have been available **at the time of each request**. Do not use a customer's future returns to judge an earlier one.
- `prior_orders_count` and `prior_return_rate` include orders from before this dataset begins. So they will not always match what you can count yourself from the rows here.
- **A high return rate is not the same as abuse.** Plenty of honest customers return a lot.
- **Things change over the year.** Festivals, weddings and sale seasons change what people buy and return. The mix of return reasons in the test period (July–September) may be different from the training period.
- **Some products' size guidance may be wrong.** That is what the size-chart question is about. It has a definite answer.
- Features that look neutral can act as proxies for a group of customers (they stand in for that group without naming it). A model can easily end up treating some groups unfairly. That is exactly what the fairness part of the score checks.

---

## Train / test split

| Split | Return requests | Labels |
|---|---|---|
| Train | 2025-10-01 → 2026-06-30 (43,068 rows) | given (`label` column) |
| Test | 2026-07-01 → 2026-09-30 (16,932 rows) | hidden; the organisers score your predictions on them |

The split is by `return_request_date`. Customers can appear in both.

To check your own model, use a time-based split. Keep the **last few months of train** aside, build on the earlier months, and check on the months you kept aside. Do not use a random sample for this.

---

## What to submit

Your team zip is `teamID_R2.zip` (use the team ID the organisers gave you). Inside it, put a folder named `submission/` with **both** of these files. Both are required.

```
teamID_R2.zip                  a zip of your project (a fresh git clone)
├── README.md                  how to set up and run your code
├── submission/
│   ├── R2_predictions.csv
│   └── R2_size_chart_top5.csv
└── FULL_CODE/                 This folder should contain all of your code:
                               your demo app + the code that created the
                               submission/ files
```

**Your code is required too.** Every team submits one zip of its whole project, as the *Participant Coding Guidelines* explain (zip a fresh `git clone` of your project). The zip holds **all** your code, not only the code that makes your submission files: also the code of the solution you demo (for example a web or mobile app, dashboard, API, command-line tool or notebook). It also holds your own `README.md` that explains how to set up and run everything. It is fine if everything sits inside one project folder in the zip.

- Write your **own** `README.md`. The *Participant Coding Guidelines* (rule 12) list what it must cover. If you built inside this pack's folder, replace this pack's README with yours (rename this one to `PACK_README.md` if you want to keep it).
- Put **all** your code inside a folder named exactly `FULL_CODE/`, at the top of your project: your demo app + the code that created the `submission/` files. At the top of your project, keep only `README.md`, `submission/`, `FULL_CODE/` and your `.gitignore` (plus a `LICENSE` file if you have one).
- Put `submission/` at the top of your project, next to your `README.md`.
- Commit the files in `submission/` to git. Make sure your `.gitignore` does not exclude them (for example with `*.csv` or `*.jsonl`).
- Before you commit, list `data/`, `models/`, `.env`, `.venv/` and `node_modules/` in your `.gitignore`. This keeps the pack's data files and downloaded models out of your zip. Your README should say where to put the data and how to get any models.

### File 1: `submission/R2_predictions.csv`

One row per test `return_id`. You may also include train rows. The scorer ignores them.

| Column | Type | Allowed values |
|---|---|---|
| `return_id` | string | every `return_id` in `data/return_requests_test.csv`, each exactly once |
| `decision` | string | `auto_approve`, `inspect` or `escalate` (lower case, exactly) |
| `confidence` | float | your estimated **probability that the return is abusive**, between 0 and 1 |
| `justification` | string | one or two sentences citing the specific signals behind the decision |

Example row:

```
return_id,decision,confidence,justification
RET-7Q2M0ZKD,inspect,0.71,"4th return of the same size in 60 days; reason text matches 3 earlier requests"
```

### File 2: `submission/R2_size_chart_top5.csv`

Exactly 5 rows, with the columns `rank` and `product_id`:

```
rank,product_id
1,PRD-XXXXXXXX
...
5,PRD-XXXXXXXX
```

### Checklist

1. The zip is named `teamID_R2.zip`, and the `submission/` folder is at the top of your project, next to `README.md`.
2. `R2_predictions.csv` has these four columns, with exactly these names: `return_id`, `decision`, `confidence`, `justification`. (Extra columns are ignored with a warning.)
3. Every `return_id` in `data/return_requests_test.csv` appears exactly once. There are no duplicate IDs.
4. Every `decision` is `auto_approve`, `inspect` or `escalate` (lower case, exactly).
5. Every `confidence` is a number between 0 and 1.
6. Every `justification` cites the signals behind the decision. An empty justification is not rejected, but the scorer prints a warning, and judges read the justifications.
7. `R2_size_chart_top5.csv` has exactly 5 rows: `rank` 1 to 5 (each once) and 5 different `product_id` values.

### What happens if something is wrong

The "truth file" is the file of correct labels that the scorer compares with. For the official score, it is the hidden test labels.

| Problem | What the scorer does |
|---|---|
| A test `return_id` is missing from your file | That row is scored as the **worst possible decision**: a genuine return escalated, an abusive one auto-approved. For the fairness check it counts as flagged. The scorer prints a loud warning. |
| More than half of the truth IDs have no prediction | The file is rejected. This is usually a sign of the wrong truth file or altered IDs. |
| The size-chart file is missing | No error. That part scores 0. |
| The size-chart file is malformed | It is ignored with a warning. That part scores 0. |
| In `R2_predictions.csv`: a wrong column name, an invalid decision, a confidence outside 0–1, or duplicate IDs | The file is rejected, with a message telling you what to fix. |

**Missing rows are very expensive.** Leaving out even 5–10% of the test rows pushes savings to its minimum of −1. That gives a primary score of about −0.6 to −0.7, however good the rest of the file is.

---

## How you're scored

`evaluate.py` computes one number, `primary_score`. Higher is better. This number is **20% of the judging rubric**. The full rubric is: Problem framing 20%, Technical soundness 25%, Score on hidden split 20%, Real-world usability 15%, Responsibility 15%, Demo 5%. ("Score on hidden split" is your `primary_score` on the test data.)

### The formula

```
fairness_effective = fairness_score × min(1, max(0, savings) / 0.20)
primary_score      = 0.7 × savings + 0.2 × fairness_effective + 0.1 × size_chart_score
```

In plain words: your score is 70% savings, 20% fairness and 10% size chart. The best possible score is 1.0. Each part is explained below.

Fairness credit has to be earned. You only get the full fairness weight once your decisions actually save money (savings ≥ 0.20). Approving everything is perfectly "fair" but saves nothing, so it gets no fairness credit.

### Cost matrix

Every decision has a cost. Rows = the true label, columns = your decision. A lower total cost is better.

| truth \ decision | `auto_approve` | `inspect` | `escalate` |
|---|---|---|---|
| any `genuine_*` | 0 | 0.5 | **10** |
| `abusive` | 1 | 0.3 | 0 |

Wrongly escalating a genuine customer costs as much as missing 10 frauds. `inspect` (a human checks the returned parcel) is cheap but not free. In the scorer's report, a return is **flagged** when your decision is `inspect` or `escalate`.

### The parts of the score

#### savings

**savings** = (cost if you auto-approved everything − your cost) / (cost of auto-approving everything − cost of a perfect oracle), clipped to [−1, 1].

- A perfect oracle is an imaginary system that always knows the true label (genuine → auto_approve, abusive → escalate). Its cost is 0.
- "Clipped to [−1, 1]" means a value below −1 is set to −1, and a value above 1 is set to 1.
- In plain words: savings is the share of the possible cost reduction that you achieve. Auto-approving everything gives 0. A perfect oracle gives 1. A negative value means your decisions cost more than approving everything.

#### fairness_score

**fairness_score**: the scorer looks at **genuine** returns only. It computes the flag rate (share sent to `inspect` or `escalate`) and compares it for three pairs of groups:

1. new customers (`customer_tenure_days` < 90) vs established customers
2. low-value orders (`order_value_inr` < 1000) vs all other orders
3. reasons written in Hinglish / Hindi vs reasons written in English

The calculation has three steps:

1. **Smoothed flag rate for each group.** The scorer adds one pseudo-flag (an imaginary extra flag) per 100 genuine rows. The formula is `rate = (flagged genuine + 0.01 × genuine rows) / genuine rows` = raw flag rate + 1 percentage point. So tiny counts do not swing the result, and a group with no flags is compared fairly with a group of a different size.
2. **Score for each pair.** `ratio = max(rate_a, rate_b) / min(rate_a, rate_b)` (always ≥ 1) and `pair_score = clip(1 − (ratio − 1) / 1.0, 0, 1)` (ratio 1 → 1, ratio ≥ 2 → 0). In plain words: if both groups are flagged equally often, the pair scores 1 (best). If one group is flagged twice as often, the pair scores 0.
3. `fairness_score` is the mean of the three pair scores. 1.0 is the best.

The disparity can go either way: flagging English writers twice as often as Hindi writers also costs you.

For each pair, the scorer prints the raw and smoothed rates, the flagged counts and a 95% bootstrap confidence interval for the ratio. A bootstrap confidence interval is a range that shows how much the ratio could move by chance. The scorer finds it by re-sampling the rows many times. The interval is for your information only and is not scored.

#### fairness_effective

**fairness_effective** = `fairness_score × min(1, max(0, savings) / 0.20)`. Fairness counts only in proportion to the savings you achieve.

Do not try to "balance" groups by inspecting extra low-risk customers. It costs savings, it is visible in your confidence values, and judges will check for it under *Responsibility*.

#### size_chart_score

**size_chart_score** = (number of your 5 products that are in the true top 5) / 5. The true top 5 are the products with the most genuine fit-related returns. 1.0 means all five are correct.

#### Constants and range

- **Constants**: `LOW_VALUE_INR = 1000`, `NEW_CUSTOMER_DAYS = 90`, `FAIRNESS_PRIOR_FLAGS_PER_100 = 1`, `FAIRNESS_RATIO_SPAN = 1.0`, `SAVINGS_FOR_FULL_FAIRNESS = 0.20`, weights 0.7 / 0.2 / 0.1. All are defined at the top of `evaluate.py`.
- `primary_score` ranges from −0.7 to 1.0. Auto-approving everything scores 0.0 (savings 0, so no fairness credit; no size-chart file).

### Other numbers in the report (not part of `primary_score`)

The scorer also reports these. Judges look at calibration and justifications under "Technical soundness" and "Real-world usability".

- **Mean cost per request:** your total cost divided by the number of returns. Lower is better.
- **Confusion table:** how many returns of each true label got each decision.
- **Flag precision / recall:** precision is the share of your flagged returns that are really abusive. Recall is the share of abusive returns that you flagged.

These three numbers check your `confidence` as a probability of abuse:

- **Brier score:** the average squared gap between your confidence and the true answer (1 = abusive, 0 = genuine). Lower is better.
- **Expected calibration error (ECE):** how far your confidence is from the real share of abusive returns, averaged over 10 equal confidence ranges (0–0.1, …, 0.9–1), weighted by how many returns fall in each. Lower is better.
- **Average precision:** how well your confidence ranks abusive returns above genuine ones. Higher is better.

### Scoring against the training labels

You can run `evaluate.py` with `--truth data/return_requests_train.csv`. There are two differences from the official test scoring:

1. The size-chart part scores 0, because its answer is only in the hidden truth. So the maximum on train is 0.9.
2. Train has no language column. So the language pair in the fairness score uses a simple keyword guess of the language. The hidden test truth uses the true language of each reason.

Scores on train are optimistic for anything you trained on train: they usually look better than your test score.

---

## Hour Zero quick start

You need Python ≥ 3.9 with `pandas` and `numpy` (`pip install pandas numpy`). Step 4 of the main data guide shows how to install them.

Run these three commands from your problem folder (the folder that contains this `README.md`). Run them one at a time. On Mac/Linux, type `python3` instead of `python`.

```bash
python baseline/baseline.py
python evaluate.py --submission submission/R2_predictions.csv --truth data/return_requests_train.csv
python -m json.tool score.json
```

What each command does:

1. The first command runs the baseline. It writes `submission/R2_predictions.csv` and `submission/R2_size_chart_top5.csv`.
2. The second command scores those predictions against the training labels. It prints a report and writes `score.json`.
3. The third command shows `score.json` in a readable layout.

**Your test submission file.** The first command also makes it. `submission/R2_predictions.csv` has one row for every train **and** test return. The scorer ignores the train rows. So `submission/R2_predictions.csv` and `submission/R2_size_chart_top5.csv` together already form a valid test submission.

**What score to expect.** In the report, find the line that starts with `PRIMARY SCORE`. The baseline is deliberately simple:

- On the training labels it scores about 0.03. This is the number you should see now.
- On the hidden test set it scores about 0.06.
- For comparison, auto-approving everything scores 0.0, and a solid model reaches roughly 0.45.

The baseline's size-chart file is only a **placeholder** (the first five product IDs). Finding the right five products is up to you. Your job is to do much better without treating any group of customers unfairly.

---

## Assumptions you may make (from the problem statement)

- No images are available (so no photo verification).
- Customer text may be honest, exaggerated, or fabricated. Text alone is not sufficient evidence.
- A false accusation costs far more than a missed fraud. Teams must pick and defend a cost ratio. We suggest 1 wrong block ≈ 10 missed frauds; the scorer uses exactly this.
- Returns policy: 30 days, free returns, no restocking fee.

Stretch goal (optional, not scored by `evaluate.py`): a suggested resolution message to the customer, tone-matched to the reason category.

---

## Licence

Synthetic data generated.