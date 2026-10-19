#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

MODULE_PATH = pathlib.Path(__file__).with_name("eao_file_delivery_filter.py")
spec = importlib.util.spec_from_file_location("eao_file_delivery_filter", MODULE_PATH)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


class FileDeliveryFilterHelperTests(unittest.TestCase):
    def test_exact_hidden_directive_is_parsed_and_stripped(self) -> None:
        content = "已找到。\n<!--EAO_FILE_DELIVERY:nas:v1:YWJjLTEyMw-->"
        self.assertEqual(
            module._delivery_refs(content),
            ["nas:v1:YWJjLTEyMw"],
        )
        self.assertEqual(module._strip_delivery_directives(content), "已找到。")

    def test_invalid_or_visible_text_does_not_trigger(self) -> None:
        self.assertEqual(
            module._delivery_refs("EAO_FILE_DELIVERY:nas:v1:abc"),
            [],
        )
        self.assertEqual(
            module._delivery_refs("<!--EAO_FILE_DELIVERY:/Volumes/Work/a.pdf-->"),
            [],
        )

    def test_only_employee_profiles_are_allowed(self) -> None:
        self.assertEqual(module._model_profile({"id": "general"}), "general")
        with self.assertRaises(module.DeliveryError):
            module._model_profile({"id": "maintainer"})
        with self.assertRaises(module.DeliveryError):
            module._model_profile({"id": "gpt-upstream"})

    def test_filter_has_no_direct_nas_mount_dependency(self) -> None:
        self.assertFalse(hasattr(module, "_NAS_ROOT"))
        self.assertEqual(module._ARCHIVE_RUNTIME, pathlib.Path("/eao/archive"))
        self.assertEqual(
            module._ARCHIVE_SOURCE,
            pathlib.Path("/eao/enterprise-archive"),
        )

    def test_image_attachment_has_authenticated_preview_url(self) -> None:
        entry = module._file_attachment(
            "example-uuid",
            "LCD Screen.jpg",
            113419,
            "image/jpeg",
        )
        self.assertEqual(entry["type"], "file")
        self.assertEqual(entry["content_type"], "image/jpeg")
        self.assertEqual(entry["url"], "/api/v1/files/example-uuid/content")
        self.assertEqual(entry["status"], "uploaded")
        self.assertNotIn("NAS", str(entry))
        png = module._file_attachment("file-png", "display.png", 100, "image/png")
        self.assertEqual(png["url"], "/api/v1/files/file-png/content")
        pdf = module._file_attachment("file-pdf", "catalog.pdf", 1024, "application/pdf")
        self.assertEqual(pdf["type"], "file")
        self.assertEqual(pdf["url"], "/api/v1/files/file-pdf/content")

    def test_failure_replaces_unverified_success_in_all_surfaces(self) -> None:
        message = {
            "content": "已把图片附上",
            "originalContent": "已把图片附上",
            "output": [
                {"type": "reasoning", "content": [{"type": "output_text", "text": "check"}]},
                {"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "已把图片附上"}
                ]},
            ],
        }
        module._fail_delivery(message, "文件交付失败")
        self.assertEqual(message["content"], "文件交付失败")
        self.assertEqual(message["originalContent"], "文件交付失败")
        self.assertEqual(message["output"][1]["content"][0]["text"], "文件交付失败")
        self.assertEqual(message["output"][0]["content"][0]["text"], "check")

    def test_delivery_upload_remains_unindexed(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        self.assertIn('"eao_delivery": True', source)
        self.assertIn("process=False", source)
        self.assertIn("process_in_background=False", source)
        self.assertNotIn("process=True", source)


class RecordingFilter(module.Filter):
    def __init__(self):
        super().__init__()
        self.created = []

    async def _create_user_file(self, resolved, **kwargs):
        self.created.append((resolved, kwargs))
        return {
            "type": "file",
            "id": "file-1",
            "name": resolved.name,
        }


class FileDeliveryFilterOutletTests(unittest.IsolatedAsyncioTestCase):
    def body(self, content: str) -> dict:
        return {
            "id": "assistant-message-1",
            "chat_id": "chat-1",
            "messages": [
                {"role": "user", "content": "把文件发给我"},
                {
                    "id": "assistant-message-1",
                    "role": "assistant",
                    "content": content,
                },
            ],
        }

    async def test_success_reauthorizes_and_creates_one_user_file(self) -> None:
        f = RecordingFilter()
        resolved = SimpleNamespace(
            file_ref="nas:v1:abc",
            name="catalog.pdf",
            size=123,
            mime_type="application/pdf",
        )
        request_body = self.body("已找到。\n<!--EAO_FILE_DELIVERY:nas:v1:abc-->")
        request_body["messages"][-1]["originalContent"] = (
            "已找到。\n<!--EAO_FILE_DELIVERY:nas:v1:abc-->"
        )
        request_body["messages"][-1]["output"] = [
            {
                "type": "reasoning",
                "content": [{"type": "output_text", "text": "checking file"}],
            },
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": "已找到。\n<!--EAO_FILE_DELIVERY:nas:v1:abc-->",
                    }
                ],
            },
        ]

        with patch.object(module, "_load_archive_runtime", return_value=resolved) as resolver:
            body = await f.outlet(
                request_body,
                __user__={"id": "user-1", "email": "employee@example.com", "role": "user", "name": "Employee"},
                __model__={"id": "general"},
                __request__=object(),
            )

        resolver.assert_called_once_with("general", "nas:v1:abc")
        self.assertEqual(len(f.created), 1)
        persisted = f.created[0][1]["assistant_message_patch"]
        self.assertNotIn("EAO_FILE_DELIVERY", persisted["content"])
        self.assertNotIn("EAO_FILE_DELIVERY", persisted["originalContent"])
        self.assertNotIn(
            "EAO_FILE_DELIVERY",
            persisted["output"][1]["content"][0]["text"],
        )
        self.assertEqual(
            persisted["output"][0]["content"][0]["text"],
            "checking file",
        )
        self.assertIn("文件已附加到当前消息", persisted["content"])
        self.assertEqual(persisted["content"], body["messages"][-1]["content"])
        self.assertNotIn(
            "EAO_FILE_DELIVERY",
            body["messages"][-1]["originalContent"],
        )
        self.assertNotIn(
            "EAO_FILE_DELIVERY",
            body["messages"][-1]["output"][1]["content"][0]["text"],
        )

    async def test_duplicate_outlet_does_not_duplicate_file(self) -> None:
        f = RecordingFilter()
        resolved = SimpleNamespace(
            file_ref="nas:v1:abc",
            name="catalog.pdf",
            size=123,
            mime_type="application/pdf",
        )
        original = "已找到。\n<!--EAO_FILE_DELIVERY:nas:v1:abc-->"
        with patch.object(module, "_load_archive_runtime", return_value=resolved):
            await f.outlet(
                self.body(original),
                __user__={"id": "user-1"},
                __model__={"id": "general"},
                __request__=object(),
            )
            await f.outlet(
                self.body(original),
                __user__={"id": "user-1"},
                __model__={"id": "general"},
                __request__=object(),
            )
        self.assertEqual(len(f.created), 1)

    async def test_unauthorized_model_fails_without_resolver_call(self) -> None:
        f = RecordingFilter()
        with patch.object(module, "_load_archive_runtime") as resolver:
            body = await f.outlet(
                self.body("已找到。\n<!--EAO_FILE_DELIVERY:nas:v1:abc-->"),
                __user__={"id": "user-1"},
                __model__={"id": "maintainer"},
                __request__=object(),
            )
        resolver.assert_not_called()
        self.assertEqual(f.created, [])
        self.assertNotIn("EAO_FILE_DELIVERY", body["messages"][-1]["content"])
        self.assertIn("无权访问", body["messages"][-1]["content"])

    async def test_multiple_directives_fail_closed(self) -> None:
        f = RecordingFilter()
        body = await f.outlet(
            self.body(
                "找到两份。"
                "<!--EAO_FILE_DELIVERY:nas:v1:abc-->"
                "<!--EAO_FILE_DELIVERY:nas:v1:def-->"
            ),
            __user__={"id": "user-1"},
            __model__={"id": "general"},
            __request__=object(),
        )
        self.assertEqual(f.created, [])
        self.assertNotIn("EAO_FILE_DELIVERY", body["messages"][-1]["content"])
        self.assertIn("一次只能交付一个", body["messages"][-1]["content"])

    async def test_missing_human_actor_fails_closed(self) -> None:
        f = RecordingFilter()
        body = await f.outlet(
            self.body("已找到。<!--EAO_FILE_DELIVERY:nas:v1:abc-->"),
            __user__={},
            __model__={"id": "general"},
            __request__=object(),
        )
        self.assertEqual(f.created, [])
        self.assertIn("当前用户身份不可用", body["messages"][-1]["content"])



