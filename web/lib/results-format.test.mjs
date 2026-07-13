import assert from "node:assert/strict";
import test from "node:test";

import { formatPercent, replyKindLabel, replyShares } from "./results-format.mjs";

test("formatPercent rounds dashboard rates", () => {
  assert.equal(formatPercent(0), "0%");
  assert.equal(formatPercent(0.424), "42%");
  assert.equal(formatPercent(Number.NaN), "0%");
});

test("replyShares preserves the human and bot composition", () => {
  assert.deepEqual(replyShares(0, 0, 0), { maintainer: 0, contributor: 0, bot: 0 });
  assert.deepEqual(replyShares(2, 1, 1), { maintainer: 50, contributor: 25, bot: 25 });
});

test("replyKindLabel never exposes internal enum names", () => {
  assert.equal(replyKindLabel("maintainer"), "Maintainer");
  assert.equal(replyKindLabel("contributor"), "Contributor");
  assert.equal(replyKindLabel("bot"), "Bot");
  assert.equal(replyKindLabel(null), "External reply");
});
