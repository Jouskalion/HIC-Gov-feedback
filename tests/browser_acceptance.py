"""Exercise the public UI in Chromium and measure cold navigations against real Waitress."""

import argparse
import csv
import io
import json
import sqlite3
from contextlib import ExitStack, closing
from math import ceil
from pathlib import Path
from urllib.parse import urlsplit

import zxingcpp
from live_support import isolated_server
from PIL import Image
from playwright.sync_api import expect, sync_playwright


def posted(page, path, button, status=200):
    def matches(response):
        return urlsplit(response.url).path == "/api" + path and response.request.method == "POST"

    with page.expect_response(matches) as pending:
        button.click()
    response = pending.value
    assert response.status == status, (path, response.status, response.text())
    return response.json()


def sign_in(page, base, role):
    page.goto(base)
    page.locator("#topbar [data-action=login]").click()
    form = page.locator("#login-form")
    form.locator("[name=username]").fill(role)
    form.locator("[name=password]").fill("Demo2026!")
    posted(page, "/login", form.locator("button[type=submit]"))
    expect(page.locator("#login-form:visible")).to_have_count(0)
    expect(page.locator("#main .task-grid")).to_be_visible()


def goto_page(page, name):
    page.locator(f'#sidebar [data-page="{name}"]').click()


def create_case(page, scenario, channel):
    goto_page(page, "cases")
    page.locator("[data-action=new-case]").click()
    form = page.locator("#case-form")
    form.locator("[name=scenario]").select_option(scenario)
    form.locator("[name=channel]").select_option(channel)
    cid = posted(page, "/cases", form.locator("button[type=submit]"), 201)["id"]
    expect(page.locator(f'#case-table tr:has([data-id="{cid}"])')).to_have_count(1)
    return cid


def invitation(page, cid):
    goto_page(page, "cases")
    posted(page, "/messages", page.locator(f'[data-action=invite][data-id="{cid}"]'), 201)
    sms = page.locator("#invite-url").input_value()
    pixels = page.locator("#qrcode").screenshot()
    decoded = zxingcpp.read_barcode(Image.open(io.BytesIO(pixels)))
    assert decoded is not None, "Could not scan the rendered QR code"
    assert decoded.text == page.locator("#onsite-url").get_attribute("href")
    page.locator("#dialog .close").click()
    return sms, decoded.text


def evaluate(page, rating, target, channel, comment, survey=False):
    form = page.locator("#evaluation-form")
    expect(form.locator("[name=channel]")).to_have_value(channel)
    form.locator(f'[name=target][value="{target}"]').check()
    form.locator(f'[name=rating][value="{rating}"]').check()
    form.locator("[name=comment]").fill(comment)
    record = posted(page, "/evaluations", form.locator("button[type=submit]"), 201)
    questionnaire = page.locator("#survey-form")
    expect(questionnaire).to_be_visible()
    expect(questionnaire.locator(".survey-receipt")).to_contain_text(
        f"PJ-{record['evaluation_id']:05d}"
    )
    expect(questionnaire.locator(".likert")).to_have_count(5)
    expect(questionnaire.locator(".tlx-row")).to_have_count(6)
    if not survey:
        questionnaire.get_by_text("稍后填写", exact=True).click()
        return record
    for i in range(5):
        questionnaire.locator(f'[name=q{i}][value="4"]').check()
    for i in range(6):
        slider = questionnaire.locator(f"[name=t{i}]")
        slider.focus()
        slider.press("Home")
        for _ in range(i * 2):
            slider.press("ArrowRight")
        questionnaire.locator(f"[name=confirmed{i}]").check()
    scores = posted(page, "/surveys", questionnaire.locator("button[type=submit]"), 201)
    assert scores == {"usability_score": 75, "workload_score": 25.0}, scores
    return record


def open_ticket(page, tid):
    goto_page(page, "tickets")
    page.locator(f'#ticket-table [data-action=ticket][data-id="{tid}"]').click()
    expect(page.locator("#dialog-title")).to_have_text(f"工单 GD-{tid:05d}")


def ticket_action(page, tid, action, expected_status, note="", assignee=None):
    if not page.locator(f'#ticket-form[data-id="{tid}"]').is_visible():
        open_ticket(page, tid)
    form = page.locator("#ticket-form")
    if assignee is not None:
        form.locator("[name=assignee_id]").select_option(str(assignee))
    form.locator("[name=detail]").fill(note)
    change = posted(page, f"/tickets/{tid}/actions", form.locator(f'button[value="{action}"]'))
    assert change["status"] == expected_status, change
    expect(page.locator("#dialog .timeline-item").last).to_contain_text(
        note
        or {
            "dispatch": "已派发",
            "accept": "接受",
        }[action]
    )
    page.locator("#dialog .close").click()


