import json
import unittest
from unittest.mock import patch

from lyrics_service import (
    _lyrics_artist_matches,
    _lyrics_binimum,
    _lyrics_identify_isrc,
    _lyrics_kpoe,
    _lyrics_lrc,
    _lyrics_lrc_red,
    _lyrics_lrclib,
    _lyrics_result,
    _lyrics_rank,
    _lyrics_safe_document_url,
    _lyrics_title_matches,
    _lyrics_ttml,
    _lyrics_unison,
    _rank_unique_lyrics_candidates,
    _usable_lyrics,
)


class LyricsParsingTests(unittest.TestCase):
    def test_lrc_offset_multiple_timestamps_and_section_labels(self):
        rows = _lyrics_lrc(
            "[offset: 500]\n"
            "[00:01.25][00:02.50]First line <00:01.75>\n"
            "[Verse 2][00:03.00]Second line"
        )
        self.assertEqual(rows, [
            {"time": 0.75, "text": "First line"},
            {"time": 2.0, "text": "First line"},
            {"time": 2.5, "text": "Second line"},
        ])

    def test_ttml_namespaces_and_nested_text(self):
        rows = _lyrics_ttml(
            '<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:01.250">'
            'Hello <span>world</span></p><p begin="2s">Again</p></body></tt>'
        )
        self.assertEqual(rows, [
            {"time": 1.25, "text": "Hello world"},
            {"time": 2.0, "text": "Again"},
        ])

    def test_kpoe_distinguishes_milliseconds_from_seconds(self):
        milliseconds = _lyrics_kpoe({
            "metadata": {"totalDuration": "03:00"},
            "lyrics": [{"time": 45000, "text": "First"}, {"time": 120000, "text": "Second"}],
        })
        seconds = _lyrics_kpoe({
            "metadata": {"totalDuration": "03:00"},
            "lyrics": [{"time": 45, "text": "First"}, {"time": 120, "text": "Second"}],
        })
        self.assertEqual([row["time"] for row in milliseconds], [45, 120])
        self.assertEqual([row["time"] for row in seconds], [45, 120])


