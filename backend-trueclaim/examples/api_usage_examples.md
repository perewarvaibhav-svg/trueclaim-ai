# TrueClaim API Usage Examples

Start the server in mock development mode for local API testing:

```bash
TRUECLAIM_RUNTIME_MODE=mock_development uvicorn app.main:app --reload --port 8000
```

## 1. Health & Model Info

```bash
curl -s http://localhost:8000/health | jq
curl -s http://localhost:8000/api/v1/model/info | jq
```

## 2. Analyze Return Request

```bash
curl -s -X POST http://localhost:8000/api/v1/predictions/analyze \
  -H "Content-Type: application/json" \
  -H "X-Request-ID: demo-req-001" \
  -d @examples/sample_request.json | jq
```

## 3. Standalone Decision Engine Evaluation

```bash
curl -s -X POST http://localhost:8000/api/v1/decisions/evaluate \
  -H "Content-Type: application/json" \
  -d '{
    "class_probabilities": {
      "abusive": 0.70,
      "genuine_quality": 0.15,
      "genuine_fit": 0.10,
      "genuine_wrong_item": 0.05
    },
    "prediction_status": "trained",
    "confidence": 0.70
  }' | jq
```

## 4. Product Insights

```bash
curl -s http://localhost:8000/api/v1/products/prod_jacket_402/insights | jq
```

## 5. E-commerce Integration Layer (Organization-Isolated)

List supported platforms:

```bash
curl -s http://localhost:8000/api/v1/integrations | jq
```

Initiate Shopify OAuth connection (mock mode in dev):

```bash
curl -s -X POST http://localhost:8000/api/v1/integrations/shopify/connect \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{
    "store_identifier": "acme-apparel",
    "store_domain": "acme-apparel.myshopify.com",
    "display_name": "Acme Apparel US"
  }' | jq
```

Complete OAuth callback (using `oauth_state` returned above):

```bash
curl -s "http://localhost:8000/api/v1/integrations/shopify/callback?code=mock_auth_code&state=<OAUTH_STATE>" | jq
```

List organization connections (never exposes tokens):

```bash
curl -s http://localhost:8000/api/v1/integrations/connections \
  -H "X-Organization-ID: org_acme_01" | jq
```

Trigger return synchronization & AI analysis:

```bash
curl -s -X POST http://localhost:8000/api/v1/integrations/<CONNECTION_ID>/sync \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{"job_type": "initial_sync", "limit": 25, "run_ai_analysis": true}' | jq
```

Get n8n orchestration contracts:

```bash
curl -s http://localhost:8000/api/v1/integrations/n8n/contracts | jq
```

## 6. Investigations, Evidence Chain, Dossiers, Fairness & Counterfactuals

Launch Automated Return Investigation Agent:

```bash
curl -s -X POST http://localhost:8000/api/v1/investigations \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{
    "return_id": "ret_20261202_001",
    "prediction_id": "<PREDICTION_ID>",
    "trigger_reason": "suspicious_or_ambiguous_claim"
  }' | jq
```

Get adaptive evidence recommendations & create collection tasks:

```bash
curl -s -X POST http://localhost:8000/api/v1/evidence/recommendations \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{
    "return_id": "ret_20261202_001",
    "prediction_id": "<PREDICTION_ID>",
    "create_workflow_requests": true
  }' | jq
```

Record evidence and compile Dispute Dossier:

```bash
curl -s -X POST http://localhost:8000/api/v1/evidence \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{
    "return_id": "ret_20261202_001",
    "prediction_id": "<PREDICTION_ID>",
    "evidence_type": "product_photo",
    "source": "customer",
    "title": "Close-up of broken zipper"
  }' | jq

curl -s -X POST http://localhost:8000/api/v1/dossiers/generate \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{"return_id": "ret_20261202_001", "prediction_id": "<PREDICTION_ID>"}' | jq
```

Run Counterfactual Return Investigation (hypothetical):

```bash
curl -s -X POST http://localhost:8000/api/v1/counterfactuals/analyze \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{
    "prediction_id": "<PREDICTION_ID>",
    "scenarios": [
      {
        "scenario_name": "with_3_photos",
        "modifications": {"evidence_photos_count": 3}
      }
    ]
  }' | jq
```

Record human-review outcome & fetch Fairness Report:

```bash
curl -s -X POST http://localhost:8000/api/v1/fairness/outcomes \
  -H "Content-Type: application/json" \
  -H "X-Organization-ID: org_acme_01" \
  -d '{
    "prediction_id": "<PREDICTION_ID>",
    "actual_outcome": "genuine_quality",
    "reviewer_id": "analyst_01",
    "customer_segment": "repeat_buyer",
    "return_category": "apparel",
    "is_synthetic": true
  }' | jq

curl -s http://localhost:8000/api/v1/fairness/report \
  -H "X-Organization-ID: org_acme_01" | jq
```
