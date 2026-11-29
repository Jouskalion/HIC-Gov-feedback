import { date, esc, isManager, statuses } from "./ui.js";
import { appState } from "./state.js";

export function canWork(ticket) {
  const user = appState.user;
  return isManager() || (user.role === "rectifier" && user.department_id === ticket.department_id
    && (ticket.assignee_id == null || ticket.assignee_id === user.id));
}

export function ticketStage(t) {
  if (t.status === "feedback")
    return t.disposition === "invalid" ? "说明待确认" : "整改结果待确认";
  if (t.status === "closed")
    return t.disposition === "invalid" ? "解释已归档" : "整改已办结";
  return statuses[t.status]?.[0] || "处理中";
}

export function ticketActionTitle(e) {
  return (
    {
      create: "提交评价",
      dispatch: "派发工单",
      valid: "核实为有效差评",
      invalid: "提交核实说明",
      plan: "保存整改方案",
      feedback: "提交整改结果",
      accept: "评价人接受结果",
      reopen: "评价人退回处理",
      remind: "监督催办",
    }[e.action] ||
    statuses[e.to_status]?.[0] ||
    "更新记录"
  );
}

export function ticketNext(t) {
  const staff = t.assignee || "责任部门工作人员";
  if (t.status === "pending")
    return {
      owner: "管理 / 监督人员",
      title: "等待受理与派发",
      detail: "下一步将指定整改专员核实您的反馈。",
      mine: isManager(),
    };
  if (t.status === "dispatched")
    return {
      owner: staff,
      title: "正在核实问题",
      detail: "工作人员将结合服务记录形成核实依据；必要时会补充说明。",
      mine: canWork(t),
    };
  if (t.status === "rectifying")
    return {
      owner: staff,
      title: t.plan ? "正在落实整改方案" : "正在制定整改方案",
      detail: t.plan
        ? "整改完成后将提交结果，等待评价人确认。"
        : "保存具体方案并落实后，再提交整改结果。",
      mine: canWork(t),
    };
  if (t.status === "feedback")
    return {
      owner: "评价人",
      title: t.disposition === "invalid" ? "请阅读核实说明" : "请查看整改结果",
      detail: "您可以接受结果，也可以说明不接受的原因并退回处理。",
      mine: appState.user.role === "citizen" && appState.user.id === t.user_id,
    };
  return {
    owner: "无需继续操作",
    title:
      t.disposition === "invalid" ? "说明已获确认并归档" : "整改结果已获确认",
    detail:
      t.disposition === "invalid"
        ? "此记录为说明解释归档，不计入有效差评整改完成数。"
        : "评价人已确认接受整改结果，完整记录仍可查阅。",
    mine: false,
  };
}

export function ticketProgress(t) {
  const next = ticketNext(t),
    index = {
      pending: 0,
      dispatched: 1,
      rectifying: 2,
      feedback: 3,
      closed: 4,
    }[t.status];
  const labels =
    t.disposition === "invalid"
      ? ["已提交", "核实问题", "形成说明", "群众确认", "解释归档"]
      : ["已提交", "核实问题", "落实整改", "群众确认", "整改办结"];
  return `<section class="progress-summary"><div class="progress-heading"><span class="badge ${statuses[t.status][1]}">${ticketStage(t)}</span><small>最近更新 ${date(t.updated_at)}</small></div><h3>${next.title}</h3><p>${next.detail}</p><div class="progress-owner"><span>当前由 <b>${esc(next.owner)}</b> 处理</span><strong>${next.mine ? "需要您操作，请查看下方处理区" : t.status === "closed" ? "已完成" : "您可稍后再查看进展"}</strong></div><ol class="process-track">${labels.map((x, i) => `<li class="${i < index ? "done" : i === index ? "current" : ""}" ${i === index ? 'aria-current="step"' : ""}><span>${i < index ? "✓" : i + 1}</span>${x}</li>`).join("")}</ol></section>`;
}