def role_workflows(browser, base, database):
    errors = []
    with ExitStack() as stack:
        pages = {}
        for role in ("citizen", "window", "admin", "rectifier", "supervisor"):
            context = stack.enter_context(
                browser.new_context(viewport={"width": 1280, "height": 800})
            )
            page = context.new_page()
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            sign_in(page, base, role)
            pages[role] = page
        citizen, window, admin, staff, supervisor = (
            pages[n] for n in ("citizen", "window", "admin", "rectifier", "supervisor")
        )
        before = citizen.request.get(base + "/api/public/stats").json()
        staff_id = staff.request.get(base + "/api/session").json()["user"]["id"]
        initial_groups = supervisor.request.get(base + "/api/analytics").json()[
            "scenario_summaries"
        ]
        initial_counts = {
            g["group"]: g["n"] for g in initial_groups if g["instrument"] == "course5"
        }

        # A: complete a web evaluation and use a real SMS invitation for a second target.
        a = create_case(citizen, "A", "web")
        citizen.locator(f'#case-table [data-action=evaluate][data-id="{a}"]').click()
        assert (
            evaluate(citizen, 5, "service", "web", "网办流程清晰。", survey=True)["ticket_id"]
            is None
        )
        sms, _ = invitation(citizen, a)
        citizen.goto(sms)
        assert evaluate(citizen, 4, "guide", "sms", "短信链接可以补评指南。")["ticket_id"] is None

        # B: the window creates a case, then a mobile citizen follows the code from its pixels.
        b = create_case(window, "B", "onsite")
        _, qr = invitation(window, b)
        mobile_context = stack.enter_context(
            browser.new_context(
                viewport={"width": 390, "height": 844},
                is_mobile=True,
                has_touch=True,
                device_scale_factor=1,
            )
        )
        mobile = mobile_context.new_page()
        mobile.on("pageerror", lambda exc: errors.append(str(exc)))
        mobile.goto(qr)
        login = mobile.locator("#login-form")
        login.locator("[name=username]").fill("citizen")
        login.locator("[name=password]").fill("Demo2026!")
        posted(mobile, "/login", login.locator("button[type=submit]"))
        result = evaluate(
            mobile, 1, "service", "onsite", "材料告知有遗漏，现场多次往返。", survey=True
        )
        tid = result["ticket_id"]
        ticket_action(admin, tid, "dispatch", "dispatched", assignee=staff_id)
        ticket_action(staff, tid, "valid", "rectifying", "已核对窗口清单，确有告知遗漏。")
        ticket_action(staff, tid, "plan", "rectifying", "统一材料清单并培训窗口人员。")
        ticket_action(staff, tid, "feedback", "feedback", "已更新清单并发送完整指引。")
        ticket_action(citizen, tid, "accept", "closed")
        open_ticket(supervisor, tid)
        review = supervisor.locator("#review-form")
        review.locator("[name=disposition]").select_option("valid")
        review.locator("[name=reason]").fill("独立核对办理记录与材料清单。")
        posted(supervisor, f"/tickets/{tid}/review", review.locator("button[type=submit]"))
        expect(supervisor.locator("#toast")).to_contain_text("独立复核已保存")
        supervisor.locator("#dialog .close").click()

        # C: an explanation is disputed and rechecked, then archived after citizen acceptance.
        c = create_case(citizen, "C", "web")
        citizen.locator(f'#case-table [data-action=evaluate][data-id="{c}"]').click()
        dispute = evaluate(citizen, 2, "window", "web", "对拒收理由有疑问。")["ticket_id"]
        ticket_action(admin, dispute, "dispatch", "dispatched", assignee=staff_id)
        ticket_action(staff, dispute, "invalid", "feedback", "已核对清单和录音，窗口完整告知。")
        ticket_action(citizen, dispute, "reopen", "dispatched", "请再复核当时出示的书面通知。")
        ticket_action(staff, dispute, "invalid", "feedback", "重新核实书面通知，已逐项列明材料。")
        ticket_action(citizen, dispute, "accept", "closed")

        goto_page(supervisor, "analytics")
        expect(supervisor.locator("#main")).to_contain_text("独立复核一致 1 / 1")
        with supervisor.expect_download() as download:
            supervisor.locator('a[href="/api/export/survey-summary"]').click()
        rows = list(
            csv.DictReader(io.StringIO(Path(download.value.path()).read_text(encoding="utf-8-sig")))
        )
        exported_counts = {
            r["组别"]: int(r["样本数"])
            for r in rows
            if r["分组口径"] == "模拟场景" and r["问卷版本"] == "course5"
        }
        for group in ("A 场景好评", "B 场景差评"):
            assert exported_counts[group] == initial_counts.get(group, 0) + 1, group
        goto_page(supervisor, "rankings")
        for name in ("区域排行", "部门排行"):
            expect(supervisor.get_by_role("heading", name=name, exact=True)).to_be_visible()
        after = citizen.request.get(base + "/api/public/stats").json()
        for field, delta in {
            "total": 4,
            "positive": 2,
            "negative": 2,
            "valid": 1,
            "rectified": 1,
        }.items():
            assert after[field] - before[field] == delta, (field, before[field], after[field])
        with closing(sqlite3.connect(database)) as db:
            saved = db.execute(
                "SELECT channel FROM evaluations WHERE case_id IN (?,?,?) ORDER BY id", (a, b, c)
            ).fetchall()
            assert saved == [("web",), ("sms",), ("onsite",), ("web",)], saved
            decisions = db.execute(
                "SELECT status,disposition FROM tickets WHERE id IN (?,?) ORDER BY id",
                (tid, dispute),
            ).fetchall()
            assert decisions == [("closed", "valid"), ("closed", "invalid")], decisions
            assert (
                db.execute(
                    "SELECT task_seconds FROM surveys WHERE evaluation_id=?",
                    (result["evaluation_id"],),
                ).fetchone()[0]
                > 0
            )
        assert not errors, errors
        return {
            "roles": len(pages),
            "scenarios": ["A", "B", "C"],
            "evaluations": 4,
            "ticket_closures": 2,
            "survey_submissions": 2,
            "qr_pixels_decoded": True,
            "page_errors": errors,
        }


