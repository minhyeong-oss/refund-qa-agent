"""Verify the AWS request and Claude response contracts without a network call."""
import os
import unittest
from unittest.mock import AsyncMock, patch

import boto3
from botocore.stub import Stubber
from claude_agent_sdk import ResultMessage

from refundqa import model, sources
from refundqa.config import Unavailable
from refundqa.plans import example_proposal, evidence_check, plan_key


def example(scene):
    with patch.object(sources, "SOURCE", "local"):
        return sources.retrieve("검사", "R1", scene)[0]


class RetrievalTests(unittest.TestCase):
    def test_only_current_approved_sources(self):
        rule = example("expiry")
        client = boto3.client("bedrock-agent-runtime", region_name="us-west-2",
                              aws_access_key_id="test", aws_secret_access_key="test")
        metadata = dict(project="refund-qa", approved=True, scene="expiry", revision="R1")

        def hit(key="expiry-R1", **changes):
            return {"metadata": {**metadata, **changes}, "content": {"text": rule.text},
                    "location": {"type": "S3", "s3Location": {"uri": f"s3://demo/{key}.txt"}}}

        def group(name):
            return {"andAll": [{"equals": {"key": k, "value": v}} for k, v in
                               (("project", "refund-qa"), ("approved", True), ("scene", name), ("revision", "R1"))]}

        def query(filters):
            return {"knowledgeBaseId": "TESTKB0001", "retrievalQuery": {"text": "마감 경계"},
                    "retrievalConfiguration": {"vectorSearchConfiguration": {"numberOfResults": 15, "filter": filters}}}

        with (Stubber(client) as server, patch("boto3.client", return_value=client),
              patch.dict(os.environ, BEDROCK_KB_ID="TESTKB0001"),
              patch.object(sources, "SOURCE", "bedrock"), patch.object(sources, "PROJECT", "refund-qa")):
            server.add_response("retrieve", {"retrievalResults": [hit(approved=False), hit(project="another"),
                                hit(revision="R2"), hit(), hit()]},
                                query({"orAll": [group(n) for n in ("limit", "duplicate", "expiry")]}))
            found = sources.retrieve("마감 경계", "R1")
            self.assertEqual([(r.scene, r.uri, r.text) for r in found], [("expiry", "s3://demo/expiry-R1.txt", rule.text)])
            server.add_response("retrieve", {"retrievalResults": [hit(), hit("conflicting")]}, query(group("expiry")))
            with self.assertRaises(Unavailable):
                sources.retrieve("마감 경계", "R1", "expiry")
            server.assert_no_pending_responses()


class EvidenceTests(unittest.TestCase):
    def test_incomplete_plan_or_invented_expectation_is_held(self):
        duplicate = example("duplicate")
        plan = example_proposal("중복 환불", {"duplicate": duplicate})
        only_first_attempt = plan.model_copy(update={"steps": plan.steps[:4]})
        with self.assertRaises(ValueError):
            evidence_check(only_first_attempt, duplicate)
        rule = example("limit")
        plan = example_proposal("한도 초과", {"limit": rule})
        for index, fields in ((1, {"amount": 9000}), (2, {"message": "다시 시도해 주세요."})):
            changed = plan.model_copy(deep=True)
            changed.steps[index] = changed.steps[index].model_copy(update=fields)
            with self.assertRaises(ValueError):
                evidence_check(changed, rule)

    def test_citations_keep_separate_reports_and_sources(self):
        rule = example("limit")
        plan = example_proposal("한도 초과", {"limit": rule})
        def key(report, source):
            return plan_key(rule, plan, "space", report, source)
        self.assertEqual(key("보고 A", "직접 입력"), key("보고 A", "직접 입력"))
        self.assertNotEqual(key("보고 A", "직접 입력"), key("보고 B", "직접 입력"))
        self.assertNotEqual(key("보고 A", "직접 입력"), key("보고 A", "Notion"))


class ModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_sdk_result_checked_against_source(self):
        rule = example("limit")
        valid = example_proposal("한도 초과", {"limit": rule})
        payload = valid.model_dump()
        async def fixture_query(*, prompt, options):
            self.assertEqual(options.tools, [])
            self.assertIn("환불 인수 검사표", options.system_prompt)
            self.assertIn("approved_sources", prompt)
            self.assertEqual(options.output_format["type"], "json_schema")
            yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                num_turns=1, session_id="test", structured_output=payload)
        with patch.object(model, "PLANNER", "claude"), patch("claude_agent_sdk.query", fixture_query):
            self.assertEqual(await model.propose("한도 초과", [rule]), valid)
            payload["steps"][-1]["message"] = "원문에 없는 안내"
            self.assertEqual((await model.propose("한도 초과", [rule])).status, "question")

    async def test_lost_model_keeps_observed_evidence(self):
        with (patch.object(model, "PLANNER", "claude"),
              patch.object(model, "structured_response", AsyncMock(side_effect=TimeoutError()))):
            draft = await model.add_repair_suggestion("기대 A / 실제 B", [])
            self.assertIn("기대 A / 실제 B", draft)
            self.assertIn("가져오지 못해", draft)
