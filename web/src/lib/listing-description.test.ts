// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  descriptionBlocks,
  descriptionNote,
  fullDescriptionSite,
  highlightSegments,
  isLongDescription,
  missingDescriptionMessage,
} from "./listing-description.ts";

test("paragraphs, headings and lists", () => {
  const text = "About Acme.\nWe ship.\n\nRequirements:\n• Python\n\n• SQL\n- Git\n\nPerks follow.";
  assert.deepEqual(descriptionBlocks(text), [
    { kind: "paragraph", lines: ["About Acme.", "We ship."] },
    { kind: "heading", text: "Requirements" },
    { kind: "list", items: ["Python", "SQL", "Git"] },
    { kind: "paragraph", lines: ["Perks follow."] },
  ]);
  assert.deepEqual(descriptionBlocks(null), []);
  assert.deepEqual(descriptionBlocks(""), []);
});

test("Lever's '. ' and a nested 'o ' are bullets; '...', 'o.k.' and 'of course' are not", () => {
  assert.deepEqual(descriptionBlocks(". Implement X\no Nested item"), [
    { kind: "list", items: ["Implement X", "Nested item"] },
  ]);
  assert.deepEqual(descriptionBlocks("... and more\no.k. then\nof course we do"), [
    { kind: "paragraph", lines: ["... and more", "o.k. then", "of course we do"] },
  ]);
});

test("markup in the text stays text", () => {
  const blocks = descriptionBlocks("<script>alert(1)</script>");
  assert.deepEqual(blocks, [{ kind: "paragraph", lines: ["<script>alert(1)</script>"] }]);
});

test("highlight matches whole words, case-insensitive, longest first", () => {
  const segments = highlightSegments("We use python, PostgreSQL and C++ (not pythonic).", [
    "Python",
    "PostgreSQL",
    "C++",
    "Postgres",
  ]);
  assert.deepEqual(
    segments.filter((s) => s.match).map((s) => s.text),
    ["python", "PostgreSQL", "C++"],
  );
  assert.equal(segments.map((s) => s.text).join(""), "We use python, PostgreSQL and C++ (not pythonic).");
  assert.deepEqual(highlightSegments("Plain", []), [{ text: "Plain", match: false }]);
  assert.deepEqual(highlightSegments("", ["x"]), []);
  // Regex characters in a skill are literal.
  assert.deepEqual(
    highlightSegments("Node.js and Nodexjs", ["Node.js"]).filter((s) => s.match).map((s) => s.text),
    ["Node.js"],
  );
});

const marked = (text: string, terms: string[]) =>
  highlightSegments(text, terms)
    .filter((s) => s.match)
    .map((s) => s.text);

test("short and ambiguous skills match only as written", () => {
  assert.deepEqual(marked("C and R, not c or r. Also C/C++ and R.", ["C", "R"]), ["C", "R", "C", "R"]);
  assert.deepEqual(marked("Go is great; let's go.", ["Go"]), ["Go"]);
  assert.deepEqual(marked("Excel skills; we excel at it.", ["Excel"]), ["Excel"]);
  assert.deepEqual(marked("Express.js or Express; express interest.", ["Express"]), ["Express", "Express"]);
  // Other 1-character terms are ignored.
  assert.deepEqual(marked("a b x", ["x"]), []);
  // Ordinary skills stay case-insensitive.
  assert.deepEqual(marked("PYTHON and python", ["Python"]), ["PYTHON", "python"]);
});

test("versions after C++ and C#, nothing inside URLs", () => {
  assert.deepEqual(marked("Modern C++17 and C#10.", ["C++", "C#"]), ["C++", "C#"]);
  assert.deepEqual(
    marked("See https://github.com/acme/python and docs.python.org/3 for Python.", ["Python"]),
    ["Python"],
  );
  assert.deepEqual(marked("Mail jobs@react.dev about React", ["React"]), ["React"]);
});

test("collapse threshold", () => {
  assert.equal(isLongDescription("short"), false);
  assert.equal(isLongDescription("x".repeat(701)), true);
  assert.equal(isLongDescription(null), false);
});

test("where the full description lives", () => {
  assert.equal(fullDescriptionSite({ source: "greenhouse", source_label: "Greenhouse" }), "the company site");
  assert.equal(fullDescriptionSite({ source: "linkedin", source_label: "LinkedIn" }), "LinkedIn");
  assert.equal(fullDescriptionSite({ source: "remoteok", source_label: "Remote OK" }), "Remote OK");
  assert.equal(fullDescriptionSite({ source: "manual", source_label: "Manual" }), null);
  assert.equal(
    missingDescriptionMessage({ source: "lever", source_label: "Lever" }),
    "Description not saved yet. Open it on the company site.",
  );
  assert.match(descriptionNote({ description_kind: "excerpt", source_label: "LinkedIn" }) ?? "", /excerpt only/);
  assert.equal(descriptionNote({ description_kind: "full", source_label: "Lever" }), null);
});