class FileDeliveryFilterInletTests(unittest.IsolatedAsyncioTestCase):
    async def test_employee_natural_language_send_injects_transport_instruction(self) -> None:
        source = {"messages": [
            {"role": "system", "content": "Company policy"},
            {"role": "user", "content": "请把 Sales 的 PDF 文件作为附件发送给我下载"},
        ]}
        result = await module.Filter().inlet(source, __model__={"id": "sales"})
        self.assertEqual(len(result["messages"]), 3)
        self.assertEqual(result["messages"][0]["role"], "system")
        self.assertIn("archive_get_metadata", result["messages"][0]["content"])
        self.assertIn("prepare_delivery=true", result["messages"][0]["content"])
        self.assertIn("Never invent a file_ref", result["messages"][0]["content"])

    async def test_plain_chat_is_not_prompt_modified(self) -> None:
        request = {"messages": [{"role": "user", "content": "请总结公司愿景"}]}
        result = await module.Filter().inlet(request, __model__={"id": "sales"})
        self.assertEqual(result["messages"], [{"role": "user", "content": "请总结公司愿景"}])

    async def test_maintainer_and_untrusted_model_never_get_delivery_protocol(self) -> None:
        for identifier in ("maintainer", "gpt-upstream"):
            request = {"messages": [{"role": "user", "content": "发送 NAS PDF 附件"}]}
            result = await module.Filter().inlet(request, __model__={"id": identifier})
            self.assertEqual(len(result["messages"]), 1)

if __name__ == "__main__":
    unittest.main()
