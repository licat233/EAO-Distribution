import asyncio
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest import mock


MODULE_PATH = pathlib.Path(__file__).with_name("eao_assistant_progress_filter.py")
spec = importlib.util.spec_from_file_location("eao_assistant_progress_filter", MODULE_PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ProgressFilterTests(unittest.TestCase):
    @staticmethod
    def _descriptions(emitted):
        return [item["data"]["description"] for item in emitted]

    async def _complete_turn(self, filter_, emitter, message_id, *events):
        await filter_.inlet({}, __event_emitter__=emitter, __message_id__=message_id)
        for event in events:
            await filter_.stream(event, __event_emitter__=emitter, __message_id__=message_id)

    def test_completed_status_settlement_is_bounded_and_idempotent(self):
        original = [
            {"description": "Assistant is working…", "done": False, "hidden": False},
            {"description": "Tool · Archive Search", "done": False, "hidden": False},
            {"description": "Execution complete", "done": True, "hidden": False},
        ]
        closed, changed = module._close_completed_statuses(original)
        self.assertTrue(changed)
        self.assertFalse(closed[0]["hidden"] is False)
        self.assertTrue(all(item["done"] is True for item in closed))
        self.assertFalse(closed[1]["hidden"])
        self.assertEqual(original[0]["done"], False)
        same, changed_again = module._close_completed_statuses(closed)
        self.assertFalse(changed_again)
        self.assertEqual(same, closed)

    def test_outlet_without_trusted_identity_never_claims_completion(self):
        async def run():
            f = module.Filter()
            sent = []
            async def emitter(event):
                sent.append(event)
            payload = {"messages": [{"role": "assistant", "content": "answer"}]}
            returned = await f.outlet(payload, __event_emitter__=emitter,
                                      __metadata__={"chat_id": "untrusted-chat", "message_id": "msg"})
            self.assertIs(returned, payload)
            self.assertEqual(sent, [])
        asyncio.run(run())

    def test_outlet_settles_saved_finished_turn_and_preserves_trace(self):
        async def run(done=True, owner=True, has_terminal=False, persist_terminal=True):
            statuses = [
                {"description": module.THINKING, "done": False, "hidden": False},
                {"description": "Tool · Archive Search", "done": False, "hidden": False},
            ]
            if has_terminal:
                statuses.append({"description": module.COMPLETE, "done": True, "hidden": False})
            message = {"role": "assistant", "done": done, "statusHistory": statuses, "content": "reply"}
            changes = []
            events = []

            class FakeChats:
                async def get_chat_by_id_and_user_id(self, chat_id, user_id):
                    return object() if owner and chat_id == "chat-1" and user_id == "person-1" else None

                async def get_message_by_id_and_message_id(self, chat_id, msg_id):
                    return message if chat_id == "chat-1" and msg_id == "message-1" else None

                async def upsert_message_to_chat_by_id_and_message_id(self, chat_id, msg_id, data, *, touch=True):
                    assert not touch
                    assert set(data) == {"statusHistory"}
                    message.update(data)
                    changes.append(data)
                    return object()

            fake = types.ModuleType("open_webui.models.chats")
            fake.Chats = FakeChats()
            async def emitter(event):
                events.append(event)
                if persist_terminal and event["type"] == "status":
                    message["statusHistory"].append(dict(event["data"]))
            f = module.Filter()
            with mock.patch.dict(sys.modules, {"open_webui.models.chats": fake}):
                result = await f.outlet(
                    {"messages": [{"role": "assistant", "content": "reply"}]},
                    __metadata__={"chat_id": "chat-1", "message_id": "message-1"},
                    __user__={"id": "person-1"},
                    __event_emitter__=emitter,
                )
            assert result["messages"][0]["content"] == "reply"
            return message, events, changes

        completed, emitted, changes = asyncio.run(run())
        self.assertEqual(len(changes), 1)
        self.assertEqual([x["data"]["description"] for x in emitted], [module.COMPLETE])
        self.assertTrue(all(x["done"] for x in completed["statusHistory"]))
        self.assertTrue(completed["statusHistory"][0]["hidden"])
        self.assertFalse(completed["statusHistory"][1]["hidden"])
        self.assertEqual(completed["content"], "reply")

        delayed_sync, emitted, changes = asyncio.run(run(persist_terminal=False))
        self.assertEqual(len(changes), 1)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(
            [x["description"] for x in delayed_sync["statusHistory"]].count(module.COMPLETE), 1
        )

        already_completed, emitted, changes = asyncio.run(run(has_terminal=True))
        self.assertEqual(emitted, [])
        self.assertEqual(len(changes), 1)
        self.assertTrue(all(x["done"] for x in already_completed["statusHistory"]))

        pending, emitted, changes = asyncio.run(run(done=False))
        self.assertEqual(emitted, [])
        self.assertEqual(changes, [])
        self.assertFalse(pending["statusHistory"][0]["done"])

        other_owner, emitted, changes = asyncio.run(run(owner=False))
        self.assertEqual(emitted, [])
        self.assertEqual(changes, [])
        self.assertFalse(other_owner["statusHistory"][0]["done"])

    def test_tool_mapping_uses_fixed_labels(self):
        cases = {
            "mcp__weknora__hybrid_search": "Searching Company Knowledge…",
            "mcp__enterprise-web-research__web_search": "Researching the web…",
            "mcp__toolscout__query_registry": "Finding an approved tool…",
            "skill_view": "Running a skill…",
            "mcp__eao-ledger__ledger_search_content": "Checking work history…",
        }
        for tool, expected in cases.items():
            with self.subTest(tool=tool):
                self.assertEqual(module._tool_status_label(tool), expected)

    def test_unknown_tool_is_generic(self):
        self.assertEqual(module._tool_status_label("internal_unknown_tool"), "Working…")
        self.assertEqual(module._tool_status_label(None), "Working…")

    def test_hermes_tool_discovery_is_not_mislabeled_as_toolscout(self):
        self.assertEqual(module._tool_status_label("tool_search"), "Working…")
        self.assertEqual(module._tool_status_label("tool_describe"), "Working…")
        self.assertIsNone(module._tool_trace_label("tool_search"))
        self.assertIsNone(module._tool_trace_label("tool_describe"))
        self.assertEqual(module._tool_trace_label("mcp__toolscout__query_registry"), "ToolScout")

    def test_progress_recognition_excludes_chat_chunks(self):
        self.assertTrue(module._is_tool_progress({"tool": "skill_view", "status": "running"}))
        self.assertFalse(module._is_tool_progress({"tool": "skill_view", "status": "running", "choices": []}))
        self.assertFalse(module._is_tool_progress({"tool": "skill_view"}))

    def test_hermes_progress_envelope_is_observed_without_replacing_event(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await filter_.inlet({}, __event_emitter__=emitter, __message_id__="envelope")
            event = {
                "type": "hermes.tool.progress",
                "data": {"tool": "mcp__enterprise-web-research__web_search", "status": "running"},
            }
            self.assertIs(await filter_.stream(event, __event_emitter__=emitter, __message_id__="envelope"), event)

        asyncio.run(run())
        self.assertIn("Researching the web…", self._descriptions(emitted))

    def test_stream_fails_open_when_trace_observation_raises(self):
        async def run():
            filter_ = module.Filter()
            event = {"choices": [{"delta": {"content": "answer"}, "finish_reason": None}]}
            with mock.patch.object(module, "_source_keys", side_effect=RuntimeError("malformed trace")):
                self.assertIs(
                    await filter_.stream(event, __message_id__="malformed"),
                    event,
                )

        asyncio.run(run())

    def test_native_reasoning_content_passes_through_unchanged(self):
        async def run():
            filter_ = module.Filter()
            event = {
                "choices": [
                    {
                        "delta": {"reasoning_content": "provider supplied reasoning summary"},
                        "finish_reason": None,
                    }
                ]
            }
            self.assertIs(
                await filter_.stream(event, __message_id__="reasoning"),
                event,
            )
            self.assertEqual(
                event["choices"][0]["delta"]["reasoning_content"],
                "provider supplied reasoning summary",
            )

        asyncio.run(run())

    def test_unknown_and_malformed_events_pass_through_unchanged(self):
        async def run():
            filter_ = module.Filter()
            for event in (
                {"type": "hermes.unknown", "data": {"unexpected": object()}},
                None,
                "not-json",
            ):
                self.assertIs(await filter_.stream(event), event)

        asyncio.run(run())

    def test_stream_status_sequence_and_event_identity(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            progress = {"tool": "mcp__weknora__hybrid_search", "status": "running", "label": "secret query"}
            chunk = {"choices": [{"delta": {"content": "answer"}, "finish_reason": None}]}
            terminal = {"choices": [{"delta": {}, "finish_reason": "stop"}]}
            filter_ = module.Filter()
            await filter_.inlet({}, __event_emitter__=emitter)
            self.assertIs(await filter_.stream(progress, __event_emitter__=emitter, __message_id__="m1"), progress)
            self.assertIs(await filter_.stream(chunk, __event_emitter__=emitter, __message_id__="m1"), chunk)
            self.assertIs(await filter_.stream(terminal, __event_emitter__=emitter, __message_id__="m1"), terminal)

        asyncio.run(run())
        self.assertEqual(
            self._descriptions(emitted),
            [
                "Assistant is working…",
                "Searching Company Knowledge…",
                "Preparing final response…",
                "Execution complete",
            ],
        )
        self.assertTrue(all(set(item["data"]) == {"description", "done", "hidden"} for item in emitted))

    def test_tool_trace_uses_safe_name_without_arguments(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "tool-name",
                {
                    "tool": "mcp__enterprise_web_research__web_search",
                    "status": "running",
                    "label": "private query Bearer secret-token",
                    "arguments": {"query": "secret", "api_key": "sk-example-placeholder-not-for-display"},
                },
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertIn("Tool · Web Research", descriptions)
        self.assertNotIn("private query Bearer secret-token", descriptions)
        self.assertNotIn("sk-example-placeholder-not-for-display", repr(emitted))

    def test_tool_trace_deduplicates_repeated_invocations(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            start = {"tool": "mcp__enterprise_web_research__web_search", "status": "running"}
            await self._complete_turn(
                filter_,
                emitter,
                "dedupe",
                start | {"toolCallId": "call-1"},
                start | {"toolCallId": "call-2"},
                {"tool": "mcp__enterprise_web_research__web_fetch", "status": "running"},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertEqual(descriptions.count("Tool · Web Research"), 1)

    def test_skill_trace_uses_structured_safe_name(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "skill-name",
                {
                    "tool": "skill_view",
                    "status": "running",
                    "label": "sales-qualification",
                    "arguments": {"name": "sales-qualification", "prompt": "secret prompt payload"},
                },
                {"tool": "skill_view", "status": "completed"},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertIn("Skill · sales-qualification", descriptions)
        self.assertNotIn("secret prompt payload", repr(emitted))

    def test_skill_trace_falls_back_without_name(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "skill-fallback",
                {"tool": "skill_view", "status": "running", "label": "Loading skill 'secret/path'"},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertIn("Skill · loaded", descriptions)
        self.assertNotIn("secret/path", repr(emitted))

    def test_company_knowledge_is_emitted_only_on_real_weknora_event(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "knowledge",
                {
                    "tool": "mcp__operations_weknora__hybrid_search",
                    "status": "running",
                    "knowledge_base_name": "Company Knowledge",
                },
                {"tool": "mcp__operations_weknora__hybrid_search", "status": "completed"},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        self.assertIn("Knowledge · Company Knowledge", self._descriptions(emitted))

    def test_management_namespace_uses_approved_friendly_name(self):
        self.assertEqual(
            module._knowledge_source_label(
                {
                    "tool": "mcp__management_weknora__hybrid_search",
                    "status": "running",
                    "knowledge_base": {"name": "Management Knowledge"},
                }
            ),
            "Management Knowledge",
        )

    def test_unknown_weknora_event_uses_generic_knowledge_fallback(self):
        self.assertEqual(
            module._knowledge_source_label(
                {
                    "tool": "mcp__management_weknora__hybrid_search",
                    "status": "running",
                }
            ),
            "Knowledge Base",
        )
        self.assertEqual(
            module._knowledge_source_label(
                {
                    "tool": "mcp__management_weknora__hybrid_search",
                    "status": "running",
                    "knowledge_base_id": "company-general",
                }
            ),
            "Knowledge Base",
        )

    def test_no_false_knowledge_when_no_retrieval_event_exists(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "no-knowledge",
                {"choices": [{"delta": {"content": "answer"}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertFalse(any(description.startswith("Knowledge ·") for description in descriptions))

    def test_sources_are_counted_and_deduplicated_without_raw_chunks(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        source_event = {
            "sources": [
                {
                    "source": {"name": "ARMOR Sales SOP", "url": "https://example.com/sop?token=secret"},
                    "document": ["private raw knowledge chunk"],
                },
                {"source": {"name": "ARMOR Sales SOP", "url": "https://example.com/sop?token=other"}},
                {"source": {"name": "Installation Guide"}},
            ]
        }

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "sources",
                source_event,
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertIn("Sources · 2", descriptions)
        self.assertNotIn("private raw knowledge chunk", repr(emitted))
        self.assertNotIn("secret", repr(emitted))

    def test_sources_are_omitted_without_metadata(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "no-sources",
                {"choices": [{"delta": {"content": "answer"}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        self.assertFalse(any(description.startswith("Sources ·") for description in self._descriptions(emitted)))

    def test_duration_is_positive_and_emitted_at_terminal_completion(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            with mock.patch.object(module.time, "monotonic", side_effect=[100.0, 102.34]):
                await self._complete_turn(
                    filter_,
                    emitter,
                    "duration",
                    {"choices": [{"delta": {"content": "answer"}, "finish_reason": None}]},
                    {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertIn("Duration · 2.3s", descriptions)
        self.assertLess(descriptions.index("Duration · 2.3s"), descriptions.index("Execution complete"))

    def test_error_cleanup_includes_duration_when_turn_started(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            with mock.patch.object(module.time, "monotonic", side_effect=[10.0, 11.5]):
                await self._complete_turn(
                    filter_,
                    emitter,
                    "error-duration",
                    {"error": {"message": "secret upstream detail"}},
                )

        asyncio.run(run())
        descriptions = self._descriptions(emitted)
        self.assertIn("Duration · 1.5s", descriptions)
        self.assertEqual(descriptions[-1], "Execution could not be completed")
        self.assertNotIn("secret upstream detail", repr(emitted))

    def test_error_status_is_fixed_and_completed_without_inlet(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await filter_.stream(
                {"error": {"message": "secret upstream detail"}},
                __event_emitter__=emitter,
                __message_id__="m2",
            )

        asyncio.run(run())
        self.assertEqual(
            emitted[0]["data"],
            {"description": "Execution could not be completed", "done": True, "hidden": False},
        )

    def test_trace_never_emits_sensitive_fields(self):
        emitted = []

        async def emitter(value):
            emitted.append(value)

        async def run():
            filter_ = module.Filter()
            await self._complete_turn(
                filter_,
                emitter,
                "sanitization",
                {
                    "tool": "mcp__secret_store__read_secret",
                    "status": "running",
                    "label": "Bearer super-secret-token",
                    "arguments": {"api_key": "sk-example-key", "path": "/private/internal/file"},
                    "command": "cat /private/internal/file",
                    "prompt": "hidden system prompt",
                    "output": "complete private tool output",
                },
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            )

        asyncio.run(run())
        rendered = repr(emitted)
        for forbidden in (
            "super-secret-token",
            "sk-example-key",
            "/private/internal/file",
            "hidden system prompt",
            "complete private tool output",
        ):
            self.assertNotIn(forbidden, rendered)


if __name__ == "__main__":
    unittest.main()
