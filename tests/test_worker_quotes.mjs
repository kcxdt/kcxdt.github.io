import assert from "node:assert/strict";
import worker from "../timer/worker.js";

globalThis.fetch = () => { throw new Error("retired Worker contacted an upstream"); };
for (const method of ["GET", "OPTIONS", "POST"]) {
  const reply = await worker.fetch(new Request("https://example.com/quotes?s=AAPL", {method}));
  assert.equal(reply.status, 410);
}
await worker.scheduled();
console.log("Retired Worker serves no prices and dispatches no legacy builds.");
