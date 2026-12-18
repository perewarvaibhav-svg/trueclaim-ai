export type DemoSession = {
  email: string;
  createdAt: string;
  persistence: "browser" | "tab";
};

const SESSION_KEY = "returniq-demo-session";
const SESSION_EVENT = "returniq-demo-session-change";

function getStorage(persistence: DemoSession["persistence"]) {
  return persistence === "browser" ? window.localStorage : window.sessionStorage;
}

export function createDemoSession(email: string, remember: boolean) {
  const persistence = remember ? "browser" : "tab";
  const session: DemoSession = {
    email,
    createdAt: new Date().toISOString(),
    persistence,
  };
  window.localStorage.removeItem(SESSION_KEY);
  window.sessionStorage.removeItem(SESSION_KEY);
  getStorage(persistence).setItem(SESSION_KEY, JSON.stringify(session));
  window.dispatchEvent(new Event(SESSION_EVENT));
}

export function getDemoSession(): DemoSession | null {
  for (const storage of [window.localStorage, window.sessionStorage]) {
    const value = storage.getItem(SESSION_KEY);
    if (!value) continue;

    try {
      const session = JSON.parse(value) as Partial<DemoSession>;
      if (
        typeof session.email === "string" &&
        typeof session.createdAt === "string" &&
        (session.persistence === "browser" || session.persistence === "tab")
      ) {
        return session as DemoSession;
      }
    } catch {
      storage.removeItem(SESSION_KEY);
    }

    storage.removeItem(SESSION_KEY);
  }
  return null;
}

export function clearDemoSession() {
  window.localStorage.removeItem(SESSION_KEY);
  window.sessionStorage.removeItem(SESSION_KEY);
  window.dispatchEvent(new Event(SESSION_EVENT));
}

export function subscribeDemoSession(onChange: () => void) {
  window.addEventListener(SESSION_EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(SESSION_EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

export function getDemoSessionSnapshot() {
  return getDemoSession() !== null;
}
