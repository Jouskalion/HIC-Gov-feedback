import test from "node:test";
import assert from "node:assert/strict";
import { invitationChannel, invitationLinks } from "../static/js/invitations.js";
import { evaluationReceipt, surveyDialog, surveyPayload } from "../static/js/evaluations.js";
import { appState } from "../static/js/state.js";
import { canWork, ticketActionTitle, ticketNext, ticketStage } from "../static/js/ticket-presentation.js";
import { lineChart } from "../static/js/charts.js";
import { dashboard } from "../static/js/dashboard.js";

test("QR and SMS preserve the same token and record distinct channels", () => {
  const links = invitationLinks("http://localhost:5100", "sample+token");
  for (const [label, link] of Object.entries(links)) {
    const url = new URL(link);
    assert.equal(url.searchParams.get("invite"), "sample+token");
    assert.equal(url.hash, "#cases");
    assert.equal(invitationChannel(url.searchParams), label);
  }
  assert.equal(invitationChannel(new URLSearchParams("invite=legacy")), "sms");
});

test("evaluation receipt automatically contains the optional five-question and six-dimension survey", () => {
  const dialog = { open: false, showModal() { this.open = true; } };
  globalThis.document = { querySelector: selector => selector === "#dialog" ? dialog : null };
  evaluationReceipt({ evaluation_id: 90, ticket_id: 32 }, { target:"service", rating:2, channel:"onsite" });
  assert.equal(dialog.open, true);
  assert.match(dialog.innerHTML, /PJ-00090/);
  assert.match(dialog.innerHTML, /GD-00032/);
  assert.match(dialog.innerHTML, /id="survey-form"/);
  assert.match(dialog.innerHTML, /稍后填写/);
  assert.equal((dialog.innerHTML.match(/class="likert"/g) || []).length, 5);
  assert.equal((dialog.innerHTML.match(/class="tlx-row"/g) || []).length, 6);
});

test("switching survey versions retains the receipt and timer for the same evaluation", () => {
  const dialog = {open:true};
  const previous = {dataset:{id:"8",started:"1250"},querySelector:()=>({outerHTML:'<aside>原回执</aside>'})};
  globalThis.document = {querySelector:selector => selector === "#dialog" ? dialog : previous};
  surveyDialog(8, "sus10");
  assert.match(dialog.innerHTML,/data-started="1250"/);
  assert.match(dialog.innerHTML,/原回执/);
  assert.equal((dialog.innerHTML.match(/class="likert"/g) || []).length, 10);
});

test("survey submission carries elapsed seconds and all actual scores", () => {
  for (const [instrument,count] of [["course5",5],["sus10",10]]) {
    const data = new FormData();
    data.set("instrument", instrument);
    for (let i=0;i<count;i++) data.set("q"+i, String(i%5+1));
    for (let i=0;i<6;i++) data.set("t"+i, String(i*20));
    const payload = surveyPayload(data, "123", "500", 12345);
    assert.equal(payload.task_seconds, 11.845);
    assert.equal(payload.evaluation_id, 123);
    assert.equal(payload.answers.length, count);
    assert.deepEqual(payload.tlx,[0,20,40,60,80,100]);
  }
});

test("assigned staff, same-department observers, and legacy unassigned cases", () => {
  const ticket = {status:"rectifying", department_id:2, assignee_id:12};
  appState.user = {id:13, role:"rectifier", department_id:2};
  assert.equal(canWork(ticket),false);
  assert.equal(ticketNext(ticket).mine,false);
  appState.user.id=12;
  assert.equal(canWork(ticket),true);
  assert.equal(canWork({...ticket, assignee_id:null}),true);
  appState.user.department_id=3;
  assert.equal(canWork(ticket),false);
});

test("invalid explanations and completed repairs have distinct workflow labels", () => {
  assert.equal(ticketStage({status:"closed",disposition:"invalid"}),"解释已归档");
  assert.equal(ticketStage({status:"closed",disposition:"valid"}),"整改已办结");
  assert.equal(ticketActionTitle({action:"reopen"}),"评价人退回处理");
});

test("missing chart library leaves a readable fallback", () => {
  const el = {};
  globalThis.window={};
  globalThis.document={getElementById:()=>el};
  lineChart("trend",[{date:"2026-01-03",count:3}]);
  assert.match(el.innerHTML,/图表暂不可用/);
});

test("citizen dashboard renders an active ticket and its status badge", async (t) => {
  const main = {};
  const oldDocument = globalThis.document;
  const oldUser = appState.user;
  const oldCases = appState.cache.cases;
  t.after(() => {
    globalThis.document = oldDocument;
    appState.user = oldUser;
    appState.cache.cases = oldCases;
  });
  globalThis.document = {querySelector: () => main};
  appState.user = {id: 1, name: "测试群众", role: "citizen"};
  const ticket = {id: 12, status: "pending", user_id: 1, title: "模拟办件",
    updated_at: "2026-11-29T12:00:00+08:00", due_at: "2026-12-04T12:00:00+08:00"};
  t.mock.method(globalThis, "fetch", async (url) =>
    new Response(JSON.stringify({items: url === "/api/tickets" ? [ticket] : []})));
  await dashboard(appState.generation);
  assert.match(main.innerHTML, /待受理/);
  assert.match(main.innerHTML, /data-action="ticket" data-id="12"/);
});
