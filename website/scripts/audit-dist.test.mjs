import { test } from "node:test";
import assert from "node:assert/strict";
import { auditPage } from "./audit-dist.mjs";

const page = (head, body = "<h1>Title</h1>") =>
  `<html><head><title>T</title><meta name="description" content="D">${head}</head><body>${body}</body></html>`;
const canonical = '<link rel="canonical" href="https://auto-router.in/x">';

test("a compliant page passes", () => {
  const html = page(
    `${canonical}<script type="module" src="/_astro/a.js"></script><script type="application/ld+json">{}</script>`,
    '<h1>Title</h1><script type="application/json" id="data">{}</script>',
  );
  assert.deepEqual(auditPage(html).problems, []);
});

test("inline scripts, styles and handlers are reported", () => {
  const html = page(canonical, '<h1 style="color:red">T</h1><script>alert(1)</script><style>p{}</style><button onclick="x()">b</button>');
  const problems = auditPage(html).problems.join("\n");
  assert.match(problems, /inline script/);
  assert.match(problems, /style attribute/);
  assert.match(problems, /<style> block/);
  assert.match(problems, /event handler attribute/);
});

test("heading count and canonical rules depend on indexability", () => {
  assert.match(auditPage(page("", "<p>no heading</p>")).problems.join("\n"), /expected one <h1>, found 0/);
  assert.match(auditPage(page("")).problems.join("\n"), /without a canonical/);
  const noindex = auditPage(page('<meta name="robots" content="noindex, nofollow">'));
  assert.equal(noindex.indexable, false);
  assert.deepEqual(noindex.problems, []);
});