class LyricsMatchingTests(unittest.TestCase):
    def test_title_match_accepts_exact_bilingual_alias_not_partial_words(self):
        self.assertTrue(_lyrics_title_matches("เพลงใหม่ (New Song)", "New Song"))
        self.assertTrue(_lyrics_title_matches("เพลงใหม่ (New Song)", "เพลงใหม่"))
        self.assertFalse(_lyrics_title_matches("Blue", "Blue Moon"))

    def test_artist_match_handles_aliases_and_featured_credits_without_substrings(self):
        self.assertTrue(_lyrics_artist_matches("ส้มมารี", "Zom Marie"))
        self.assertTrue(_lyrics_artist_matches("Tilly Birds", "Tilly Birds feat. Mark Tuan"))
        self.assertTrue(_lyrics_artist_matches("WANYAi", "แว่นใหญ่"))
        self.assertFalse(_lyrics_artist_matches("Mir", "Mirror"))

    def test_isrc_resolution_rejects_wrong_recording_and_caches_verified_match(self):
        results = [
            {"track_name": "Blue", "artist_name": "Artist A", "duration": 251,
             "isrc": "GBABC1234567"},
            {"track_name": "Blue Moon", "artist_name": "Artist A", "duration": 240,
             "isrc": "GBABC1234568"},
            {"track_name": "Blue", "artist_name": "Artist A", "duration": 240,
             "isrc": "USRC17607839", "lyricsUrl": "https://lrc.red/s/USRC17607839.ttml"},
        ]
        with patch.dict("lyrics_service._ISRC_CACHE", clear=True):
            with patch("lyrics_service._lyrics_http", return_value=json.dumps({"results": results})) as http:
                track = {"videoId": "abcdefghijk", "title": "Artist A - Blue", "author": "Artist A",
                         "duration": 240}
                identity = _lyrics_identify_isrc(track)
                cached = _lyrics_identify_isrc(track)
            self.assertEqual(identity["isrc"], "USRC17607839")
            self.assertEqual(identity["lyricsUrl"], "https://lrc.red/s/USRC17607839.ttml")
            self.assertEqual(cached, identity)
            http.assert_called_once()

    def test_isrc_document_url_only_allows_expected_https_hosts(self):
        self.assertEqual(
            _lyrics_safe_document_url("https://lrc.red/s/USRC17607839.ttml"),
            "https://lrc.red/s/USRC17607839.ttml",
        )
        self.assertEqual(_lyrics_safe_document_url("http://lrc.red/s/song.ttml"), "")
        self.assertEqual(_lyrics_safe_document_url("https://lrc.red.attacker.test/song.ttml"), "")
        self.assertEqual(_lyrics_safe_document_url("https://user@lrc.red/song.ttml"), "")

    def test_isrc_aware_provider_fetches_by_recording_id(self):
        track = {"videoId": "abcdefghijk", "title": "Artist A - Blue", "author": "Artist A",
                 "duration": 240, "_lyrics_isrc": "USRC17607839", "_lyrics_isrc_resolved": True}
        raw = "[00:01.00]Exact recording line"
        with patch("lyrics_service._lyrics_http", return_value=raw) as http:
            result = _lyrics_lrc_red(track)
        self.assertEqual(result["match"], "isrc")
        self.assertEqual(result["sourceUrl"], "https://lrc.red/s/USRC17607839")
        self.assertIn("USRC17607839.ttml", http.call_args.args[0])

    def test_binimum_uses_identified_document_without_searching_again(self):
        track = {"videoId": "abcdefghijk", "title": "Artist A - Blue", "author": "Artist A",
                 "duration": 240, "_lyrics_isrc": "USRC17607839", "_lyrics_isrc_resolved": True,
                 "_lyrics_lyrics_url": "https://lrc.red/s/USRC17607839.ttml"}
        raw = '<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:01.0">Exact line</p></body></tt>'
        with patch("lyrics_service._lyrics_http", return_value=raw) as http:
            result = _lyrics_binimum(track)
        self.assertEqual(result["match"], "isrc")
        self.assertEqual(result["sourceUrl"], "https://lrc.red/s/USRC17607839.ttml")
        http.assert_called_once()

    def test_lrclib_rejects_wrong_title_even_when_artist_and_duration_match(self):
        wrong_song = {
            "trackName": "Blue Moon",
            "artistName": "Artist A",
            "duration": 240,
            "syncedLyrics": "[00:00.00]Wrong song",
        }

        def fake_http(url, **_kwargs):
            if "/get?" in url:
                return json.dumps(wrong_song)
            return "[]"

        with patch("lyrics_service._lyrics_http", side_effect=fake_http):
            result = _lyrics_lrclib({
                "title": "Artist A - Blue",
                "author": "Artist A",
                "duration": 240,
                "videoId": "abcdefghijk",
            })
        self.assertIsNone(result)

    def test_unison_result_preserves_song_and_submitter_attribution(self):
        payload = {
            "success": True,
            "data": {
                "videoId": "abcdefghijk",
                "format": "lrc",
                "lyrics": "[00:01.00]Line",
                "submitter": {"displayName": "Contributor", "keyId": "key-123"},
            },
        }
        with patch("lyrics_service._lyrics_http", return_value=json.dumps(payload)):
            result = _lyrics_unison({"videoId": "abcdefghijk", "title": "Song - Artist"})
        self.assertEqual(result["source"], "Unison")
        self.assertEqual(result["sourceUrl"], "https://unison.betterlyrics.org/song/abcdefghijk")
        self.assertEqual(result["submitter"], "Contributor")
        self.assertEqual(result["submitterUrl"], "https://unison.betterlyrics.org/curator/key-123")


class LyricsRankingTests(unittest.TestCase):
    def test_synced_video_match_ranks_above_metadata_candidate(self):
        track = {"duration": 240}
        exact = _lyrics_result(
            [{"time": 0.0, "text": "line"}], "Unison", "https://unison.example/song",
            quality=4, match="video", duration=240,
        )
        metadata = _lyrics_result(
            [{"time": 0.0, "text": "line"}], "LRCLIB", "https://lrclib.net/",
            quality=2, match="metadata", duration=240,
        )
        recording = _lyrics_result(
            [{"time": 0.0, "text": "line"}], "BiniLyrics", "https://lrc.red/s/USRC17607839",
            quality=3, match="isrc", duration=240,
        )
        self.assertGreater(_lyrics_rank(exact, track), _lyrics_rank(metadata, track))
        self.assertGreater(_lyrics_rank(recording, track), _lyrics_rank(metadata, track))
        self.assertTrue(_usable_lyrics(exact))
        self.assertFalse(_usable_lyrics(_lyrics_result(
            [{"time": None, "text": "plain"}], "Example", "https://example.com/", synced=False,
        )))

    def test_candidate_list_keeps_only_the_best_result_per_provider(self):
        weaker = _lyrics_result(
            [{"time": 0.0, "text": "line"}], "LRCLIB", "https://lrclib.net/",
            quality=2, duration=240,
        )
        stronger = dict(weaker, quality=4)
        other = _lyrics_result(
            [{"time": 0.0, "text": "line"}], "Unison", "https://unison.example/song",
            quality=4, match="video", duration=240,
        )
        candidates = _rank_unique_lyrics_candidates([weaker, stronger, other], {"duration": 240})
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0]["source"], "Unison")


if __name__ == "__main__":
    unittest.main()
