"""Deepgram voice pipeline: provider selection (ElevenLabs off the default path), Aura-2 / Flux TTS streaming and error
sanitizing, Flux and Nova-3 streaming URLs and turn-event normalization, Hindi digit re-joining, echo-aware barge-in,
the server-held stream turn tokens and speculative drafts, Deepgram speech through the speech route, and the defects
found in the Deepgram browser runs (payment term read as delivery, split interruption turns).

All provider calls are mocked; a fake DEEPGRAM_API_KEY is patched in so no test can reach Deepgram.
"""
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import deepgram_voice as dg
import elevenlabs_voice as el
import voice_audio
import voice_negotiation as vn
from routes import negotiation_stream as ns
from routes import negotiation_voice as route
from tests.test_agent import FakeDB
from tests.test_elevenlabs_voice_agent import AgentSafeguardTest, decision
from tests.test_voice_intelligence import ORIGIN

FAKE_KEY = "dg_test_" + "k" * 40


class FakeResponse:
    def __init__(self, status=200, chunks=(b"\x01\x00\x02",), headers=None, body=None):
        self.status_code, self.ok = status, status < 400
        self.headers = headers or {"dg-request-id": "req-1", "dg-char-count": "12"}
        self._chunks, self._body = list(chunks), body or {}
        self.closed = False

    def iter_content(self, chunk_size=4800):
        yield from self._chunks

    def json(self):
        return self._body

    def close(self):
        self.closed = True


class ProviderSelectionTest(unittest.TestCase):
    def test_deepgram_is_the_default_speaker_and_elevenlabs_needs_an_explicit_opt_in(self):
        env = {"DEEPGRAM_API_KEY": FAKE_KEY, "ELEVENLABS_API_KEY": "sk_" + "x" * 40, "ELEVENLABS_VOICE_ID": "VOICE"}
        with patch.dict(os.environ, env), patch.object(sys, "argv", ["server.py"]):
            os.environ.pop("NEGOTIATION_TTS", None)
            os.environ.pop("NEGOTIATION_STT", None)
            self.assertTrue(dg.tts_enabled())
            self.assertFalse(el.tts_enabled())
            self.assertIs(route.speaker(), dg)
            self.assertEqual(route.stt_provider(), "deepgram")
            self.assertTrue(dg.streaming_enabled())
            with patch.dict(os.environ, {"NEGOTIATION_TTS": "elevenlabs", "NEGOTIATION_STT": "scribe"}):
                self.assertIs(route.speaker(), el)
                self.assertEqual(route.stt_provider(), "scribe")

    def test_models_per_language(self):
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": FAKE_KEY}):
            for name in ("DEEPGRAM_STT_MODEL", "DEEPGRAM_TTS_MODEL", "DEEPGRAM_TTS_MODEL_HI", "DEEPGRAM_STT_MULTI_MODEL"):
                os.environ.pop(name, None)
            self.assertEqual(dg.stt_model("en"), "flux-general-en")
            self.assertEqual(dg.stt_model("hi"), "nova-3")
            self.assertEqual(dg.stt_language("hi"), "hi")
            self.assertEqual(dg.stt_language("hinglish"), "hi")
            self.assertEqual(dg.tts_model("en"), "aura-2-thalia-en")
            self.assertEqual(dg.tts_model("hi"), "flux-anjali-hi")

    def test_public_config_never_contains_the_key(self):
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": FAKE_KEY, "NEGOTIATION_TTS": "deepgram"}):
            config = json.dumps(dg.public_config("en"))
        self.assertNotIn(FAKE_KEY, config)
        self.assertIn("aura-2", config)


class SpeechSynthesisTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"DEEPGRAM_API_KEY": FAKE_KEY})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_aura2_english_streams_aligned_pcm_from_v1_speak(self):
        response = FakeResponse(chunks=[b"\x01\x00\x02", b"\x00\x03", b""])
        session = MagicMock()
        session.post.return_value = response
        with patch("deepgram_voice._session", return_value=session):
            chunks, info = dg.stream_speech("One hundred and eight rupees.", language="en")
            data = list(chunks)
        url = session.post.call_args.args[0]
        self.assertIn("/v1/speak?model=aura-2-thalia-en", url)
        self.assertIn("encoding=linear16", url)
        self.assertIn("sample_rate=24000", url)
        self.assertIn("container=none", url)
        self.assertEqual(json.loads(session.post.call_args.kwargs["data"]), {"text": "One hundred and eight rupees."})
        self.assertTrue(all(len(chunk) % 2 == 0 for chunk in data))
        self.assertEqual(b"".join(data), b"\x01\x00\x02\x00")
        self.assertEqual(info["request_id"], "req-1")
        self.assertTrue(response.closed)

    def test_hindi_uses_a_flux_tts_hindi_voice_on_v2_speak(self):
        session = MagicMock()
        session.post.return_value = FakeResponse()
        with patch("deepgram_voice._session", return_value=session):
            dg.stream_speech("धन्यवाद।", language="hi")
        self.assertIn("/v2/speak?model=flux-anjali-hi", session.post.call_args.args[0])

    def test_errors_are_sanitized_and_classified(self):
        secret = "a" * 40
        session = MagicMock()
        session.post.return_value = FakeResponse(401, body={"err_code": "INVALID_AUTH", "err_msg": f"Invalid credentials {secret}"})
        with patch("deepgram_voice._session", return_value=session), self.assertRaises(dg.DeepgramError) as raised:
            dg.stream_speech("Hello.")
        self.assertEqual(raised.exception.kind, "auth")
        self.assertNotIn(secret, str(raised.exception))
        self.assertNotIn(FAKE_KEY, json.dumps(raised.exception.to_dict()))
        session.post.return_value = FakeResponse(429, body={"err_code": "TOO_MANY_REQUESTS"})
        with patch("deepgram_voice._session", return_value=session), self.assertRaises(dg.DeepgramError) as raised:
            dg.stream_speech("Hello.")
        self.assertEqual(raised.exception.kind, "rate_limited")

    def test_empty_or_oversized_text_is_refused_without_a_request(self):
        session = MagicMock()
        with patch("deepgram_voice._session", return_value=session):
            for text in ("", "x" * (dg.MAX_TTS_CHARS + 1)):
                with self.assertRaises(dg.DeepgramError):
                    dg.stream_speech(text)
        session.post.assert_not_called()


class StreamingRecognitionTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"DEEPGRAM_API_KEY": FAKE_KEY})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_flux_url_enables_native_turn_detection_and_eager_end_of_turn(self):
        url, model = dg.listen_url("en")
        self.assertEqual(model, "flux-general-en")
        self.assertTrue(url.startswith("wss://api.deepgram.com/v2/listen?model=flux-general-en"))
        for part in ("encoding=linear16", "sample_rate=16000", "eot_threshold=0.7", "eager_eot_threshold=0.4", "eot_timeout_ms=3000"):
            self.assertIn(part, url)
        self.assertNotIn("language", url)  # flux-general-en refuses language parameters
        self.assertNotIn(FAKE_KEY, url)

    def test_nova3_url_for_hindi(self):
        url, model = dg.listen_url("hi")
        self.assertEqual(model, "nova-3")
        self.assertIn("/v1/listen?", url)
        for part in ("language=hi", "interim_results=true", "endpointing=700", "utterance_end_ms=1200", "numerals=true"):
            self.assertIn(part, url)

    def stream(self, flux=True):
        stream = dg.ListenStream.__new__(dg.ListenStream)
        stream.flux, stream.events = flux, []
        stream.on_event = stream.events.append
        stream.request_id, stream._turn, stream._in_turn, stream._finals, stream._words = None, 0, False, [], []
        return stream

    def test_flux_turn_info_events_are_normalized(self):
        stream = self.stream()
        words = [{"word": "one", "start": 0.4, "end": 0.6, "confidence": 0.9}, {"word": "fifty", "start": 0.6, "end": 1.1, "confidence": 0.95}]
        for event in ("StartOfTurn", "EagerEndOfTurn", "TurnResumed", "EndOfTurn"):
            stream._flux({"type": "TurnInfo", "event": event, "turn_index": 2, "transcript": "One fifty", "words": words,
                          "end_of_turn_confidence": 0.8, "trigger": "model" if event == "EndOfTurn" else None})
        self.assertEqual([row["type"] for row in stream.events], ["start", "eager", "resumed", "end"])
        end = stream.events[-1]
        self.assertEqual((end["turn"], end["first_word_s"], end["last_word_s"], end["trigger"]), (2, 0.4, 1.1, "model"))

    def test_nova3_results_become_turns_and_split_digits_are_joined(self):
        stream = self.stream(flux=False)
        word = lambda text, start: {"word": text, "punctuated_word": text, "start": start, "end": start + 0.3, "confidence": 0.9}  # noqa: E731
        result = lambda text, final, speech_final, words: {"type": "Results", "is_final": final, "speech_final": speech_final,  # noqa: E731
                                                            "channel": {"alternatives": [{"transcript": text, "words": words}]}}
        stream._nova(result("हमारी कीमत", False, False, [word("हमारी", 0.2)]))
        stream._nova(result("हमारी कीमत 1 5 0 रुपए", True, False, [word("हमारी", 0.2), word("रुपए", 1.5)]))
        stream._nova(result("GST सहित", True, True, [word("GST", 1.9)]))
        types = [row["type"] for row in stream.events]
        self.assertEqual(types[0], "start")
        self.assertEqual(types[-1], "end")
        self.assertEqual(stream.events[-1]["transcript"], "हमारी कीमत 150 रुपए GST सहित")
        self.assertAlmostEqual(stream.events[-1]["last_word_s"], 2.2)
        stream._nova({"type": "UtteranceEnd"})  # nothing pending: no second end
        self.assertEqual(types.count("end"), 1)

    def test_digit_joining_leaves_real_numbers_alone(self):
        self.assertEqual(dg.normalize_transcript("1 5 0 रुपए"), "150 रुपए")
        self.assertEqual(dg.normalize_transcript("12 days, 18% GST, 1,500 total, 112.50"), "12 days, 18% GST, 1,500 total, 112.50")


class EchoAwareBargeInTest(unittest.TestCase):
    BUYER = ["Hi Deccan, this is Priya from BidTrust, calling about your quotation for Cable 01.",
             "Hi Deccan, this is Priya from BidTrust, calling about your quotation for Cable 01."]

    def test_buyer_words_coming_back_are_not_a_barge_in(self):
        for text in ("Hi, Deccan. This is Priya from Bid Trust.", "calling about your quotation", "This is Priya"):
            supplier, novel = voice_audio.supplier_speech(text, self.BUYER, True)
            self.assertFalse(supplier, (text, novel))

    def test_supplier_words_are_a_barge_in(self):
        for text in ("Sorry to interrupt.", "No, delivery will be ten days", "actually"):
            self.assertTrue(voice_audio.supplier_speech(text, self.BUYER, True)[0], text)
        self.assertTrue(voice_audio.supplier_speech("Priya", self.BUYER, False)[0])  # buyer silent: any words count

    def test_spelling_variants_of_the_buyers_words_count_as_echo(self):
        echo, overlap = voice_audio.buyer_echo("This is Priya from Bid Trust about your quotation", self.BUYER)
        self.assertTrue(echo, overlap)
        self.assertFalse(voice_audio.buyer_echo("Our price is 150 rupees per metre", ["Could you do 127 rupees per metre?"])[0])


