import hashlib
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .config import SCENES


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Scene = Literal["limit", "duplicate", "expiry"]
Text = Annotated[str, Field(min_length=1, max_length=900)]
Money = Annotated[int, Field(ge=1, le=10_000_000)]


class Rule(Contract):
    scene: Scene
    revision: str
    uri: str
    text: str

    def digest(self):
        return hashlib.sha256(self.text.encode()).hexdigest()


class Reset(Contract):
    op: Literal["reset"]
    balance: Money
    age: Annotated[int, Field(ge=0, le=3650)]
    quote: Text


class Request(Contract):
    op: Literal["request"]
    amount: Money
    quote: Text


class Observe(Contract):
    op: Literal["observe"]
    code: Annotated[str, Field(pattern=r"^[A-Z][A-Z_0-9]{1,63}$")]
    message: Annotated[str, Field(min_length=1, max_length=200)]
    quote: Text


class Count(Contract):
    op: Literal["count"]
    value: Annotated[int, Field(ge=0, le=20)]
    quote: Text


Step = Annotated[Reset | Request | Observe | Count, Field(discriminator="op")]


class Proposal(Contract):
    status: Literal["ready", "question"]
    scene: Literal["limit", "duplicate", "expiry", ""]
    question: str
    steps: list[Step]


def question(message):
    return Proposal(status="question", scene="", question=message, steps=[])


def evidence_check(plan, rule):
    if plan.status != "ready" or plan.scene != rule.scene or not 3 <= len(plan.steps) <= 16:
        raise ValueError("유효한 검사 순서를 확인할 수 없습니다.")
    previous = ""
    seen_reset = False
    seen_observation = False
    amounts = {int(n.replace(",", "")) for n in re.findall(r"([0-9][0-9,]*)\s*원", rule.text)}
    cutoffs = {int(n) for n in re.findall(r"(\d+)\s*일", rule.text)}
    for index, step in enumerate(plan.steps):
        quote = step.quote.strip()
        if len(quote) < 4 or quote not in rule.text:
            raise ValueError("승인 원문에서 인용을 찾을 수 없습니다.")
        if previous == "request" and step.op != "observe":
            raise ValueError("환불 요청 뒤에 관측 단계가 필요합니다.")
        if step.op == "reset":
            if step.balance not in amounts or (step.age and step.age not in cutoffs
                                               and step.age - 1 not in cutoffs):
                raise ValueError("주문 금액 또는 검사 경계일의 원문 근거가 필요합니다.")
            if index and not seen_observation:
                raise ValueError("초기화할 주문에 대한 관측이 빠졌습니다.")
            seen_reset, seen_observation = True, False
        elif not seen_reset:
            raise ValueError("주문 초기화가 필요합니다.")
        if step.op == "request" and step.amount not in amounts:
            raise ValueError("요청 금액의 원문 근거가 필요합니다.")
        if step.op == "observe":
            if previous != "request" or not re.search(rf"(?<![A-Z_0-9]){re.escape(step.code)}(?![A-Z_0-9])", quote):
                raise ValueError("응답 코드의 근거나 요청 순서를 확인해 주세요.")
            if not any(f"{left}{step.message}{right}" in quote for left, right in [('“','”'),('‘','’'),('"','"'),("'","'")]):
                raise ValueError("기대 문구가 승인 원문의 인용 문구와 일치하지 않습니다.")
            seen_observation = True
        if step.op == "count" and (not seen_observation or not re.search(rf"(?<!\d){step.value}\s*건", quote)):
            raise ValueError("거래 건수의 근거나 관측 순서를 확인해 주세요.")
        previous = step.op
    if not seen_observation or previous not in ("observe", "count"):
        raise ValueError("마지막 주문의 결과 검사가 빠졌습니다.")
    orders = [s for s in plan.steps if s.op == "reset"]
    requests = [s.amount for s in plan.steps if s.op == "request"]
    observations = [s for s in plan.steps if s.op == "observe"]
    if rule.scene == "limit" and not (len(orders) == len(requests) == 1 and requests[0] > orders[0].balance):
        raise ValueError("한도 초과 검사는 잔액보다 큰 금액을 요청해야 합니다.")
    if rule.scene == "duplicate":
        sequence = [s.op for s in plan.steps]
        if (sequence != ["reset", "request", "observe", "count", "request", "observe", "count"]
                or requests != [orders[0].balance] * 2 or observations[0].code == observations[1].code):
            raise ValueError("같은 주문의 전액 환불을 두 번 요청하고 매번 결과와 거래 건수를 확인해야 합니다.")
    if rule.scene == "expiry":
        sequence = [s.op for s in plan.steps if s.op != "count"]
        if (sequence != ["reset", "request", "observe"] * 2
                or orders[0].age not in cutoffs or orders[1].age != orders[0].age + 1
                or orders[0].balance != orders[1].balance or requests[0] != requests[1]
                or requests[0] > orders[0].balance or observations[0].code == observations[1].code):
            raise ValueError("동일 조건의 새 주문에서 마지막 허용일과 첫 거절일을 각각 확인해야 합니다.")


