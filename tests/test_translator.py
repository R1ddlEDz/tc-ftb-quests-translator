import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from zipfile import ZipFile

from ftb_quest_zh.cli import main
from ftb_quest_zh.openai_api import APIError, ENDPOINT, translate_batch
from ftb_quest_zh.pack import LANG, ZIP_MEMBER, approved_translations, source_document, validate
from ftb_quest_zh.protection import has_prose, protect, verify
from ftb_quest_zh.snbt import parse

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def responses(items):
    return io.BytesIO(json.dumps({
        "status": "completed",
        "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps({"translations": items})}
        ]}],
    }).encode("utf-8"))


class ParserTests(unittest.TestCase):
    def test_source_preserving_render(self):
        source = (
            '{\r\n\t# comment\r\n\t"quest.A.title": \'It\\\'s a test\'\r\n'
            '\tquest.A.quest_desc: ["Line 1\\nLine 2", ""]\r\n'
            '\tmeta: {enabled:true, id:123L, array:[I;1,2]}\r\n}'
        )
        document = parse(source)
        self.assertEqual(document.render({}), source)
        self.assertEqual(document.entries[("quest.A.title",)].value, "It's a test")
        self.assertEqual(document.entries[("quest.A.quest_desc", 0)].value, "Line 1\nLine 2")
        edited = document.render({("quest.A.title",): "工坊的'牌子'",
                                  ("quest.A.quest_desc", 0): '第一行\n第二行 "字" \\'})
        self.assertIn("'工坊的\\'牌子\\''", edited)
        self.assertIn('\tmeta: {enabled:true, id:123L, array:[I;1,2]}\r\n', edited)
        validate(document, parse(edited))

    def test_dotted_keys_and_unquoted_text(self):
        source = '{a.b: Workshop, a:{b:["Y", "Z",],}, count:1e3}'
        document = parse(source)
        self.assertEqual(set(document.entries), {("a.b",), ("a", "b", 0), ("a", "b", 1)})
        output = document.render({("a.b",): "工坊"})
        self.assertIn('a.b: "工坊"', output)
        validate(document, parse(output))

    def test_keep_mixed_newline_spellings(self):
        document = parse('{title: "First\\nSecond\nThird\\\\nFourth"}')
        key = ("title",)
        target = document.entries[key].value.replace("First", "第一").replace("Fourth", "第四")
        output = document.render({key: target})
        self.assertEqual(output, '{title: "第一\\nSecond\nThird\\\\n第四"}')
        validate(document, parse(output))

    def test_malformed_data(self):
        for source in ('{a:"A" b:"B"}', '{a:1,a:2}', '{a:["x"', '{a:"bad}', '{} {}'):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, r"SNBT \d+:\d+"):
                parse(source)

    def test_validate_changed_shape(self):
        base = parse('{a:["A","B"],meta:123L}')
        for changed in ('{a:["甲"],meta:123L}', '{a:["甲","乙"],meta:124L}', '{b:["甲","乙"],meta:123L}'):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "differ"):
                validate(base, parse(changed))


class ProtectionTests(unittest.TestCase):
    def test_protected_text_round_trip(self):
        source = (
            "&6Bring %1$s to {player} with $" + "{count}, {{amount}} and %player_name%."
            "\n{@pagebreak}\n/tp @p 0 64 0\nUse #c:ingots/iron at https://example.org/a?q=1 "
            "and see §a0011223344556677 or \x60/give @p minecraft:stone\x60."
        )
        masked = protect(source)
        self.assertEqual(masked.restore(masked.text), source)
        verify(source, masked.restore(masked.text.replace("Bring", "拿取").replace("Use", "使用")))
        self.assertTrue(has_prose(masked.text))
        for value in ("&6", "%1$s", "{player}", "$" + "{count}", "{{amount}}", "%player_name%",
                      "{@pagebreak}", "/tp @p 0 64 0", "#c:ingots/iron",
                      "https://example.org/a?q=1", "§a", "0011223344556677"):
            self.assertIn(value, masked.values)

    def test_invalid_markers(self):
        masked = protect("&aTake {player}")
        for result in ("翻譯", "[[[FTB_1]]] 翻譯 [[[FTB_0]]]", masked.text + " [[[FTB_0]]]"):
            with self.subTest(result=result), self.assertRaisesRegex(ValueError, "markers"):
                masked.restore(result)
        for source, result in (("&aTake {player}", "&a拿取 {someone}"), ("Take", "拿取 &r")):
            with self.assertRaisesRegex(ValueError, "protected"):
                verify(source, result)

    def test_color_delimited_commands_and_adjacent_resource_ids(self):
        source = "Run &a/ftbteams party create (team name)&r, then equip &eminecraft:stone&r."
        self.assertIn("/ftbteams party create (team name)", protect(source).values)
        self.assertIn("minecraft:stone", protect(source).values)
        verify(source, "執行&a/ftbteams party create (team name)&r，再裝備&eminecraft:stone&r。")
        with self.assertRaisesRegex(ValueError, "protected"):
            verify(source, source.replace("team name", "隊伍名稱"))

    def test_percentage_before_english_prose(self):
        source = "Drops have a 3% chance each, or 1.5% overall (%1$s)."
        self.assertEqual(protect(source).values, ["3%", "1.5%", "%1$s"])
        verify(source, "各有 3% 機率，或總計 1.5%（%1$s）。")
        spaced = "Each leaf has a 10 % chance to drop a &6sapling&r."
        self.assertEqual(protect(spaced).values, ["10 %", "&6", "&r"])
        verify(spaced, "每片葉子有 10% 機率掉落&6樹苗&r。")
        with self.assertRaisesRegex(ValueError, "protected"):
            verify(spaced, "每片葉子有 11% 機率掉落&6樹苗&r。")

    def test_opaque_components_and_url_punctuation(self):
        component = '{"bold":true,"text":"Click","clickEvent":{"action":"run_command","value":"/say hi"}}'
        for text in (component, "", "  ", "{lang.key}", "{@pagebreak}", "§a"):
            self.assertFalse(has_prose(protect(text).text))
        with self.assertRaisesRegex(ValueError, "protected"):
            verify(component, component.replace("hi", "bye"))
        source = 'See [[[FTB_7]]] at https://example.org/wiki.'
        self.assertEqual(protect(source).restore(protect(source).text), source)
        verify(source, "查看 [[[FTB_7]]]，網址為 https://example.org/wiki。")


class PackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_split_instance_and_export(self):
        lang = self.root / LANG
        parts = {
            "en_us/chapter.snbt": '{chapter.0000111122223333.title: "&eIntro"}',
            "en_us/chapters/intro.snbt": '{quest.1111222233334444.quest_desc: ["Hello", "{@pagebreak}"]}',
        }
        export = self.root / "export.zip"
        with ZipFile(export, "w") as archive:
            for file, text in parts.items():
                path = lang / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                archive.writestr(f"overrides/{LANG}/{file}", text)
            archive.writestr(f"overrides/{LANG}/en_us/stale.snbt_merged", '{stale:"Ignore"}')
        self.assertEqual(source_document(self.root).shape, source_document(export).shape)
        self.assertEqual(len(source_document(export).entries), 3)
        (lang / "en_us.snbt").write_text('{file.title:"Canonical"}', encoding="utf-8")
        self.assertEqual(list(source_document(self.root).entries), [("file.title",)])
        self.assertEqual(len(source_document(lang / "en_us").entries), 3)

    def test_duplicate_split_keys_rejected(self):
        folder = self.root / "en_us"
        folder.mkdir()
        for name in ("first.snbt", "second.snbt"):
            (folder / name).write_text('{key:"Value"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            source_document(folder)

    def test_package_only_validated_locale_file(self):
        path = self.root / "patch.zip"
        args = ["package", str(EXAMPLES / "zh_tw.snbt"), "--source", str(EXAMPLES / "en_us.snbt"),
                "--out", str(path)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(args), 0)
            self.assertEqual(main(args), 1)
            self.assertEqual(main(args + ["--force"]), 0)
        with ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), [ZIP_MEMBER])
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read(ZIP_MEMBER), (EXAMPLES / "zh_tw.snbt").read_bytes())

    def test_reject_stale_approved_source(self):
        original = parse('{intro:["One", "Two"]}')
        approved = parse('{intro:["一", "二"]}')
        for text in ('{intro:["One", "Two", "Three"]}', '{intro:["One", "Changed"]}'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "approved source"):
                approved_translations(parse(text), original, approved)


