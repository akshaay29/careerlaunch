// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BOARD_PAGE_SIZE,
  BOARD_COLUMN_MIN_HEIGHT_CLASS,
  BOARD_SCROLLER_CLASS,
  DEFAULT_VIEW,
  acceptingColumns,
  announceCancel,
  announceEnd,
  announceOver,
  announceStart,
  boardColumnHref,
  boardQuery,
  canDrop,
  groupByStatus,
  moveItem,
  movedMessage,
  orList,
  parseColumn,
  parseView,
  replaceItem,
  resolveView,
  stepColumn,
  trackerViewHref,
  boardEmptyMessage,
  filtersForView,
  REFRESH_DEBOUNCE_MS,
  applyConflict,
  conflictInfo,
  shouldSettle,
  moveOutcome,
  refreshDelay,
  withPendingMoves,
} from "./board.ts";
import { type ApplicationStatus, EMPTY_FILTERS, STATUSES } from "./tracker.ts";

type Item = { id: string; title: string; status: ApplicationStatus; allowed_next: ApplicationStatus[] };

const saved: Item = { id: "a", title: "Backend Intern", status: "saved", allowed_next: ["applied", "withdrawn"] };
const applied: Item = {
  id: "b",
  title: "Data Intern",
  status: "applied",
  allowed_next: ["interview", "rejected", "withdrawn"],
};
const offer: Item = { id: "c", title: "SDE", status: "offer", allowed_next: [] };
const rejected: Item = { id: "d", title: "ML Intern", status: "rejected", allowed_next: ["applied"] };

test("the view comes from the URL, else the remembered choice, else the list", () => {
  assert.equal(DEFAULT_VIEW, "list");
  assert.equal(parseView("board"), "board");
  assert.equal(parseView(["list", "board"]), "list");
  assert.equal(parseView("grid"), null);
  assert.equal(parseView(undefined), null);
  assert.equal(resolveView("board", "list"), "board");
  assert.equal(resolveView(null, "board"), "board");
  assert.equal(resolveView(null, "nonsense"), "list");
  assert.equal(resolveView(null, null), "list");
});

test("a column param names a known Status only", () => {
  assert.equal(parseColumn("interview"), "interview");
  assert.equal(parseColumn(["offer", "saved"]), "offer");
  assert.equal(parseColumn("archived"), null);
  assert.equal(parseColumn(null), null);
});

test("view links keep the filters and always name the view", () => {
  assert.equal(trackerViewHref(EMPTY_FILTERS, "board"), "/tracker?view=board");
  assert.equal(
    trackerViewHref({ ...EMPTY_FILTERS, statuses: ["applied"], company: "Acme" }, "list"),
    "/tracker?status=applied&company=Acme&view=list",
  );
  assert.equal(boardColumnHref("applied"), "/tracker?view=board&column=applied");
});

test("board links drop the Status filter; the list keeps it", () => {
  const filters = { ...EMPTY_FILTERS, statuses: ["applied", "offer"] as ApplicationStatus[], company: "Acme" };
  assert.equal(trackerViewHref(filters, "board"), "/tracker?company=Acme&view=board");
  assert.deepEqual(filtersForView(filters, "board").statuses, []);
  assert.equal(filtersForView(filters, "list"), filters);
});

test("the empty board ignores the Status filter in its message", () => {
  assert.equal(
    boardEmptyMessage({ ...EMPTY_FILTERS, statuses: ["offer"] }),
    "No Applications yet. Save a Listing to start tracking it.",
  );
  assert.notEqual(
    boardEmptyMessage({ ...EMPTY_FILTERS, company: "Acme" }),
    "No Applications yet. Save a Listing to start tracking it.",
  );
});

test("the board asks for every Status, 50 at a time, with the other filters", () => {
  const query = boardQuery({ ...EMPTY_FILTERS, statuses: ["offer"], company: " Acme " }, "cur");
  assert.equal(query.limit, BOARD_PAGE_SIZE);
  assert.equal(query.status, undefined);
  assert.equal(query.company, "Acme");
  assert.equal(query.cursor, "cur");
});

test("items are grouped into every column in lifecycle order, keeping their order", () => {
  const second: Item = { ...saved, id: "z" };
  const columns = groupByStatus([saved, applied, second, offer]);
  assert.deepEqual(Object.keys(columns), [...STATUSES]);
  assert.deepEqual(
    columns.saved.map((i) => i.id),
    ["a", "z"],
  );
  assert.deepEqual(columns.interview, []);
  assert.deepEqual(columns.offer, [offer]);
});

test("a drop is allowed only on a Status in allowed_next, never the card's own", () => {
  assert.equal(canDrop(saved, "applied"), true);
  assert.equal(canDrop(saved, "withdrawn"), true);
  assert.equal(canDrop(saved, "interview"), false);
  assert.equal(canDrop(saved, "saved"), false);
  assert.equal(canDrop(offer, "rejected"), false);
  assert.equal(canDrop(rejected, "applied"), true);
  assert.equal(canDrop(saved, "nonsense"), false);
});

test("the accepting columns are the allowed ones plus the card's own", () => {
  assert.deepEqual(acceptingColumns(saved), ["saved", "applied", "withdrawn"]);
  assert.deepEqual(acceptingColumns(offer), ["offer"]);
  assert.deepEqual(acceptingColumns(rejected), ["applied", "rejected"]);
});

test("keyboard steps skip the columns that refuse the card", () => {
  const accepting = acceptingColumns(saved); // saved, applied, withdrawn
  assert.equal(stepColumn(accepting, "saved", 1), "applied");
  assert.equal(stepColumn(accepting, "applied", 1), "withdrawn");
  assert.equal(stepColumn(accepting, "withdrawn", 1), null);
  assert.equal(stepColumn(accepting, "withdrawn", -1), "applied");
  assert.equal(stepColumn(accepting, "saved", -1), null);
  assert.equal(stepColumn(accepting, "unknown", 1), null);
});

