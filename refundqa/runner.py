import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from . import store
from .config import ORIGIN
from .plans import Proposal, Rule, evidence_check


def browser_args():
    supplied = os.getenv("REFUND_BROWSER")
    chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    executable = supplied or (str(chrome) if chrome.is_file() else None)
    return {"headless": True, "executable_path": executable}


async def inspect_build(plan_id, build):
    record = store.get_plan(plan_id)
    if not record or not record["approved_at"] or build not in ("v1", "v2"):
        raise ValueError("승인된 검사표와 등록된 빌드가 필요합니다.")
    rule, plan = Rule(**record["rule"]), Proposal(**record["proposal"])
    if rule.scene == "expiry" and rule.revision != store.revision():
        raise ValueError("기간 기준 버전이 변경됐습니다.")
    evidence_check(plan, rule)
    origin = urlsplit(ORIGIN)
    if origin.scheme != "http" or origin.hostname not in ("localhost", "127.0.0.1", "::1") or origin.path:
        raise ValueError("가상 주문 서버는 이 호스트의 루프백 주소여야 합니다.")
    checks, trials = [], []
    trial, captured = None, None
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**browser_args())
            try:
                page = await browser.new_page()
                page.set_default_timeout(8000)
                for index, step in enumerate(plan.steps, 1):
                    if step.op == "reset":
                        trial = store.create_trial(build, step.balance, step.age)
                        trials.append(trial)
                        captured = None
                        await page.goto(f"{ORIGIN}/lab/{trial}", wait_until="domcontentloaded")
                        if await page.locator("body").get_attribute("data-build") != build:
                            raise ValueError("주문 화면과 요청 빌드가 다릅니다.")
                    elif step.op == "request":
                        endpoint = f"{ORIGIN}/api/lab/{trial}"
                        await page.get_by_label("환불 요청 금액").fill(str(step.amount))
                        async with page.expect_response(lambda resp: resp.url == endpoint and resp.request.method == "POST") as event:
                            await page.get_by_role("button", name="환불 요청", exact=True).click()
                        response = await event.value
                        if not response.ok:
                            raise ValueError("시연 API에 접근할 수 없습니다.")
                        captured = await response.json()
                        if captured.get("trial") != trial or captured.get("build") != build:
                            raise ValueError("응답 주문 또는 빌드가 화면과 다릅니다.")
                        await page.wait_for_function(
                            "seq => document.querySelector('[role=status]').dataset.seq === String(seq)",
                            arg=captured["attempt"])
                    elif step.op == "observe":
                        message = page.get_by_role("status")
                        await message.wait_for(state="visible")
                        actual = {"code": captured["code"], "message": await message.inner_text()}
                        expected = {"code": step.code, "message": step.message}
                        checks.append({"step": index, "type": "화면·응답", "expected": expected, "actual": actual,
                                       "matched": expected == actual, "quote": step.quote})
                    else:
                        observed = store.trial_info(trial)["transactions"]
                        checks.append({"step": index, "type": "거래 건수", "expected": {"count": step.value},
                                       "actual": {"count": observed}, "matched": observed == step.value, "quote": step.quote})
            finally:
                await browser.close()
    except Exception:
        return {"status": "blocked", "checks": checks,
                "note": "실제 브라우저, 주문 서버 또는 빌드를 확인하지 못했습니다. 환경 확인 후 재검증해 주세요."}
    finally:
        for key in trials:
            store.remove_trial(key)
    passed = bool(checks) and all(c["matched"] for c in checks)
    return {"status": "passed" if passed else "failed", "checks": checks,
            "note": "QA 리허설 확인을 기다립니다." if passed else "승인 기준과 다른 관측값을 확인했습니다."}


def step_text(step):
    if step["op"] == "reset":
        return f"잔액 {step['balance']:,}원·결제 후 {step['age']}일 주문 초기화"
    if step["op"] == "request":
        return f"{step['amount']:,}원 환불 요청"
    if step["op"] == "count":
        return f"거래 {step['value']}건 확인"
    return f"{step['code']} 응답과 화면 안내 확인"


def fix_draft(record, build, checks):
    wrong = [c for c in checks if not c["matched"]]
    if not wrong:
        return ""
    lines = [f"{build} 빌드의 환불 검증 결과를 확인해 주세요.",
             "재현 순서: " + " → ".join(step_text(s) for s in record["proposal"]["steps"])]
    labels = {"code": "서버 코드", "message": "화면 안내", "count": "거래 건수"}
    for check in wrong:
        for key, expected in check["expected"].items():
            actual = check["actual"][key]
            if actual != expected:
                lines.append(f"{check['step']}단계 {labels[key]} 기대값은 ‘{expected}’, 관측값은 ‘{actual}’입니다.")
    lines += [f"기준: {record['rule']['uri']} ({record['revision']})", "수정한 빌드를 알려 주시면 같은 검사표로 다시 확인하겠습니다."]
    return "\n".join(lines)
