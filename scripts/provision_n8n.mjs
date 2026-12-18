import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function clean(v) {
  return v === undefined || v === null ? '' : String(v).trim();
}

function resolveWorkflowPath(args) {
  const idx = args.indexOf('--workflow');
  if (idx !== -1 && args[idx + 1]) return path.resolve(args[idx + 1]);
  const envPath = clean(process.env.TRUECLAIM_WORKFLOW_TEMPLATE);
  if (envPath) return path.resolve(envPath);
  const candidates = [
    path.resolve(process.cwd(), 'workflows', 'stage2_escalation_resolution_agent.json'),
    '/opt/trueclaim/workflows/stage2_escalation_resolution_agent.json',
  ];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  throw new Error('Could not locate stage2_escalation_resolution_agent.json workflow template.');
}

function runN8n(args, extraEnv) {
  const isWin = process.platform === 'win32';
  const env = { ...process.env, ...extraEnv };
  if (isWin) {
    const cmdLine = ['n8n.cmd', ...args]
      .map((a) => (/[\s"&|<>^%]/.test(a) ? `"${String(a).replace(/"/g, '\\"')}"` : String(a)))
      .join(' ');
    return execFileSync(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', cmdLine], {
      stdio: 'pipe',
      encoding: 'utf8',
      env,
    });
  }
  return execFileSync('n8n', args, {
    stdio: 'pipe',
    encoding: 'utf8',
    env,
  });
}

function main() {
  const args = process.argv.slice(2);
  const publishFlag = args.includes('--publish') || clean(process.env.N8N_AUTO_PUBLISH_STAGE2).toLowerCase() === 'true';
  const environment = clean(process.env.ENVIRONMENT || process.env.RETURNIQ_ENVIRONMENT || 'development').toLowerCase();
  const isProd = environment === 'production';

  const workflowPath = resolveWorkflowPath(args);
  const wf = JSON.parse(fs.readFileSync(workflowPath, 'utf8'));

  const backendUrl = clean(process.env.N8N_BACKEND_BASE_URL) || (isProd ? '' : 'http://127.0.0.1:8000');
  const trustedOrgs = clean(process.env.N8N_TRUSTED_ORGANIZATION_IDS) || (isProd ? '' : 'org_demo');
  const minConfRaw = Number(clean(process.env.N8N_STAGE2_MIN_CONFIDENCE) || '0.7');
  const minChecksRaw = Number(clean(process.env.N8N_STAGE2_MIN_THOROUGH_CHECKS) || '4');
  const minConf = Number.isFinite(minConfRaw) && minConfRaw > 0 && minConfRaw <= 1 ? minConfRaw : 0.7;
  const minChecks = Number.isFinite(minChecksRaw) && minChecksRaw >= 1 ? Math.floor(minChecksRaw) : 4;

  const webhookHeaderName = clean(process.env.N8N_STAGE2_WEBHOOK_HEADER_NAME) || 'X-Webhook-Token';
  const webhookSecret = clean(process.env.N8N_STAGE2_WEBHOOK_SECRET);
  const backendBearerToken = clean(process.env.RETURNIQ_N8N_BACKEND_BEARER_TOKEN);
  const backendSharedSecret = clean(process.env.RETURNIQ_N8N_WEBHOOK_SHARED_SECRET);
  const requireVerifiedAuth = clean(process.env.RETURNIQ_REQUIRE_VERIFIED_AUTH).toLowerCase() === 'true';

  if (!backendUrl || (!backendUrl.startsWith('http://') && !backendUrl.startsWith('https://'))) {
    throw new Error('N8N_BACKEND_BASE_URL must be set to a valid http(s) URL (for Compose use http://backend:8000).');
  }
  if (!trustedOrgs || trustedOrgs.includes('PLACEHOLDER_VALUE')) {
    throw new Error('N8N_TRUSTED_ORGANIZATION_IDS must be set to a non-empty comma-separated list of allowed org IDs.');
  }
  if (isProd) {
    if (!webhookSecret || webhookSecret.length < 16) {
      throw new Error('In production, N8N_STAGE2_WEBHOOK_SECRET must be at least 16 characters.');
    }
    if (!backendBearerToken && !backendSharedSecret) {
      throw new Error('In production, set either RETURNIQ_N8N_BACKEND_BEARER_TOKEN or RETURNIQ_N8N_WEBHOOK_SHARED_SECRET.');
    }
  } else if (requireVerifiedAuth && !backendBearerToken && !backendSharedSecret) {
    throw new Error('RETURNIQ_REQUIRE_VERIFIED_AUTH=true requires RETURNIQ_N8N_BACKEND_BEARER_TOKEN or RETURNIQ_N8N_WEBHOOK_SHARED_SECRET.');
  }

  if (publishFlag && (!webhookSecret || webhookSecret.length < 12)) {
    throw new Error('Refusing to publish Stage-2 webhook workflow while N8N_STAGE2_WEBHOOK_SECRET is unset or shorter than 12 characters.');
  }

  // Determine backend credential header cleanly from environment (no secrets persisted in repo JSON)
  let backendCredHeaderName = 'X-ReturnIQ-Source';
  let backendCredHeaderValue = 'n8n-stage2-local';
  if (backendBearerToken) {
    backendCredHeaderName = 'Authorization';
    backendCredHeaderValue = backendBearerToken.toLowerCase().startsWith('bearer ')
      ? backendBearerToken
      : `Bearer ${backendBearerToken}`;
  } else if (backendSharedSecret) {
    backendCredHeaderName = 'X-ReturnIQ-N8N-Secret';
    backendCredHeaderValue = backendSharedSecret;
  }

  // Inject runtime non-secret Deployment Config values into a temporary copy of the workflow
  const deployNode = wf.nodes.find((n) => n.name === 'Deployment Config');
  if (!deployNode || !deployNode.parameters || !deployNode.parameters.assignments) {
    throw new Error("Workflow is missing expected 'Deployment Config' Set node.");
  }
  const overrides = {
    backend_base_url: backendUrl.replace(/\/+$/, ''),
    trusted_organization_ids: trustedOrgs,
    min_confidence: minConf,
    min_thorough_checks: minChecks,
  };
  for (const field of deployNode.parameters.assignments.assignments) {
    if (Object.prototype.hasOwnProperty.call(overrides, field.name)) {
      field.value = overrides[field.name];
    }
  }

  // Build n8n credentials payload in temporary folder and delete immediately after import
  const credentials = [
    {
      id: 'trueclaim-webhook-header-auth',
      name: 'TrueClaim Escalation Webhook Auth',
      type: 'httpHeaderAuth',
      data: {
        name: webhookHeaderName,
        value: webhookSecret || 'dev-only-override-via-env',
      },
    },
    {
      id: 'trueclaim-backend-service-auth',
      name: 'TrueClaim FastAPI Service Auth',
      type: 'httpHeaderAuth',
      data: {
        name: backendCredHeaderName,
        value: backendCredHeaderValue,
      },
    },
  ];

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'trueclaim-n8n-prov-'));
  const tmpCreds = path.join(tmpDir, 'credentials.json');
  const tmpWf = path.join(tmpDir, 'workflow.json');

  try {
    fs.writeFileSync(tmpCreds, JSON.stringify(credentials, null, 2), { mode: 0o600 });
    fs.writeFileSync(tmpWf, JSON.stringify(wf, null, 2), { mode: 0o600 });

    const n8nEnv = {
      N8N_DIAGNOSTICS_ENABLED: process.env.N8N_DIAGNOSTICS_ENABLED || 'false',
      N8N_PERSONALIZATION_ENABLED: process.env.N8N_PERSONALIZATION_ENABLED || 'false',
    };

    const credOut = runN8n(['import:credentials', `--input=${tmpCreds}`], n8nEnv);
    const existingList = runN8n(['list:workflow'], n8nEnv);
    const alreadyExists = existingList
      .split(/\r?\n/)
      .some((line) => line.startsWith(`${wf.id}|`));
    let unpubOut = null;
    if (alreadyExists) {
      unpubOut = runN8n(['unpublish:workflow', `--id=${wf.id}`], n8nEnv);
    }
    const wfOut = runN8n(['import:workflow', `--input=${tmpWf}`, '--activeState=false'], n8nEnv);
    let pubOut = null;
    if (publishFlag) {
      pubOut = runN8n(['publish:workflow', `--id=${wf.id}`], n8nEnv);
    }

    console.log(
      JSON.stringify(
        {
          provisioned: true,
          workflow_id: wf.id,
          workflow_name: wf.name,
          published: publishFlag,
          environment,
          backend_base_url: overrides.backend_base_url,
          trusted_organization_ids: overrides.trusted_organization_ids,
          backend_auth_mode: backendBearerToken
            ? 'bearer_jwt'
            : backendSharedSecret
              ? 'shared_secret'
              : 'local_dev_header',
          webhook_auth_configured: Boolean(webhookSecret),
          cli_output: {
            credentials: credOut.trim(),
            pre_unpublish: unpubOut ? unpubOut.trim() : 'not_needed',
            workflow: wfOut.trim(),
            publish: pubOut ? pubOut.trim() : 'skipped (inactive until published)',
          },
        },
        null,
        2,
      ),
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

main();