test("an optimistic move changes only that card and clears its next moves", () => {
  const moved = moveItem([saved, applied], "a", "applied");
  assert.deepEqual(moved[0], { ...saved, status: "applied", allowed_next: [] });
  assert.equal(moved[1], applied);
});

test("the server's copy replaces the card, keeping fields it does not carry", () => {
  const board = [{ ...saved, score: 80 }, { ...applied, score: null }];
  const next = replaceItem(board, { id: "a", status: "applied", allowed_next: ["interview"] });
  assert.deepEqual(next[0], { ...saved, score: 80, status: "applied", allowed_next: ["interview"] });
  assert.equal(next[1], board[1]);
});

test("messages name the Statuses", () => {
  assert.equal(movedMessage("interview"), "Moved to Interview");
  assert.equal(orList([]), "");
  assert.equal(orList(["applied"]), "Applied");
  assert.equal(orList(["applied", "withdrawn"]), "Applied or Withdrawn");
  assert.equal(orList(["interview", "rejected", "withdrawn"]), "Interview, Rejected or Withdrawn");
});

test("screen-reader announcements use the title and Status names", () => {
  assert.equal(
    announceStart(saved),
    "Picked up Backend Intern, in Saved. It can move to Applied or Withdrawn.",
  );
  assert.equal(announceStart(offer), "Picked up SDE, in Offer. Its Status cannot change.");
  assert.equal(announceOver(saved, "applied"), "Backend Intern is over Applied. Drop to move it there.");
  assert.equal(announceOver(saved, "interview"), "Backend Intern cannot move to Interview.");
  assert.equal(announceOver(saved, "saved"), "Backend Intern is back over Saved.");
  assert.equal(announceOver(saved, null), "Backend Intern is not over a column.");
  assert.equal(announceEnd(saved, "withdrawn"), "Backend Intern dropped on Withdrawn.");
  assert.equal(announceEnd(saved, "offer"), "Backend Intern was not moved. It stays in Saved.");
  assert.equal(announceEnd(saved, null), "Backend Intern was not moved. It stays in Saved.");
  assert.equal(announceCancel(saved), "Moving Backend Intern was cancelled. It stays in Saved.");
});

test("a reload re-applies the moves still in flight on top of what it fetched", () => {
  const fetched = [saved, applied];
  assert.deepEqual(withPendingMoves(fetched, new Map()), fetched);
  const merged = withPendingMoves(fetched, new Map([["a", "applied" as const]]));
  assert.deepEqual(merged[0], { ...saved, status: "applied", allowed_next: [] });
  assert.equal(merged[1], applied); // untouched
  // A pending id the reload no longer has is ignored.
  assert.deepEqual(withPendingMoves([applied], new Map([["gone", "offer" as const]])), [applied]);
});

test("a move's answer is classified; network errors and 5xx are unknown", () => {
  assert.equal(moveOutcome(true, 200), "moved");
  assert.equal(moveOutcome(false, 401), "signed-out");
  assert.equal(moveOutcome(false, 409), "conflict");
  assert.equal(moveOutcome(false, 404), "gone");
  assert.equal(moveOutcome(false, 500), "unknown");
  assert.equal(moveOutcome(false, 503), "unknown");
  assert.equal(moveOutcome(false, undefined), "unknown");
});

test("a 409 freezes the card where it was until the reload", () => {
  const moved = moveItem([saved, applied], "a", "applied");
  const after = applyConflict(moved, "a", "saved", { allowed: ["withdrawn"] });
  assert.deepEqual(after[0], { ...saved, status: "saved", allowed_next: [] });
  assert.equal(after[1], moved[1]);
  // A body naming the current Status puts the card there with the server's allowed moves.
  const named = applyConflict(moved, "a", "saved", { current: "interview", allowed: ["offer", "bogus"] });
  assert.deepEqual(named[0], { ...saved, status: "interview", allowed_next: ["offer"] });
  assert.deepEqual(conflictInfo(undefined), { current: null, allowed: [] });
  assert.deepEqual(conflictInfo({ allowed: "applied" }), { current: null, allowed: [] });
});

test("the reload waits for the last move, and is immediate after a failure", () => {
  assert.equal(refreshDelay(1, false), null);
  assert.equal(refreshDelay(2, true), null);
  assert.equal(refreshDelay(0, false), REFRESH_DEBOUNCE_MS);
  assert.equal(refreshDelay(0, true), 0);
});

test("shouldSettle: only menu moves, never under reduced motion", () => {
  assert.equal(shouldSettle("menu", false), true);
  assert.equal(shouldSettle("drag", false), false);
  assert.equal(shouldSettle("menu", true), false);
  assert.equal(shouldSettle("drag", true), false);
});

test("the board's column strip only adds layout to the ScrollStrip it is rendered by", () => {
  const classes = BOARD_SCROLLER_CLASS.split(/\s+/);
  assert.ok(classes.includes("snap-x"));
  // Never undo the strip's load-bearing `relative`, never size it to its content.
  assert.ok(!classes.some((c) => /^(\w+:)?(static|fixed|absolute|sticky)$/.test(c)));
  assert.ok(!classes.some((c) => c.startsWith("w-max") || c.startsWith("min-w-[")));
});

test("board columns are full-height drop targets (spec-fresher-polish)", () => {
  assert.ok(BOARD_SCROLLER_CLASS.split(/\s+/).includes("items-stretch"));
  assert.match(BOARD_COLUMN_MIN_HEIGHT_CLASS, /^min-h-/);
});
