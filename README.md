# ReturnIQ — R2: Returns Fraud vs. Genuine Grievance Sorter

ReturnIQ (**ReturnIQ** frontend + **ReturnIQ Core AI** FastAPI backend) separates abusive return claims from genuine fit, quality, and wrong-item grievances while preserving human review, calibrating abuse risk probabilities, auditing fairness across customer groups, and identifying products whose size charts cause the most fit returns.

---

## Repository Layout

```text
.
├── README.md                              # Setup, training, evaluation, and run instructions
├── .gitignore                             # Excludes data/, models/, .env, .venv/, node_modules/
├── submission/
│   ├── R2_predictions.csv                 # 16,932 test predictions (decision, confidence, justification)
│   └── R2_size_chart_top5.csv             # Top 5 products requiring size-chart correction
└── FULL_CODE/
    ├── PACK_README.md                     # Original R2 problem pack README
    ├── evaluate.py                        # Official R2 scorer
    ├── train_r2.py                        # End-to-end causal feature engineering, training & submission generator
    ├── baseline/
    │   └── baseline.py                    # Original rule-based baseline
    ├── data/                              # Place R2 CSV files here (gitignored)
    ├── sample_submission.csv
    ├── sample_submission_size_chart_top5.csv
    ├── backend-trueclaim/                 # FastAPI + CatBoost + TreeSHAP + TF-IDF + Agents + Integrations
    └── frontend-trueclaim/
        └── returniq-frontend/             # Next.js App Router dashboard connected to backend API
```

---

## Prerequisites & Data Placement

1. **Python >= 3.10** (tested with Python 3.12.10) and **Node.js >= 20** (tested with Node v24.19.0).
2. Place the R2 pack CSV files into `FULL_CODE/data/`:
   - `return_requests_train.csv`
   - `return_requests_test.csv`
   - `products.csv`
   - `size_charts.csv`
   - `customers.csv`

---

## 1. Backend Setup & Model Training

Create/activate the backend virtual environment and install dependencies:

```powershell
cd FULL_CODE\backend-trueclaim
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Set `RETURNIQ_RUNTIME_MODE=production` in `FULL_CODE/backend-trueclaim/.env` once models are trained.

Train the R2 model (uses **only the 45 needed causal R2 features**: 37 numeric + 8 categorical, plus multilingual English/Hinglish/Hindi TF-IDF + LogisticRegression text probabilities and size-chart measurement deviations), evaluate on the strict temporal validation split (`2026-05-01` to `2026-06-30`), export model artifacts to `FULL_CODE/backend-trueclaim/models/`, and generate `submission/R2_predictions.csv` & `submission/R2_size_chart_top5.csv`:

```powershell
# From repository root:
FULL_CODE\backend-trueclaim\.venv\Scripts\python.exe -u FULL_CODE\train_r2.py
```

### Verified Temporal Validation Results (`May–June 2026`, `9,515` returns)

- **Cost Savings (`savings`):** `0.3327` (reduces validation cost from `788.0` all-auto-approve to `525.8`; baseline `0.0301`)
- **Primary Score (without hidden size-chart truth):** `0.3799` (estimated `0.4799` with `5/5` size-chart match)
- **Fairness Score:** `0.7348` (`new_vs_established`: `1.41x`, `low_value_vs_other`: `1.21x`, `non_english_vs_english`: `1.18x`; genuine returns escalated: `2 / 8,727`)
- **Calibration (`P(abusive)`):** Brier = `0.0372`, ECE (10 bins) = `0.0068`, Average Precision = `0.7422`
- **Abuse Detection:** Flag precision = `0.7905`, Flag recall = `0.5939`
- **Top 5 Size-Chart Correction Products:** `PRD-YIME3XJ6`, `PRD-6JG12RLX`, `PRD-OSNR3LA5`, `PRD-7NDH0OJO`, `PRD-THXMYY0T`

Run the backend test suite (30 tests covering validation, cost engine, auth, integrations, investigations, counterfactuals, and trained R2 artifacts):

```powershell
cd FULL_CODE\backend-trueclaim
.\.venv\Scripts\python.exe -m pytest -v
```

---

## 2. Running the Backend & Frontend Locally

### Start the FastAPI Backend (`http://localhost:8000`)

```powershell
cd FULL_CODE\backend-trueclaim
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

OpenAPI docs: `http://localhost:8000/docs`

### Start the Next.js Frontend (`http://localhost:3000`)

```powershell
cd FULL_CODE\frontend-trueclaim\returniq-frontend
npm install
copy .env.example .env.local
npm run dev
```

Open `http://localhost:3000` in your browser, sign in on `/login` (e.g., `xyz@returniq.demo` / `ReturnIQ123`), and explore all 12 live connected workspaces (Overview, Global Intelligence, Investigation Studio, Grievance Intelligence, Analytics & Reports, Product Intelligence, Customer Insights, Fairness Monitor, Cost Intelligence, AI Copilot, Audit Trail, and Settings).

Validate frontend lint and production build:

```powershell
cd FULL_CODE\frontend-trueclaim\returniq-frontend
npm run lint
npm run build
```

---

## 3. Decision Policy & Fairness Principles

- **Cost Matrix (`10:1` asymmetry):** Under the R2 cost matrix (`genuine`: `auto_approve=0`, `inspect=0.5`, `escalate=10`; `abusive`: `auto_approve=1`, `inspect=0.3`, `escalate=0`), expected-cost minimization routes returns with calibrated `P(abusive) >= 0.4167` to `inspect` and `P(abusive) >= 0.9694` to `escalate`.
- **Human Review Preserved:** No customer return is automatically rejected; flagged returns preserve human investigation, TreeSHAP feature attributions, adaptive evidence requests, counterfactual probes, and checksummed dispute dossiers.
