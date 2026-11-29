export function invitationLinks(origin, token) {
  const sms = new URL("/", origin);
  sms.searchParams.set("invite", token);
  sms.hash = "cases";
  const onsite = new URL(sms);
  onsite.searchParams.set("channel", "onsite");
  return { sms: sms.href, onsite: onsite.href };
}

export function invitationChannel(params) {
  return params.get("channel") === "onsite" ? "onsite" : "sms";
}