# Each selector requires real page data or an ECharts canvas, beyond the shell and loading placeholders.
PAGES = (
    ("public", "public", None, "#trend canvas"),
    ("rankings", "rankings", None, "#ranking-chart canvas"),
    ("dashboard", "overview", "citizen", "#main .task-grid"),
    ("cases", "cases", "citizen", "#case-table tbody tr"),
    ("evaluations", "evaluations", "citizen", "#evaluation-list .list-item"),
    ("tickets", "tickets", "admin", "#ticket-table tbody tr"),
    ("analytics", "analytics", "supervisor", "#survey-chart canvas"),
)


def page_timings(browser, base, repeats):
    result = {}
    for device, size in (("desktop", (1366, 768)), ("mobile", (390, 844))):
        result[device] = {}
        for name, route, role, selector in PAGES:
            samples = []
            for _ in range(repeats):
                with browser.new_context(
                    viewport={"width": size[0], "height": size[1]},
                    is_mobile=device == "mobile",
                    has_touch=device == "mobile",
                ) as context:
                    if role:
                        csrf = context.request.get(base + "/api/session").json()["csrf"]
                        login = context.request.post(
                            base + "/api/login",
                            data={"username": role, "password": "Demo2026!"},
                            headers={"X-CSRF-Token": csrf},
                        )
                        assert login.ok, login.status
                    page = context.new_page()
                    page.add_init_script(
                        """(() => {
                      const frame = () => {
                        const element = document.querySelector(SELECTOR);
                        if (!element || !element.getClientRects().length) return requestAnimationFrame(frame);
                        requestAnimationFrame(() => requestAnimationFrame(() => {window.courseReadyMs=performance.now()}));
                      };
                      requestAnimationFrame(frame);
                    })()""".replace("SELECTOR", json.dumps(selector))
                    )
                    page.goto(base + "/#" + route, wait_until="domcontentloaded")
                    page.wait_for_function("window.courseReadyMs > 0")
                    samples.append(round(page.evaluate("window.courseReadyMs"), 1))
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= innerWidth + 1"
                    ), (device, name, "overflow")
            ordered = sorted(samples)
            result[device][name] = {
                "samples_ms": samples,
                "p50_ms": ordered[ceil(len(samples) * 0.50) - 1],
                "p95_ms": ordered[ceil(len(samples) * 0.95) - 1],
                "max_ms": max(samples),
            }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--chromium", help="Path to an installed Chromium (default: Playwright Chromium)"
    )
    parser.add_argument("--repeats", type=int, choices=range(1, 51), default=5)
    parser.add_argument("--output", type=Path, help="Optional JSON measurements")
    args = parser.parse_args()
    with (
        isolated_server() as (base, database),
        sync_playwright() as playwright,
        playwright.chromium.launch(executable_path=args.chromium, headless=True) as browser,
    ):
        results = {
            "browser": browser.version,
            "workflow": role_workflows(browser, base, database),
            "timings": page_timings(browser, base, args.repeats),
        }
    text = json.dumps(results, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    assert all(
        page["max_ms"] <= 2000 for device in results["timings"].values() for page in device.values()
    ), "2 s budget exceeded"
