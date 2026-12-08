// Test credentials: E2E_EMAIL / E2E_PASSWORD from the environment, else read (only those two
// keys) from a secrets file outside the repo: $E2E_SECRETS_FILE, else ~/careerlaunch-secrets.env.
// Never log these values.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export type Credentials = { email: string; password: string };

function fromFile(): Partial<Credentials> {
  const file = process.env.E2E_SECRETS_FILE || path.join(os.homedir(), "careerlaunch-secrets.env");
  let text: string;
  try {
    text = fs.readFileSync(file, "utf8");
  } catch {
    return {};
  }
  const out: Partial<Credentials> = {};
  for (const line of text.split(/\r?\n/)) {
    const match = /^\s*(E2E_EMAIL|E2E_PASSWORD)\s*=\s*(.*)\s*$/.exec(line);
    if (!match) continue;
    const value = match[2].replace(/^(['"])(.*)\1$/, "$2");
    if (match[1] === "E2E_EMAIL") out.email = value;
    else out.password = value;
  }
  return out;
}

export function credentials(): Credentials {
  const file = fromFile();
  const email = process.env.E2E_EMAIL || file.email;
  const password = process.env.E2E_PASSWORD || file.password;
  if (!email || !password) {
    throw new Error("E2E_EMAIL and E2E_PASSWORD must be set (env or secrets file).");
  }
  return { email, password };
}