class APITests(unittest.TestCase):
    @patch("ftb_quest_zh.openai_api.urlopen")
    def test_invalid_batch_is_split_and_completed(self, urlopen):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, target = root / "en_us.snbt", root / "zh_tw.snbt"
            source.write_text('{first:"First", second:"Second"}', encoding="utf-8")
            args = ["translate", str(source), "--out", str(target), "--cache", str(root / "cache.db")]
            urlopen.side_effect = [responses([{"id": 0, "text": "只回傳一筆"}]),
                                   responses([{"id": 0, "text": "第一個"}]),
                                   responses([{"id": 0, "text": "第二個"}])]
            with (patch.dict(os.environ, {"OPENAI_API_KEY": "fake"}),
                  contextlib.redirect_stdout(io.StringIO()) as log):
                self.assertEqual(main(args), 0)
            self.assertIn("retrying in smaller batches", log.getvalue())
            self.assertEqual(urlopen.call_count, 3)
            self.assertEqual(parse(target.read_text(encoding="utf-8")).entries[("second",)].value, "第二個")

    @patch("ftb_quest_zh.openai_api.urlopen")
    def test_approved_values_are_excluded_and_single_retry_is_packaged(self, urlopen):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "en_us.snbt"
            target = root / "zh_tw.snbt"
            old_source = root / "pilot-en.snbt"
            old_target = root / "pilot-zh.snbt"
            patch_path = root / "patch.zip"
            source.write_text('{first:"First", second:"&aTake", third:"Third"}', encoding="utf-8")
            old_source.write_text('{first:"First"}', encoding="utf-8")
            old_target.write_text('{first:"第一個"}', encoding="utf-8")
            flags = ["--approved-source", str(old_source), "--approved-target", str(old_target)]
            urlopen.side_effect = [responses([{"id": 0, "text": "缺少色碼"}, {"id": 1, "text": "第三個"}]),
                                   responses([{"id": 0, "text": "[[[FTB_0]]]拿取"}])]
            with (patch.dict(os.environ, {"OPENAI_API_KEY": "fake"}),
                  contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
                self.assertEqual(main(["translate", str(source), *flags, "--out", str(target),
                                       "--cache", str(root / "cache.db")]), 0)
                package_args = ["package", str(target), "--source", str(source), *flags, "--out", str(patch_path)]
                self.assertEqual(main(package_args), 0)
                target.write_text(target.read_text(encoding="utf-8").replace("第一個", "一號"), encoding="utf-8")
                self.assertEqual(main(package_args + ["--force"]), 1)
            keys = [[entry["key"] for entry in json.loads(json.loads(call.args[0].data)["input"])["entries"]]
                    for call in urlopen.call_args_list]
            self.assertEqual(keys, [["/second", "/third"], ["/second"]])
            with ZipFile(patch_path) as archive:
                self.assertEqual(parse(archive.read(ZIP_MEMBER).decode()).entries[("first",)].value, "第一個")

    @patch("ftb_quest_zh.openai_api.urlopen")
    def test_response_ids_reorder_and_duplicate(self, urlopen):
        entries = [{"id": 0, "text": "One"}, {"id": 1, "text": "Two"}]
        urlopen.return_value = responses([{"id": 1, "text": "貳"}, {"id": 0, "text": "壹"}])
        self.assertEqual(translate_batch("fake", "test-model", {}, entries), ["壹", "貳"])
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(request.get_header("Authorization"), "Bearer fake")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "test-model")
        self.assertFalse(payload["store"])
        self.assertTrue(payload["text"]["format"]["strict"])
        urlopen.return_value = responses([{"id": 0, "text": "甲"}, {"id": 0, "text": "乙"}])
        with self.assertRaisesRegex(APIError, "IDs"):
            translate_batch("fake", "test-model", {}, entries)

    @patch("ftb_quest_zh.openai_api.time.sleep")
    @patch("ftb_quest_zh.openai_api.urlopen")
    def test_rate_limit_retry(self, urlopen, sleep):
        too_many = HTTPError(ENDPOINT, 429, "Rate limit", {"Retry-After": "3"},
                             io.BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}'))
        urlopen.side_effect = [too_many, responses([{"id": 0, "text": "好"}])]
        self.assertEqual(translate_batch("fake", "test-model", {}, [{"id": 0}]), ["好"])
        sleep.assert_called_once_with(3)

    @patch("ftb_quest_zh.openai_api.urlopen")
    def test_cli_resumes_and_keeps_output_atomic(self, urlopen):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, out, env = root / "en_us.snbt", root / "zh_tw.snbt", root / ".env"
            glossary = root / "glossary.json"
            source.write_text('{title:"&6Workbench", desc:"Bring {player}", break:"{@pagebreak}"}',
                              encoding="utf-8")
            glossary.write_text(json.dumps({"Workbench": "工作台", "Unused": "未使用"}), encoding="utf-8")
            env.write_text("OPENAI_API_KEY=fake\nOPENAI_MODEL=test-model\n", encoding="utf-8")
            args = ["translate", str(source), "--out", str(out), "--env-file", str(env),
                    "--glossary", str(glossary), "--cache", str(root / "cache.db"), "--batch-size", "1"]
            urlopen.side_effect = [responses([{"id": 0, "text": "[[[FTB_0]]]工作台"}]),
                                   responses([{"id": 0, "text": "壞掉的佔位符"}]),
                                   responses([{"id": 0, "text": "帶給 [[[FTB_0]]]"}])]
            with (patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(io.StringIO()),
                  contextlib.redirect_stderr(io.StringIO()) as errors):
                self.assertEqual(main(args), 1)
                self.assertFalse(out.exists())
                self.assertIn("markers changed", errors.getvalue())
                self.assertEqual(main(args), 0)
                self.assertEqual(main(args), 1)
            self.assertEqual(urlopen.call_count, 3)
            requests = [json.loads(call.args[0].data) for call in urlopen.call_args_list]
            self.assertEqual(json.loads(requests[0]["input"])["glossary"], {"Workbench": "工作台"})
            self.assertTrue(all(request["model"] == "test-model" for request in requests))
            content = out.read_text(encoding="utf-8")
            self.assertEqual(parse(content).entries[("title",)].value, "&6工作台")
            self.assertEqual(parse(content).entries[("desc",)].value, "帶給 {player}")
            self.assertEqual(parse(content).entries[("break",)].value, "{@pagebreak}")


if __name__ == "__main__":
    unittest.main()

