// Display, polling and input rules for the Skill Profile (pure, so they can be unit tested
// with node --test). Relative type-only import: node --test cannot resolve the "@/" alias.
import type { ProfileSkill, SkillProfileOut } from "../api/types.gen.ts";

export const SETTINGS_SKILLS_PATH = "/settings/skills";

/** While extraction is pending, poll every 2 s for at most 60 s. */
export const POLL_INTERVAL_MS = 2_000;
export const POLL_TIMEOUT_MS = 60_000;

/** The server's limit on one skill term (it is the authority; this only saves a 422). */
export const SKILL_TERM_MAX_CHARS = 50;

/** Fewer characters than this are not worth asking the server for suggestions. */
export const SUGGEST_MIN_CHARS = 1;

// PDF extraction leftovers (the API cleans at the source and on read; this is a display-side
// guard for anything older): "(cid:127)" glyph codes (a bullet at a line start, else dropped),
// zero-width characters and soft hyphens, and odd horizontal whitespace.
const CID_AT_LINE_START = /^[ \t]*\(cid:\d+\)[ \t]*/gm;
const CID = /\(cid:\d+\)/g;
const INVISIBLE = /[­​-‍⁠﻿]/g;
const ODD_SPACE = /[^\S\n]+/g;

// spec-fresher-polish: words a PDF glued together ("RelevantCoursework", "DataStructures") are
// split where a lower-case letter meets a capitalised word, in words of at least this many
// letters, except these names spelled that way on purpose. An acronym after the boundary
// ("PostgreSQL", "FastAPI", "iOS", "macOS") is never a split point, so those need no entry; nor
// is a single letter before it ("eCommerce", "eLearning") or "Js" after it ("NodeJs").
const GLUED_MIN_LETTERS = 9;
const CAMEL_BRANDS = new Set(
  [
    "JavaScript", "TypeScript", "CoffeeScript", "GitHub", "GitLab", "LinkedIn", "TensorFlow",
    "WordPress", "PowerPoint", "PowerShell", "HackerRank", "HackerEarth", "LeetCode", "CodeChef",
    "CodeForces", "GeeksforGeeks", "CloudFormation", "SolidWorks", "ElasticSearch", "SharePoint",
    "QuickBooks", "OneDrive", "BitBucket", "JetBrains", "PyCharm", "WebStorm", "PhpStorm",
    "ClickHouse", "SageMaker", "MapReduce", "BigQuery", "LangChain", "LlamaIndex", "HuggingFace",
    "PlayStation", "YouTube", "DevOps", "PyTorch", "NumPy", "SciPy", "OpenShift", "FireStore",
    "FireBase", "DataGrip", "PagerDuty", "ServiceNow", "SalesForce", "HubSpot", "MailChimp",
    "NetBeans", "VirtualBox", "DigitalOcean", "CodeIgniter", "SonarQube", "WebSocket",
    "WebSockets", "WhatsApp", "MacBook", "DeepMind", "TradingView", "SpringSource",
    "BrowserStack", "CloudWatch", "PowerApps", "AppDynamics", "InterviewBit", "OpenStreetMap",
    "FreeCodeCamp", "SnowFlake", "CloudFlare", "BootStrap", "McDonalds",
  ].map((name) => name.toLowerCase()),
);
const LETTER_RUN = /\p{L}+/gu;
const CAMEL_SPLIT = /(?<=\p{Ll})(?=\p{Lu}\p{Ll})/u;

/** One glued word split into its words (brands kept whole); unchanged when short. */
function splitGlued(word: string): string {
  if ([...word].length < GLUED_MIN_LETTERS) return word;
  const parts: string[] = [];
  for (const part of word.split(CAMEL_SPLIT)) {
    const previous = parts.at(-1);
    // "eCommerce", "eLearning" (one letter before) and "NodeJs" ("Js" after) stay glued.
    if (previous !== undefined && ([...previous].length === 1 || /^js$/i.test(part))) {
      parts[parts.length - 1] = previous + part;
    } else {
      parts.push(part);
    }
  }
  if (parts.length === 1) return word;
  const out: string[] = [];
  for (let i = 0; i < parts.length; i += 1) {
    // Re-join parts that spell a brand ("Learned" + "Java" + "Script" -> "Learned JavaScript").
    let joined = false;
    for (let n = 3; n >= 2 && !joined; n -= 1) {
      const candidate = parts.slice(i, i + n).join("");
      if (i + n <= parts.length && CAMEL_BRANDS.has(candidate.toLowerCase())) {
        out.push(candidate);
        i += n - 1;
        joined = true;
      }
    }
    if (!joined) out.push(parts[i]);
  }
  if (CAMEL_BRANDS.has(word.toLowerCase())) return word;
  return out.join(" ");
}

/** Words glued by a PDF ("RelevantCoursework: DataStructures") split back apart. */
export function splitGluedWords(text: string): string {
  return text.replace(LETTER_RUN, splitGlued);
}

/** One Education or Experience entry as shown: glyph codes and invisible characters removed,
 * glued words split ({@link splitGluedWords}), runs of spaces collapsed, each line trimmed,
 * blank lines dropped. */
export function cleanResumeText(entry: string): string {
  return splitGluedWords(
    entry
      .replace(CID_AT_LINE_START, "• ")
      .replace(CID, "")
      .replace(INVISIBLE, ""),
  )
    .replace(ODD_SPACE, " ")
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "" && line !== "•")
    .join("\n");
}

/** True while a pending profile should be fetched again. */
export function shouldKeepPolling(
  status: SkillProfileOut["status"],
  startedAt: number,
  now: number,
): boolean {
  return status === "pending" && now - startedAt < POLL_TIMEOUT_MS;
}

/** A skill term as the server stores it: trimmed, inner whitespace collapsed. */
export function cleanSkillTerm(raw: string): string {
  return raw.split(/\s+/).filter(Boolean).join(" ");
}

/** A message to show before sending a term, or null when it may be sent. */
export function precheckSkillTerm(raw: string): string | null {
  const term = cleanSkillTerm(raw);
  if (!term) return "Type a skill first.";
  if (term.length > SKILL_TERM_MAX_CHARS) {
    return `A skill can be at most ${SKILL_TERM_MAX_CHARS} characters.`;
  }
  return null;
}

/** Where an effective skill comes from, in words. */
export function skillSourceLabel(source: ProfileSkill["source"]): string {
  return source === "extracted" ? "from your Resume" : "added by you";
}

/** A one-line description of the profile's state (null when nothing needs saying). */
export function skillProfileStatusText(profile: SkillProfileOut): string | null {
  switch (profile.status) {
    case "none":
      return "No Resume has been read yet. Upload one, or add your skills below.";
    case "pending":
      return "Reading your Resume…";
    default:
      return null;
  }
}

/** The profile came from a Resume that has since been deleted (the profile is kept). */
export function sourceResumeDeleted(profile: SkillProfileOut): boolean {
  return profile.status !== "none" && profile.status !== "pending" && profile.resume_id === null;
}

/**
 * True when there are Student edits that "Reset to extracted" would drop. The server decides
 * (an added skill that is also extracted shows as "extracted" but is still an edit).
 */
export function hasEdits(profile: SkillProfileOut): boolean {
  return profile.has_edits;
}
