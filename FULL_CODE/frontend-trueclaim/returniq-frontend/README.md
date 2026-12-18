# ReturnIQ frontend

ReturnIQ is a Next.js App Router preview for retail return intelligence. The dashboard uses clearly labeled illustrative data; it is not connected to a production data source.

## Run locally

```bash
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000). Run `npm run lint` and `npm run build` to validate the frontend.

## Demo sign-in

- Email: `xyz@returniq.demo`
- Password: `ReturnIQ123`

Any valid email address and non-empty password can also start a local demo session. With **Remember me** checked, the session is stored in browser `localStorage`; otherwise it remains in `sessionStorage` for that tab. Use **Sign out** to clear it.

This is frontend-only demo authentication, not secure production authentication. Signup and password recovery are UI previews and do not create accounts or send email.

## Workspaces

The workspace navigation includes Overview, Global Intelligence, Investigation Studio, Grievance Intelligence, Analytics & Reports, Product Intelligence, Customer Insights, Fairness Monitor, Cost Intelligence, AI Copilot, Audit Trail, and Settings. `/dashboard` opens the Overview workspace.

The Global Intelligence workspace uses a client-only `react-globe.gl` WebGL Earth with local Blue Marble and terrain textures. Animated connection paths and moving markers are illustrative only. Preview fixtures are kept in `src/data/preview-data.ts`; live authentication, data, AI, audit, and export integrations are not configured.
