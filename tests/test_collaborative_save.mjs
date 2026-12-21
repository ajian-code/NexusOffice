import assert from "node:assert/strict";
import test from "node:test";
import { createController as saving } from "../static/workspace/saving.js";

function setup() {
  const calls = [], events = [];
  const state = {
    loaded: true, mode: "edit", embedded: true,
    dirty: true, unconfirmed: true, modification: 1,
    current: { id: "a", version: "v1", savedAt: 1 },
  };
  const ctx = {
    state, view: { controls() {}, notice() {} },
    transport: {
      notifyParent: (...args) => events.push(args),
      api: async path => {
        calls.push(path);
        if (path === "/embed/save") return { previousSave: 2, unchanged: false };
        return { file: { id: "a", savedAt: calls.length >= 4 ? 3 : 2, version: "v3" } };
      },
    },
  };
  return { ctx, events, calls, controller: saving(ctx) };
}

test("a collaborator's earlier write cannot satisfy the force-save request", async () => {
  const { controller, ctx, calls } = setup();
  await controller.saveFile();
  assert.deepEqual(calls, ["/embed/context", "/embed/save", "/embed/context", "/embed/context"]);
  assert.equal(ctx.state.current.savedAt, 3);
  assert.equal(ctx.state.unconfirmed, false);
});

test("overlapping local clicks share one command until the document is persisted", async () => {
  const { controller, calls, events } = setup();
  await Promise.all([controller.saveFile(), controller.saveFile()]);
  assert.equal(calls.filter(path => path === "/embed/save").length, 1);
  assert.equal(events.filter(([event]) => event === "saved").length, 1);
});

test("each queued host request receives its own response", async () => {
  const { controller, events } = setup();
  await Promise.all([controller.saveFile("first"), controller.saveFile("second")]);
  assert.deepEqual(events.filter(([n]) => n === "saved").map(([,v]) => v.requestId), ["first", "second"]);
});

test("a newer change remains dirty and blocks navigation", async () => {
  const { controller, ctx } = setup();
  const closing = controller.saveBeforeLeaving();
  ctx.state.modification++;
  await assert.rejects(closing, /新的修改/);
  assert.equal(ctx.state.dirty, true);
});

test("a successful command with a failed write never confirms", async () => {
  const { controller, ctx, events } = setup();
  let n = 0;
  ctx.transport.api = async () => ++n === 1 ? {} : n === 2 ? { previousSave: 1 } :
    { file: { savedAt: 3 }, saveError: { at: 10, code: "EXTERNAL_AUTH_REJECTED" } };
  await assert.rejects(controller.saveFile(), error => error.code === "EXTERNAL_AUTH_REJECTED");
  assert.equal(ctx.state.unconfirmed, true);
  assert.equal(events.some(([name]) => name === "saved"), false);
});

test("an unchanged response is checked again while the editor flushes input", async () => {
  const { controller, ctx } = setup();
  let requests = 0;
  ctx.transport.api = async path => path === "/embed/save"
    ? { previousSave: 1, unchanged: ++requests === 1 }
    : { file: { savedAt: requests < 2 ? 1 : 2, version: "v2" } };
  await controller.saveFile();
  assert.equal(requests, 2);
  assert.equal(ctx.state.confirmedVersion, "v2");
});

test("no changes cannot clear unconfirmed edits", async () => {
  const { controller, ctx } = setup();
  ctx.transport.api = async path => path === "/embed/save"
    ? { previousSave: 1, unchanged: true } : { file: { savedAt: 1 } };
  await assert.rejects(controller.saveBeforeLeaving(), error => error.code === "SAVE_UNCONFIRMED");
  assert.equal(ctx.state.unconfirmed, true);
});

test("an obsolete context cannot finish a replaced session's save", async () => {
  const { controller, ctx, events } = setup();
  let release;
  ctx.transport.api = () => new Promise(resolve => { release = resolve; });
  const request = controller.saveFile();
  const previous = ctx.state.pendingSave;
  clearTimeout(previous.timer);
  previous.reject(new Error("disconnected"));
  ctx.state.pendingSave = null;
  release({ file: { savedAt: 5 } });
  await assert.rejects(request, /disconnected/);
  assert.equal(events.some(([event]) => event === "saved"), false);
});

test("a different receipt cannot clear the current draft", async () => {
  const { controller, ctx, events } = setup();
  ctx.transport.api = async path => path === "/embed/save"
    ? {previousSave:1,receipt:"our-write", unchanged:false}
    : {file:{savedAt:2}, saveRequestId:"peer",recentSaveIds:["peer"]};
  await assert.rejects(controller.saveFile(),e=>e.code==="SAVE_UNCONFIRMED");
  assert.equal(ctx.state.dirty,true);
  assert.equal(events.some(([event])=>event==="saved"),false);
});
