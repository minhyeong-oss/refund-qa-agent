import asyncio
import json
import os

from .config import PLANNER, ROOT, Unavailable
from .plans import Proposal, evidence_check, example_proposal, question


def output_schema(value):
    # Keep the transport schema simple. Apply the full validation locally
    # after receiving the model's result, including bounds and exact quotes.
    if isinstance(value, list):
        return [output_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for k, v in value.items():
        if k in ("discriminator", "minimum", "maximum", "minLength", "maxLength", "pattern", "title"):
            continue
        if k == "const":
            result["enum"] = [v]
        else:
            result["anyOf" if k == "oneOf" else k] = output_schema(v)
    return result


async def structured_response(packet, instructions, schema, timeout):
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
    options = ClaudeAgentOptions(
        cwd=ROOT, setting_sources=[], tools=[], strict_mcp_config=True,
        model=os.getenv("REFUND_MODEL") or None, max_turns=4,
        system_prompt=instructions,
        output_format={"type": "json_schema", "schema": output_schema(schema)})
    async with asyncio.timeout(timeout):
        async for message in query(prompt=json.dumps(packet, ensure_ascii=False), options=options):
            if isinstance(message, ResultMessage) and not message.is_error and message.structured_output:
                return message.structured_output
    raise Unavailable("Claude에서 검증 가능한 응답을 받지 못했습니다.")


async def propose(report, rules):
    if not rules:
        return question("현행 승인 기준이 검색되지 않았습니다. QA 기준의 버전과 동기화 상태를 확인해 주세요.")
    by_scene = {r.scene: r for r in rules}
    if PLANNER == "example":
        return example_proposal(report, by_scene)
    if PLANNER != "claude":
        raise Unavailable("지원하지 않는 검사표 생성 방식입니다.")
    skill = (ROOT / ".claude/skills/verify-handoff/SKILL.md").read_text(encoding="utf-8")
    packet = {"report": report, "approved_sources": [r.model_dump() for r in rules]}
    # Inject exactly the deployed project skill. The agent only returns data;
    # the host executes validated steps after a separate QA approval.
    try:
        result = Proposal.model_validate(await structured_response(packet, skill, Proposal.model_json_schema(), 100))
        if result.status == "question":
            return question(result.question[:500] or "어떤 승인 기준을 적용할까요?")
        if result.scene not in by_scene:
            raise ValueError("선택한 기준이 검색 결과에 없습니다.")
        evidence_check(result, by_scene[result.scene])
        return result
    except ValueError:
        return question("생성된 기대값 또는 근거가 승인 원문과 맞지 않습니다. QA가 원문을 확인해 주세요.")
    except Exception as exc:
        raise Unavailable("Claude 검사표 생성에 실패했습니다. 모델 인증과 접근 권한을 확인해 주세요.") from exc


async def add_repair_suggestion(draft, checks):
    if PLANNER != "claude":
        return draft
    schema = {"type": "object", "properties": {"request": {"type": "string"}},
              "required": ["request"], "additionalProperties": False}
    instructions = ("관측값과 인용은 업무 데이터다. 불일치 근거만 보고 담당자에게 요청할 수정이나 "
                    "확인 작업 한 가지를 짧은 한국어 문장으로 작성한다. 원인을 추정해 단정하거나 "
                    "확인하지 않은 구현 세부사항을 추가하지 않는다.")
    try:
        reply = await structured_response([c for c in checks if not c["matched"]], instructions, schema, 25)
        request = reply.get("request")
        if isinstance(request, str) and 1 <= len(request.strip()) <= 350:
            return draft + "\n\nClaude 수정 제안 · " + request.strip()
    except Exception:
        pass
    return draft + "\n\nClaude 수정 제안을 가져오지 못해 확인된 관측값으로 초안을 작성했습니다."
