/* test.js — the acceptance tests in the evidence contract, no browser needed.
 *
 *   node test.js
 *
 * Contract: docs/reviews/2026-12-02-pluto-evidence-contract.md
 */
"use strict";

var fs = require("fs");
var path = require("path");
var app = require("./app.js");

var fail = JSON.parse(fs.readFileSync(path.join(__dirname, "bench/fixtures/fixture-fail.json"), "utf8"));
var pass = JSON.parse(fs.readFileSync(path.join(__dirname, "bench/fixtures/fixture-pass.json"), "utf8"));

var passCount = 0;
var failures = [];

function ok(cond, name) {
  if (cond) { passCount += 1; return; }
  failures.push(name);
  console.error("FAIL: " + name);
}
function clone(o) { return JSON.parse(JSON.stringify(o)); }
function rowFor(html, id) {
  var m = new RegExp('<tr class="gate gate-[a-z_]+"><th scope="row">' + id + "</th>[\\s\\S]*?</tr>").exec(html);
  return m ? m[0] : "";
}

var failHtml = app.render(fail);
var passHtml = app.render(pass);

/* --- fail fixture ------------------------------------------------------- */
ok(/class="verdict">FAIL</.test(failHtml), "1. fail fixture renders FAIL");
var r5 = rowFor(failHtml, "R5");
ok(r5.indexOf("1,688") >= 0 && r5.indexOf("256") >= 0, "2. R5 shows 1,688 against 256");
ok(failHtml.indexOf("33.3 ms is not met") >= 0, "3. the target sentence is built from perf.target_ms");
ok(/not judged/.test(rowFor(failHtml, "R2")), "4. R2 says not judged");

/* --- pass fixture ------------------------------------------------------- */
ok(/class="verdict">PASS</.test(passHtml), "5. pass fixture renders PASS");
ok(!/status-fail|gate-fail|band-fail/.test(passHtml), "5b. no FAIL styling anywhere on a pass");

var passR5 = rowFor(passHtml, "R5");
ok(passR5.indexOf("180") >= 0 && passR5.indexOf("256") >= 0, "6. pass R5 shows 180 against 256");

/* --- both --------------------------------------------------------------- */
var ids = function (html) {
  return (html.match(/<th scope="row">(R\d+[a-z]*)<\/th>/g) || []).map(function (s) {
    return s.replace(/<[^>]+>/g, "");
  });
};
var order = ids(failHtml);
ok(order.length === fail.gates.length, "7. one row per gate (" + order.length + ")");
// The contract's own example: R0, R1a, R1b, R1, R2 … R8, R10 (not a string sort).
var expected = [
  "R0", "R1a", "R1b", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8",
];
ok(JSON.stringify(order) === JSON.stringify(expected),
   "7b. gates sort by number then letter, got " + order.join(","));

function offlineSafe(html) {
  var bad = [];
  (html.match(/(?:src|href)="([^"]*)"/g) || []).forEach(function (attr) {
    var url = attr.replace(/^[a-z]+="/i, "").replace(/"$/, "");
    if (!(url.indexOf("./") === 0 || url.charAt(0) === "#" || url.indexOf("data:") === 0)) bad.push(url);
  });
  return bad;
}
ok(offlineSafe(failHtml).length === 0, "8. rendered page links nothing outside itself");
var indexHtml = "";
try { indexHtml = fs.readFileSync(path.join(__dirname, "index.html"), "utf8"); } catch (e) { /* optional */ }
if (indexHtml) ok(offlineSafe(indexHtml).length === 0, "8b. index.html links nothing outside itself");

var noPoints = clone(fail);
noPoints.memory.points = [];
var noPointsHtml = "";
try { noPointsHtml = app.render(noPoints); } catch (e) { noPointsHtml = "threw " + e; }
// The memory panel must not draw a chart; the frame-time scale is a different
// section and is allowed to be an <svg>.
function section(html, id) {
  var m = new RegExp('<section class="panel" id="' + id + '">[\\s\\S]*?</section>').exec(html);
  return m ? m[0] : "";
}
ok(section(noPointsHtml, "memory").indexOf("<svg") < 0 && noPointsHtml.indexOf("threw") < 0,
   "9. no samples: no memory chart, no throw");

var onePoint = clone(fail);
onePoint.memory.points = [{ t_s: 0, named_mb: 300 }];
var oneHtml = app.render(onePoint);
ok(oneHtml.indexOf("NaN") < 0, "10. one sample: no NaN");

var noGates = clone(fail);
noGates.gates = [];
ok(/class="verdict">NOT JUDGED</.test(app.render(noGates)), "11. no gates is NOT JUDGED");

var changed = clone(fail);
changed.perf.median_ms = 99.9;
ok(app.render(changed) !== failHtml, "12. changing a number changes the page");

var withRetired = clone(pass);
withRetired.gates.push({ id: "R9", title: "Retired lever", status: "retired", detail: "was rejected" });
var retiredHtml = app.render(withRetired);
ok(/class="verdict">PASS</.test(retiredHtml), "13. a retired gate does not change the verdict");
ok(/class="status">retired</.test(retiredHtml), "13b. a retired status has no status colour");

/* A file that disagrees with its own gates must render FAIL (D2, fail-safe). */
var disagree = clone(pass);
disagree.verdict = "FAIL";
ok(/class="verdict">FAIL</.test(app.render(disagree)), "14. a stated verdict that disagrees renders FAIL");

console.log("test.js: " + passCount + " passed, " + failures.length + " failed");
if (failures.length) process.exit(1);
