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
