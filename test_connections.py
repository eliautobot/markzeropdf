"""The three kinds of connection working together: the brain (Claude beside ChatGPT and endpoints), one voice
connection per browser (with ElevenLabs), and the optional decision model the assistant can call.

The services themselves are stood in for here. Each client has its own tests: test_claude_models, test_elevenlabs
and test_decisions."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audio_profiles
import claude_models
import decisions
import elevenlabs_voice
import inference
import openai_voice as voice
import qc
import store
from store import Problem
import test_audio
from test_audio import recording
import test_workspace
import workspace_agent as wa


class BrainAndVoice(unittest.TestCase):
    def setUp(self):
        test_audio.AudioCase.setUp(self)
        self.current = self.call("voice_settings", {})["selection"]

    def call(self, op, p):
        return voice.audio_operation(self.account, op, p)

    def save(self, **sides):
        args = dict(stamp=self.current["stamp"], stt=dict(kind="default"), tts=dict(kind="default"))
        args.update(sides)
        info = self.call("voice_settings_save", args)
        self.current = info["selection"]
        return info

    def test_claude_is_a_brain_beside_chatgpt_and_endpoints(self):
        rows = inference.settings(self.account, "inference_status", {})["connections"]
        self.assertEqual([(r["id"], r["kind"]) for r in rows], [("chatgpt", "chatgpt"), ("claude", "claude")])
        claude = rows[1]
        self.assertEqual(claude["label"], "Claude")
        self.assertTrue(claude["note"])
        self.assertEqual(claude["ready"], claude["installed"] and (claude["has_key"] or claude["computer"]))
        self.assertEqual(inference.settings(self.account, "inference_select", {"id": "claude"})["active"], "claude")
        brain = inference.resolve(self.account, "claude")
        self.assertIsInstance(brain, claude_models.Claude)
        self.assertIsInstance(brain, inference.Connection)
        self.assertEqual((brain.id, brain.label), ("claude", "Claude"))
        with self.assertRaises(Problem) as stale:
            inference.resolve(self.account, "chatgpt")
        self.assertEqual(stale.exception.status, 409)
        with self.assertRaises(Problem):
            inference.settings(self.account, "inference_select", {"id": "no-such-connection"})
        # The assistant's own instructions are kept per brain, so Claude's do not leak into ChatGPT's.
        self.assertTrue(wa.role_settings(self.account, "claude", "Answer in one sentence.")["custom"])
        inference.settings(self.account, "inference_select", {"id": "chatgpt"})
        self.assertFalse(wa.role_settings(self.account, "chatgpt")["custom"])
        added = inference.settings(self.account, "inference_save", dict(label="Local", url="http://127.0.0.1:9/v1", model="m"))
        self.assertEqual([r["kind"] for r in added["connections"]], ["chatgpt", "claude", "endpoint"])

    def test_a_saved_claude_key_never_leaves_the_server(self):
        with patch.object(claude_models, "installed", return_value=True):
            saved = claude_models.operation(self.account, "claude_key_save", {"key": "sk-ant-test-key"})
            self.assertTrue(saved["has_key"] and saved["ready"])
            listed = inference.settings(self.account, "inference_status", {})
            self.assertNotIn("sk-ant-test-key", json.dumps([saved, listed]))
            self.assertEqual(self.account.read()["claude"]["key"], "sk-ant-test-key")
            self.assertFalse(claude_models.operation(self.account, "claude_key_save", {"key": ""})["has_key"])

    def test_elevenlabs_listens_and_speaks_with_one_key(self):
        offered = self.call("voice_settings", {})["defaults"]
        self.assertEqual(offered["elevenlabs"], dict(elevenlabs_voice.MODELS, voice=elevenlabs_voice.VOICE))
        self.assertEqual(offered["openai"], dict(audio_profiles.MODELS, voice="marin"))
        with self.assertRaises(Problem) as missing:
            self.save(stt=dict(kind="elevenlabs"))
        self.assertIn("ElevenLabs API key", str(missing.exception))
        # The key is typed once, on either side, and serves both.
        info = self.save(stt=dict(kind="elevenlabs", key="el-secret"), tts=dict(kind="elevenlabs", voice="voice-1"))
        self.assertNotIn("el-secret", json.dumps(info))
        self.assertEqual([info["config"][side]["has_key"] for side in ("stt", "tts")], [True, True])
        self.assertEqual((info["selection"]["stt"], info["selection"]["tts"]), ("elevenlabs", "elevenlabs"))
        self.assertEqual(info["config"]["tts"]["model"], elevenlabs_voice.MODELS["tts"])
        request = dict(route="elevenlabs", stamp=self.current["stamp"])
        with patch.object(elevenlabs_voice, "transcribe", return_value={"text": "Check the inlet."}) as heard:
            out = self.call("voice_transcribe", dict(request, audio=self.p["audio"]))
        self.assertEqual(out, {"text": "Check the inlet."})
        heard.assert_called_once_with("el-secret", recording(), elevenlabs_voice.MODELS["stt"], elevenlabs_voice.URL)
        with patch.object(elevenlabs_voice, "speak", return_value={"audio": "AAAA", "mime": "audio/mpeg"}) as spoken:
            out = self.call("voice_speak", dict(request, text="Read this."))
        self.assertEqual(out["mime"], "audio/mpeg")
        spoken.assert_called_once_with("el-secret", "Read this.", elevenlabs_voice.MODELS["tts"], "voice-1", elevenlabs_voice.URL)
        # Saving again without retyping keeps the key, and an explicit empty key is refused because the service needs one.
        self.assertTrue(self.save(stt=dict(kind="elevenlabs"), tts=dict(kind="elevenlabs", voice="voice-2"))["config"]["stt"]["has_key"])
        with self.assertRaises(Problem):
            self.save(stt=dict(kind="elevenlabs", key=""), tts=dict(kind="local"))

    def test_voice_list_uses_the_typed_key_or_the_saved_one(self):
        catalog = [{"id": "v1", "label": "Rachel"}]
        with patch.object(elevenlabs_voice, "voices", return_value=catalog) as listed:
            with self.assertRaises(Problem):
                self.call("voice_voices", {})
            self.assertEqual(self.call("voice_voices", {"key": "typed-key"}), {"voices": catalog})
            listed.assert_called_once_with("typed-key", elevenlabs_voice.URL)
            self.save(tts=dict(kind="elevenlabs", key="saved-key"))
            self.call("voice_voices", {})
            self.assertEqual(listed.call_args.args, ("saved-key", elevenlabs_voice.URL))
        with self.assertRaises(Problem):
            self.call("voice_voices", {"key": "bad key with spaces"})

    def test_the_voice_stays_when_the_brain_changes(self):
        self.save(tts=dict(kind="elevenlabs", key="el-secret", voice="voice-1"))
        before = self.call("voice_settings", {})
        inference.settings(self.account, "inference_select", {"id": "claude"})
        after = self.call("voice_settings", {})
        self.assertEqual(after["config"], before["config"])
        self.assertEqual((after["selection"]["tts"], after["selection"]["provider"]), ("elevenlabs", "claude"))
        with patch.object(elevenlabs_voice, "speak", return_value={"audio": "AAAA", "mime": "audio/mpeg"}) as spoken:
            self.call("voice_speak", dict(provider="claude", route="elevenlabs", stamp=after["selection"]["stamp"], text="Still here."))
        spoken.assert_called_once()

    def test_browser_only_operations_are_registered(self):
        internal = voice.PRIVATE | claude_models.PRIVATE | decisions.PRIVATE
        self.assertTrue({"voice_voices", "claude_status", "claude_key_save", "decision_status", "decision_save", "decision_test"} <= internal)
        self.assertFalse(internal & set(qc.OPS))
        script = (Path(qc.__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("/^(assistant|inference|chatgpt|claude|decision|voice)_/", script)


class AssistantDecisions(unittest.TestCase):
    """The decide tool as the built-in assistant sees it."""
    write = test_workspace.WorkspaceCase.write
    op = test_workspace.WorkspaceCase.op
    run_turn = test_workspace.WorkspaceCase.run_turn
    call = staticmethod(test_workspace.WorkspaceCase.call)
    answer = staticmethod(test_workspace.WorkspaceCase.answer)
    HELPER = {"config": {"kind": "compatible", "url": "http://127.0.0.1:9/v1", "key": "k", "model": "fast"}, "claude": {}}
    QUESTION = {"instructions": "Is this comment about drainage?", "options": {"yes": "about drainage", "no": "anything else"}}

    def setUp(self):
        test_workspace.WorkspaceCase.setUp(self)
        self.first = self.write("comment_create", review=self.review, comment={"title": "Drainage", "text": "Inlet spacing exceeds the spread limit."})["id"]
        self.second = self.write("comment_create", review=self.review, comment={"text": "Add a north arrow."})["id"]

    def scripted(self, *replies):
        bodies, queue = [], iter(replies)
        def model(account, generation, model, effort, body, on_text=None):
            bodies.append(json.loads(json.dumps(body)))
            return next(queue)
        return bodies, model

    @staticmethod
    def result(body):
        return json.loads(body["input"][-1]["output"][0]["text"])

    def test_tool_is_offered_only_when_a_decision_model_is_connected(self):
        bodies, model = self.scripted(self.answer())
        self.run_turn(model)
        self.assertNotIn("decide", [tool["name"] for tool in bodies[0]["tools"]])
        self.assertNotIn("decision model", bodies[0]["instructions"])
        # A model that calls it anyway is told the tool does not exist.
        bodies, model = self.scripted([self.call("decide", dict(self.QUESTION, comments={"review": self.review}))], self.answer())
        self.run_turn(model)
        self.assertIn("Unknown assistant tool", self.result(bodies[1])["error"])

    def test_assistant_sorts_a_reviews_comments_through_the_decision_model(self):
        bodies, model = self.scripted([self.call("decide", dict(self.QUESTION, comments={"review": self.review}))], self.answer())
        asked = []
        def decide(config, instructions, options, items, claude=None, seconds=120):
            asked.append((config, instructions, options, items, claude))
            return {"decisions": [{"id": self.first, "choice": "yes", "confidence": 0.93}, {"id": self.second, "choice": "no", "confidence": 0.88}],
                    "undecided": [], "service": "fast", "model": "fast"}
        with patch.object(wa, "decision_helper", return_value=self.HELPER), patch.object(decisions, "decide", side_effect=decide):
            turn = self.run_turn(model)
        self.assertEqual(turn["answer"], "Reviewed requested actions.")
        self.assertIn("decide", [tool["name"] for tool in bodies[0]["tools"]])
        self.assertIn("A decision model is connected", bodies[0]["instructions"])
        config, instructions, options, items, claude = asked[0]
        self.assertEqual((config, claude), (self.HELPER["config"], {}))
        self.assertEqual((instructions, options), (self.QUESTION["instructions"], self.QUESTION["options"]))
        self.assertEqual([item["id"] for item in items], [self.first, self.second])
        self.assertEqual(items[0]["text"].splitlines()[:2], ["Title: Drainage", "Comment: Inlet spacing exceeds the spread limit."])
        self.assertEqual(self.result(bodies[1]), {"decided_by": "fast", "counts": {"yes": 1, "no": 1}, "matched": 2, "undecided": [],
                                                  "items": {"yes": [[self.first, 0.93]], "no": [[self.second, 0.88]]}})
        self.assertTrue(any(step["label"].startswith("Ask the decision model") for step in turn["steps"]))
        self.assertNotIn('"k"', json.dumps(turn))

    def test_listed_ids_filters_and_plain_items(self):
        seen = []
        def decide(config, instructions, options, items, claude=None, seconds=120):
            seen.append(items)
            return {"decisions": [], "undecided": [item["id"] for item in items], "service": "fast", "model": "fast"}
        calls = [self.call("decide", dict(self.QUESTION, comments={"review": self.review, "ids": [self.second]})),
                 self.call("decide", dict(self.QUESTION, comments={"review": self.review, "query": "north arrow"})),
                 self.call("decide", dict(self.QUESTION, items=[{"id": "a", "text": "Pipe slope"}]))]
        bodies, model = self.scripted(calls, self.answer())
        with patch.object(wa, "decision_helper", return_value=self.HELPER), patch.object(decisions, "decide", side_effect=decide):
            self.run_turn(model)
        self.assertEqual([[item["id"] for item in items] for items in seen], [[self.second], [self.second], ["a"]])

    def test_only_the_wanted_options_are_listed_and_a_long_register_is_decided_in_parts(self):
        third = self.write("comment_create", review=self.review, comment={"text": "Ditch grade is too flat."})["id"]
        seen = []
        def decide(config, instructions, options, items, claude=None, seconds=120):
            seen.append([item["id"] for item in items])
            return {"decisions": [{"id": item["id"], "choice": "no" if item["id"] == self.second else "yes", "confidence": None if item["id"] == third else 0.8249}
                                  for item in items if item["id"] != self.first],
                    "undecided": [item["id"] for item in items if item["id"] == self.first], "service": "fast", "model": "fast"}
        about = {"review": self.review}
        calls = [self.call("decide", dict(self.QUESTION, comments=about, list=["yes"])),
                 self.call("decide", dict(self.QUESTION, comments=dict(about, offset=2), list=["yes"])),
                 self.call("decide", dict(self.QUESTION, comments=dict(about, offset=3))),
                 self.call("decide", dict(self.QUESTION, comments=dict(about, offset=-1))),
                 self.call("decide", dict(self.QUESTION, comments=about, list=["maybe"]))]
        bodies, model = self.scripted(calls, self.answer())
        with patch.object(wa, "decision_helper", return_value=self.HELPER), patch.object(decisions, "decide", side_effect=decide), \
                patch.object(decisions, "MAX_ITEMS", 2):
            self.run_turn(model)
        outputs = [json.loads(item["output"][0]["text"]) for item in bodies[1]["input"] if item.get("type") == "function_call_output"]
        self.assertEqual(seen, [[self.first, self.second], [third]])
        self.assertEqual(outputs[0], {"decided_by": "fast", "counts": {"yes": 0, "no": 1}, "items": {"yes": []}, "undecided": [self.first],
                                      "matched": 3, "next_offset": 2})
        self.assertEqual(outputs[1], {"decided_by": "fast", "counts": {"yes": 1, "no": 0}, "items": {"yes": [[third, None]]}, "undecided": [], "matched": 3})
        self.assertIn("Only 3 comments match", outputs[2]["error"])
        self.assertIn("nonnegative offset", outputs[3]["error"])
        self.assertIn("Under list, name options exactly", outputs[4]["error"])
        self.assertEqual(seen, [[self.first, self.second], [third]])      # a mistaken call asks the decision model nothing
        with self.assertRaisesRegex(Problem, "Under list, name options exactly"):
            wa.decide(dict(self.QUESTION, comments=about, list="yes"), self.HELPER, None)

    def test_mistakes_and_an_unreachable_service_do_not_end_the_turn(self):
        def unreachable(*args, **kwargs):
            raise Problem("The decision service could not be reached.", 502)
        calls = [self.call("decide", dict(self.QUESTION, comments={"review": self.review, "ids": ["QC-NOPE"]})),
                 self.call("decide", dict(self.QUESTION, comments={"review": self.review}))]
        bodies, model = self.scripted(calls, self.answer())
        with patch.object(wa, "decision_helper", return_value=self.HELPER), patch.object(decisions, "decide", side_effect=unreachable):
            turn = self.run_turn(model)
        self.assertEqual(turn["answer"], "Reviewed requested actions.")
        outputs = [json.loads(item["output"][0]["text"]) for item in bodies[1]["input"] if item.get("type") == "function_call_output"]
        self.assertIn("No such comment", outputs[0]["error"])
        self.assertEqual(outputs[1]["error"], "The decision service could not be reached.")
        self.assertIn("Decide these items yourself", outputs[1]["action"])


if __name__ == "__main__":
    unittest.main()
