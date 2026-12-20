const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const assert = require("node:assert/strict");
const test = require("node:test");

const script = readFileSync(join(__dirname, "../index.html"), "utf8").match(/<script>([\s\S]+)<\/script>/)[1];

function loadFunction(name) {
  const start = script.indexOf("function " + name + "(");
  const end = script.indexOf("\n}\n", start) + 2;
  const prefix = script.slice(start - 6, start) === "async " ? "async " : "";
  assert.ok(start >= 0 && end > start, name);
  return prefix + script.slice(start, end);
}

const weightFromPositions = runInNewContext(loadFunction("weightFromPositions") + "\nweightFromPositions");

function word(text, left, top, width) {
  return {text, bbox:{x0:left, y0:top, x1:left + width, y1:top + 16}};
}

function receipt(tare, gross, net, time, offset = 0) {
  return [word(time, offset + 60, 102, 45),
    word(gross, offset + 190, 113, 70), word("kg", offset + 264, 113, 20),
    word(tare, offset + 205, 148, 55), word("kg", offset + 264, 148, 20),
    word(net, offset + 205, 192, 55), word("kg", offset + 264, 192, 20)];
}

function assertWeight(result, gross, time, net) {
  assert.ok(result);
  assert.deepEqual([result.gross, result.time, result.net], [gross, time, net]);
}

test("uses the gross row's clock when OCR omits the tare clock", () => {
  assertWeight(weightFromPositions(receipt("9,710", "19,410", "9,700", "09:11")), "19410", "09:11", "9700");
});

test("finds the second weighing and accepts matching duplicate copies", () => {
  const copy = offset => [word("08:39", offset + 70, 100, 45),
    word("«18,590", offset + 190, 100, 70), word("O", offset + 268, 100, 12),
    word("08:49", offset + 70, 145, 45), word("36.940", offset + 190, 145, 70),
    word("0", offset + 268, 145, 12), word("18,350", offset + 190, 200, 70)];
  assertWeight(weightFromPositions([...copy(0), ...copy(350)]), "36940", "08:49", "18350");
});

test("rejects inconsistent net and refuses to borrow a clock from the other copy", () => {
  assert.equal(weightFromPositions(receipt("9,710", "19,410", "9,701", "09:11")), null);
  const targetWithoutClock = receipt("9,710", "19,410", "9,700", "09:11", 170).slice(1);
  const nearby = [word("09:02", 130, 112, 45), word("18,040", 210, 112, 60)];
  assert.equal(weightFromPositions([...targetWithoutClock, ...nearby]), null);
});

test("reports a conflict when two copies indicate different verified weights", () => {
  const copies = [...receipt("9,710", "19,410", "9,700", "09:11"),
    ...receipt("9,870", "12,240", "2,370", "14:30", 420)];
  assert.equal(weightFromPositions(copies).conflict, true);
});

test("falls back to numeric OCR when the initial model request fails", async () => {
  const file = {name:"receipt.jpg", size:100};
  const elements = new Map();
  const el = id => {
    if (!elements.has(id)) elements.set(id, {value:"", files:[file]});
    return elements.get(id);
  };
  let submitted;
  const context = {
    keys:["date", "time", "vehicle", "gross"], el, retry:{}, protectedPhotos:new WeakSet(), registeringPhoto:false,
    showWeightStatus(){}, status(){}, syncReceivedDate(){el("received").value = el("date").value;},
    cropWeights:async () => ({}), AbortController, setTimeout, clearTimeout,
    fetch:async (url, request) => request.headers["X-Allbaro-Scan-Mode"] === "full" ?
      {ok:false, json:async () => ({error:"Model returned an invalid response"})} :
      {ok:true, json:async () => ({fields:{date:"2026-12-18", vehicle:"0670"}})},
    numericOCR:async () => ({gross:"19410", time:"09:11", net:"9700"}),
    registerPhoto:async () => {submitted = [el("gross").value, el("time").value, el("net").value];}
  };
  const functions = ["dateFromOCR", "confirmHeader", "readSelectedPhoto"].map(loadFunction).join("\n");
  await runInNewContext(functions + "\nreadSelectedPhoto()", context);
  assert.deepEqual(submitted, ["19410", "09:11", "9700"]);
});