class StreamTurnTest(unittest.TestCase):
    def test_tokens_are_single_use_and_bound_to_the_session(self):
        token = ns.put_stream_turn(ns.StreamTurn("s1", "Yes.", b"", {}, {"provider": "Deepgram"}, 400, None))
        self.assertIsNone(ns.take_stream_turn(token, "other-session"))
        self.assertIsNotNone(ns.take_stream_turn(token, "s1"))
        self.assertIsNone(ns.take_stream_turn(token, "s1"))

    def test_a_draft_is_used_only_for_the_same_transcript_and_unchanged_state(self):
        from concurrent.futures import Future
        session = {"version": 3, "status": "active", "speech_events": [], "undelivered": []}
        draft = ns.Draft(session, "150 rupees", "150 rupees", True)
        draft.future = Future()
        draft.future.set_result({"state": {}, "response": {}, "timings": {}})
        self.assertIsNone(ns.Draft.result_for(draft, {**session, "version": 4}, "150 rupees", True))
        draft2 = ns.Draft(session, "150 rupees", "150 rupees", True)
        draft2.future = draft.future
        self.assertIsNone(draft2.result_for(session, "150 rupees including GST", True))
        draft3 = ns.Draft(session, "150 rupees", "150 rupees", True)
        draft3.future = draft.future
        changed = {**session, "speech_events": [{"response_id": "r1", "phase": "ended", "interrupted": True}]}
        self.assertIsNone(draft3.result_for(changed, "150 rupees", True))
        draft4 = ns.Draft(session, "150 rupees", "150 rupees", True)
        draft4.future = draft.future
        self.assertIsNotNone(draft4.result_for(session, "150 rupees", True))
        self.assertTrue(draft4.report()["used"])


class DeepgramRouteTest(unittest.TestCase):
    """Server-held stream turns through /turns, and Deepgram audio through the speech route."""

    def setUp(self):
        self.db = FakeDB()
        AgentSafeguardTest._route(self, self.db)
        self.env = patch.dict(os.environ, {"NEGOTIATION_TTS": "deepgram", "NEGOTIATION_AGENT": "on", "DEEPGRAM_API_KEY": FAKE_KEY})
        self.env.start()
        self.addCleanup(self.env.stop)
        for item in (patch("negotiation_intelligence.reasoning_enabled", return_value=True),
                     patch("deepgram_voice.warm_up_async")):
            item.start()
            self.addCleanup(item.stop)

    def create(self):
        response = self.client.post("/voice-api/negotiations", headers=ORIGIN, json={
            "tender_id": "TND-T", "supplier_id": "SUP-01", "language": "en", "consent": True})
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()

    def test_a_stream_turn_token_submits_the_server_held_transcript(self):
        created = self.create()
        session_id = created["session"]["_id"]
        self.assertEqual(created["session"]["tts"]["provider"], "Deepgram")
        wav = ns.to_wav(b"\x10\x00" * 16000)
        record = {"provider": "Deepgram", "model": "flux-general-en", "streaming": True, "eot_ms": 420}
        token = ns.put_stream_turn(ns.StreamTurn(session_id, "Our price is 150 rupees per metre, including GST.", wav,
                                                 voice_audio.audio_stats(wav), record, 420, None))
        scripted = decision("Thanks. Is 150 rupees per metre your best price?", asks="lowest_price", intent="new_supplier_offer",
                            supplier_price={"amount": 150, "basis": "per_unit", "includes_gst": True, "stance": "offer",
                                            "corrects_previous": False, "condition": None, "evidence": "150 rupees per metre"})
        with patch("voice_agent.call_agent", return_value=(scripted, {"provider": "Superlinked SIE", "model": "scripted", "latency_ms": 1})):
            reply = self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=ORIGIN, json={
                "stream_turn": token, "expected_version": created["session"]["version"], "transport": "stream"})
        body = reply.get_json()
        self.assertEqual(reply.status_code, 200, body)
        self.assertEqual(body["source"], "stream")
        self.assertEqual(body["transcript"], "Our price is 150 rupees per metre, including GST.")
        stored = self.db.negotiation_sessions.find_one({"_id": session_id})
        self.assertEqual(stored["turns"][-1]["stt"]["provider"], "Deepgram")
        self.assertEqual(stored["turns"][-1]["source"], "stream")
        self.assertEqual(stored["lines"][0]["offer"]["unit_price_inr"], "150")
        self.assertEqual(len(list(self.db.negotiation_audio.find({"session_id": session_id}))), 1)  # for post-call verification
        again = self.client.post(f"/voice-api/negotiations/{session_id}/turns", headers=ORIGIN, json={
            "stream_turn": token, "expected_version": body["session"]["version"]})
        self.assertEqual(again.status_code, 404)  # a token cannot be replayed

    def test_a_live_session_never_accepts_browser_supplied_text(self):
        created = self.create()
        response = self.client.post(f"/voice-api/negotiations/{created['session']['_id']}/turns", headers=ORIGIN, json={
            "text": "We accept 100 rupees.", "expected_version": created["session"]["version"]})
        self.assertEqual(response.status_code, 400)

    def test_deepgram_speaks_exactly_the_approved_spoken_text(self):
        created = self.create()
        session_id, first = created["session"]["_id"], created["response"]
        url = f"/voice-api/negotiations/{session_id}/speech/{first['response_id']}?sha256={first['speech_sha256']}"
        info = {"request_id": "dg-1", "first_byte_ms": 280, "voice_id": "aura-2-thalia-en", "model": "aura-2-thalia-en"}
        with patch("deepgram_voice.stream_speech", return_value=(iter([b"\x00\x01" * 8]), info)) as tts:
            ok = self.client.get(url, headers=ORIGIN)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers["X-TTS-Provider"], "Deepgram")
        self.assertEqual(ok.headers["X-TTS-Model"], "aura-2-thalia-en")
        self.assertEqual(ok.headers["X-Sample-Rate"], "24000")
        self.assertEqual(tts.call_args.args[0], first["speech"])
        with patch("deepgram_voice.stream_speech", side_effect=dg.DeepgramError("unavailable", "Deepgram returned HTTP 503", 503)):
            failed = self.client.get(url, headers=ORIGIN)
        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.get_json()["provider"], "Deepgram")

    def test_guard_runs_on_both_forms_one_after_the_other(self):
        models = MagicMock()
        order = []
        models.guard.side_effect = lambda text, stage: order.append(stage) or {"verdict": "safe", "allowed": True, "model": "g"}
        verdict, error = route.guard_speech(models, "Could you do 127 rupees?", "Could you do one hundred and twenty-seven rupees?", "T")
        self.assertIsNone(error)
        self.assertEqual(verdict["checked"], "spoken form and display text")
        self.assertEqual(order, ["T (spoken form)", "T (display text)"])
        models.guard.side_effect = lambda text, stage: {"verdict": "unsafe", "allowed": False, "model": "g"}
        verdict, _ = route.guard_speech(models, "a 1", "a one", "T")
        self.assertFalse(verdict["allowed"])
        self.assertEqual(models.guard.call_count, 3)  # an unsafe spoken form ends the check