def plan_key(rule, proposal, space, report, report_source):
    packet = [space, report, report_source, rule.uri, rule.revision, rule.digest(), proposal.model_dump()]
    data = json.dumps(packet, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()[:32]


WORDS = {
    "limit": ("한도", "가능액", "초과", "잔액", "8,000"),
    "duplicate": ("중복", "두 번", "두번", "다시 전액", "이중", "이미 환불"),
    "expiry": ("만료", "기한", "기간", "경계", "7일", "14일", "다음 날"),
}


def example_proposal(report, rules):
    """Offline walkthrough for the bundled Korean examples; no model call."""
    hits = [scene for scene in SCENES if any(w in report for w in WORDS[scene])]
    if {"duplicate", "expiry"}.issubset(hits):
        return question("이미 환불된 주문의 기한도 지났습니다. 중복과 만료 중 어느 안내가 우선인가요? 확인할 장면을 지정해 주세요.")
    if len(hits) != 1:
        return question("한도 초과, 중복 환불, 기간 만료 중 이번에 확인할 장면을 지정해 주세요.")
    scene = hits[0]
    rule = rules.get(scene)
    if not rule:
        return question("해당 장면의 현행 승인본을 확인해 주세요.")
    lines = [line.strip() for line in rule.text.splitlines() if line.strip()]
    try:
        inputs = next(line for line in lines if "5,000원" in line)
        amounts = [int(n.replace(",", "")) for n in re.findall(r"([0-9][0-9,]*)원", inputs)]
        balance, amount = amounts

        def reset(age=0, quote=inputs):
            return Reset(op="reset", balance=balance, age=age, quote=quote)

        def request():
            return Request(op="request", amount=amount, quote=inputs)

        def observe(code):
            line = next(l for l in lines if re.search(rf"(?<![A-Z_]){code}(?![A-Z_])", l))
            message = re.search("“([^”]+)”", line).group(1)
            return Observe(op="observe", code=code, message=message, quote=line)

        if scene == "limit":
            steps = [reset(), request(), observe("LIMIT_EXCEEDED")]
        elif scene == "duplicate":
            first, second = observe("REFUNDED"), observe("ALREADY_REFUNDED")
            steps = [reset(), request(), first, Count(op="count", value=1, quote=first.quote),
                     request(), second, Count(op="count", value=1, quote=second.quote)]
        else:
            first = observe("REFUNDED")
            days = int(re.search(r"(\d+)일까지", first.quote).group(1))
            steps = [reset(days, first.quote), request(), first, reset(days + 1, first.quote),
                     request(), observe("WINDOW_EXPIRED")]
    except (ValueError, StopIteration, AttributeError):
        return question("예시 생성기가 승인본에서 입력 또는 기대값을 확인하지 못했습니다. 원문을 확인해 주세요.")
    proposal = Proposal(status="ready", scene=scene, question="", steps=steps)
    try:
        evidence_check(proposal, rule)
    except ValueError:
        return question("예시 검사표가 현재 승인 원문의 조건을 충족하지 않습니다. QA가 원문을 확인해 주세요.")
    return proposal
