import assert from "node:assert/strict";
import test from "node:test";
import { bubbles, plain } from "./format.js";

test("markdown becomes plain text", () => {
  assert.equal(plain("## Plan\n\n**Lunch** with [Priya](https://x.co/p)\n- one\n* two\n`code`"),
    "Plan\n\nLunch with Priya (https://x.co/p)\n• one\n• two\ncode");
});

test("long replies split at boundaries, never mid-word", () => {
  const para = "This is a sentence. ".repeat(60).trim();
  const parts = bubbles(`${para}\n\n${para}`, 1800);
  assert.equal(parts.length, 2);
  assert.ok(parts.every((p) => p.length <= 1800 && p.endsWith(".")));
  assert.deepEqual(bubbles("short"), ["short"]);
});