class BrowserRunRegressionTest(unittest.TestCase):
    """Defects found in the Deepgram browser runs."""

    def test_payment_after_delivery_is_not_a_delivery_time(self):
        # Flux punctuated the supplier's "thirty days after delivery and invoice" as two clauses; the old parser recorded
        # "30 days" as the delivery time and the agent asked the supplier to deliver in 10 days instead of 30.
        parsed = vn.parse_turn("Yes. Thirty days after delivery, an invoice is fine.", "payment")
        self.assertIsNone(parsed["delivery"])
        self.assertEqual(str(parsed["payment"]["count"]), "30")
        self.assertEqual(str(vn.parse_turn("We can deliver 10 days after the PO.", "delivery")["delivery"]["count"]), "10")
        both = vn.parse_turn("Payment 30 days after delivery, delivery in 12 days.", None)
        self.assertEqual((str(both["payment"]["count"]), str(both["delivery"]["count"])), ("30", "12"))

    def test_hindi_digits_split_by_nova3_parse_as_one_price(self):
        parsed = vn.parse_turn(dg.normalize_transcript("जी, हमारी कीमत 1 5 0 रुपए प्रति meter है GST सहित."), "price")
        self.assertEqual([str(row["value"]) for row in parsed["amounts"]], ["150"])
        self.assertTrue(parsed["includes_gst"])


if __name__ == "__main__":
    unittest.main()
