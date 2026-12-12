"""Run the acceptance demo on a temporary local database and loopback port."""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from refundqa.runner import browser_args


def exercise(origin, screenshots):
    def api(path, data=None, expected=200):
        body = json.dumps(data).encode() if data is not None else None
        req = Request(origin + path, data=body, headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=120) as response:
                assert response.status == expected
                return json.load(response)
        except HTTPError as e:
            detail = json.load(e)
            assert e.code == expected, (e.code, detail)
            return detail

    def make(text):
        return api("/api/plans", {"text": text})

    def run(key, build="v2", token=None):
        return api(f"/api/plans/{key}/runs", {"build": build, "request_id": token or str(uuid.uuid4())})

    def approved(text):
        key = make(text)["id"]
        api(f"/api/plans/{key}/approve", {"name": "시연 QA"})
        return key

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**browser_args())
        page = browser.new_page(viewport={"width": 1330, "height": 930})
        page.set_default_timeout(45000)
        page.goto(origin)
        page.get_by_text("로컬 예시 기준서", exact=True).wait_for()
        if screenshots:
            page.screenshot(path=str(screenshots / "dashboard.png"), full_page=True)
        page.get_by_role("button", name="한도 초과", exact=True).click()
        page.get_by_role("button", name="검사표 생성", exact=True).click()
        approval = page.get_by_role("button", name="원문 확인 · 검사표 승인")
        approval.wait_for()
        key = api("/api/state")["plans"][0]["id"]
        api(f"/api/plans/{key}/runs", {"build": "v1", "request_id": str(uuid.uuid4())}, 409)
        page.get_by_label("QA 확인자").fill("시연 QA")
        approval.click()
        page.get_by_role("button", name="v1 브라우저 검사").click()
        page.get_by_text("수정 요청 초안", exact=True).wait_for()
        failure = api(f"/api/plans/{key}")["runs"][0]
        assert failure["status"] == "failed" and len(failure["checks"]) == 1
        observation = failure["checks"][0]
        assert observation["expected"]["code"] == observation["actual"]["code"] == "LIMIT_EXCEEDED"
        assert observation["actual"]["message"] == "처리 중 오류가 발생했습니다."
        assert observation["expected"]["message"] == "환불 가능 금액을 확인해 주세요."
        assert "8,000원" in failure["draft"] and observation["actual"]["message"] in failure["draft"]
        api(f"/api/plans/{key}/runs/{failure['id']}/accept", {"name": "시연 QA"}, 409)
        if screenshots:
            page.screenshot(path=str(screenshots / "limit-v1.png"), full_page=True)
        page.get_by_label("담당자", exact=True).fill("시연 담당자")
        page.get_by_label("해결 기한").fill("2026-12-12")
        page.get_by_role("button", name="조치 저장").click()
        page.get_by_text("담당자와 기한을 저장했습니다.", exact=True).wait_for()
        page.get_by_role("button", name="v2 브라우저 검사").click()
        page.get_by_role("button", name="리허설 완료 · 촬영 승인").click()
        page.locator("#detail .badge").filter(has_text="촬영 가능").first.wait_for()
        good = api(f"/api/plans/{key}")["runs"]
        assert len(good) == 2 and good[0]["status"] == "accepted" and good[1]["assigned_to"] == "시연 담당자"
        assert len(run(key, token=good[0]["id"])["runs"]) == 2
        page.set_viewport_size({"width": 390, "height": 840})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if screenshots:
            page.screenshot(path=str(screenshots / "mobile.png"), full_page=True)
        browser.close()
        print("PASS  UI gate → v1 real mismatch → assignment → v2 pass → human acceptance; duplicate request; mobile", flush=True)

    dupe = run(approved("환불을 두 번 눌러도 거래가 한 건만 남도록 수정했습니다."))["runs"][0]
    assert dupe["status"] == "passed" and [c["actual"]["count"] for c in dupe["checks"] if c["type"] == "거래 건수"] == [1, 1]
    assert [c["actual"]["code"] for c in dupe["checks"] if "code" in c["actual"]] == ["REFUNDED", "ALREADY_REFUNDED"]
    expiry = approved("환불 기간 만료의 경계를 확인해 주세요.")
    original = run(expiry)
    assert [s["age"] for s in original["proposal"]["steps"] if s["op"] == "reset"] == [7, 8]
    assert original["runs"][0]["status"] == "passed"
    assert make("이미 환불한 주문의 기한도 만료됐습니다.")["status"] == "question"
    assert make("반영했습니다.")["status"] == "question"
    api("/api/revision", {"value": "R2"})
    assert run(expiry)["runs"][0]["status"] == "blocked"
    api(f"/api/plans/{expiry}/runs/{original['runs'][0]['id']}/accept", {"name": "시연 QA"}, 409)
    updated = run(approved("기간 만료 경계를 다시 확인합니다."))
    checks = updated["runs"][0]["checks"]
    assert [s["age"] for s in updated["proposal"]["steps"] if s["op"] == "reset"] == [14, 15]
    assert updated["runs"][0]["status"] == "failed" and [c["matched"] for c in checks] == [False, True]
    print("PASS  duplicate ledger [1, 1]; expiry R1 [7, 8]; conflict held; R2 [14, 15] exposes unchanged product", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="refundqa-test-") as temp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        env = dict(os.environ, REFUND_SOURCE="local", REFUND_PLANNER="example", REFUND_DATA_DIR=temp,
                   REFUND_INTERNAL_ORIGIN=origin, DATABASE_URL="", NOTION_TOKEN="", NOTION_PAGE_ID="")
        with (Path(temp) / "server.log").open("w+") as log:
            proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "refundqa.app:app",
                                     "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                                    cwd=ROOT, env=env, stdout=log, stderr=log)
            try:
                for _ in range(100):
                    try:
                        with urlopen(origin + "/api/state", timeout=1):
                            break
                    except URLError:
                        if proc.poll() is not None:
                            raise RuntimeError("Test service exited")
                        time.sleep(.1)
                else:
                    raise RuntimeError("Test service unavailable")
                exercise(origin, args.screenshots)
            except BaseException:
                log.flush()
                log.seek(0)
                print(log.read()[-2500:], file=sys.stderr)
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    main()
