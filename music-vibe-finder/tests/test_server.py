import json
import math
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

import launch
import server


class SonarServerTests(unittest.TestCase):
    def test_build_fingerprint_tracks_frontend_and_matches_launcher(self):
        self.assertEqual(server.BUILD_ID_FILES, launch.BUILD_ID_FILES)
        self.assertEqual(server.SERVER_BUILD_ID, launch.EXPECTED_SERVER_BUILD)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for filename in server.BUILD_ID_FILES:
                (root / filename).write_text(filename, encoding="utf-8")
            original = server.calculate_build_id(root)
            self.assertEqual(original, launch.calculate_expected_server_build(root))
            (root / "app.js").write_text("changed frontend", encoding="utf-8")
            changed = server.calculate_build_id(root)
            self.assertNotEqual(original, changed)
            self.assertEqual(changed, launch.calculate_expected_server_build(root))

    def test_launcher_reuses_running_server_without_starting_a_duplicate(self):
        with patch.object(launch, "is_sonar_running", return_value=True), patch.object(launch, "open_page") as open_page:
            self.assertEqual(launch.main(), 0)
        open_page.assert_called_once_with(launch.FIRST_PORT)

    def test_launcher_does_not_reuse_a_stale_sonar_backend(self):
        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(self.payload).encode("utf-8")

        base = {"ok": True, "service": "sonar-local"}
        with patch.object(launch.urllib.request, "urlopen", return_value=FakeResponse({**base, "build": "old-build"})):
            self.assertFalse(launch.is_sonar_running(launch.FIRST_PORT))
        with patch.object(launch.urllib.request, "urlopen", return_value=FakeResponse({**base, "build": server.SERVER_BUILD_ID})):
            self.assertTrue(launch.is_sonar_running(launch.FIRST_PORT))

    def test_external_links_navigate_outside_preview_frame(self):
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        self.assertIn('styles.css?v=vibe-result-filters-v4', index)
        self.assertEqual(index.count('target="_top" rel="noreferrer"'), 7)
        self.assertIn('target="_top" rel="noreferrer"', app)
        self.assertNotIn('target="_blank"', index + app)
        self.assertIn("app.js?v=vibe-result-filters-v4", index)

    def test_deezer_radio_ui_is_explicitly_labeled_as_an_artist_level_fallback(self):
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        self.assertIn("Резервная подборка Deezer Radio", app)
        self.assertIn("радиостанция Deezer по исполнителю выбранной записи", app)
        self.assertIn("не является рекомендациями по выбранному треку", app)
        self.assertIn("Запасной трек из Deezer Radio", app)
        self.assertIn("'Deezer Radio'", app)
        self.assertIn("Источник: ${sources.join(' + ')}", app)

    def test_motion_styles_include_polished_feedback_and_reduced_motion_support(self):
        css = (Path(server.ROOT) / "styles.css").read_text(encoding="utf-8")
        for animation in (
            "sonar-card-arrive", "sonar-button-sheen", "sonar-selected-glow",
            "sonar-loading-sweep", "sonar-heart-pop", "vinyl-turn",
            "vinyl-reflection", "sonar-loader-orbit", "sonar-equalizer",
            "relationship-map-reveal", "relationship-node-reveal",
        ):
            with self.subTest(animation=animation):
                self.assertIn(f"@keyframes {animation}", css)
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="loading-spectrum"', index)
        self.assertIn("#onlineWorkbench {", css)
        self.assertIn("#onlineWorkbench .online-form:focus-within", css)
        self.assertIn("#onlineWorkbench .provider-actions", css)
        self.assertIn("#onlineWorkbench .relationship-map-field", css)
        self.assertIn("#onlineWorkbench .results-view-switch", css)
        self.assertIn("#onlineWorkbench .online-input-frame:focus-within", css)
        self.assertIn("#onlineWorkbench .title-only-retry", css)
        self.assertIn("@media (max-width: 980px)", css)
        self.assertIn("@media (max-width: 640px)", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("animation-duration: .01ms !important", css)
        self.assertIn("animation: vinyl-turn var(--vinyl-duration, 4s) linear infinite;", css)
        self.assertIn("animation-play-state: var(--vinyl-play-state, running)", css)
        self.assertIn("repeating-radial-gradient(circle at 50% 50%", css)
        self.assertEqual(index.count('class="art-disc"'), 1)
        self.assertIn("SONAR RECORDS", index)
        self.assertIn("STEREO · SIDE A", index)
        self.assertNotIn("turntable-", index + css)
        self.assertNotIn("tonearm", index + css)
        self.assertNotIn("art-wave", index + css)

    def test_vinyl_settings_offer_presets_and_local_image_upload(self):
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        css = (Path(server.ROOT) / "styles.css").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        for number in range(1, 22):
            style = f"photo-{number:02}"
            self.assertIn(f'data-vinyl-style="{style}"', index)
            self.assertIn(f'.art-disc[data-style="{style}"]', css)
        self.assertIn('data-vinyl-style="custom"', index)
        self.assertEqual(css.count('data:image/webp;base64,'), 21)
        self.assertIn('<span class="vinyl-brand">сонар<span>.</span></span>', index)
        self.assertIn('.vinyl-brand {', css)
        self.assertIn('id="vinylSpeed" type="range" min="0" max="78"', index)
        self.assertIn('sonar-vinyl-speed', app)
        self.assertIn('60 / rpm', app)
        self.assertIn("stopped ? 'paused' : 'running'", app)
        for item in ('vinylPause', 'vinylQuickPause', 'vinylDirection', 'vinylEffect', 'vinylFavorite', 'vinylFilter', 'vinylRandom', 'vinylRandomOnOpen', 'vinylBrandVisible', 'vinylBrandSize', 'vinylBrandPosition', 'vinylCropPreview', 'vinylCropZoom', 'vinylCropX', 'vinylCropY', 'vinylCropApply', 'vinylCropCancel'):
            self.assertIn(f'id="{item}"', index)
        self.assertIn('sonar-vinyl-favorites', app)
        self.assertIn('sonar-vinyl-random-open', app)
        self.assertIn('drawCrop(cropCanvas)', app)
        for name in ('vinylTabRecords', 'vinylTabMotion', 'vinylTabEffects', 'vinylTabBrand', 'vinylReset', 'vinylResetConfirm', 'vinylResetApply', 'vinylResetCancel'):
            self.assertIn(f'id="{name}"', index)
        self.assertIn("cropCanvas.addEventListener('pointermove'", app)
        self.assertIn('touch-action:none', css)
        self.assertIn('animation.currentTime = oldTime / oldDuration * duration * 1000', app)
        self.assertIn('@keyframes vinyl-light', css)
        for effect in ('hologram', 'stardust', 'gold', 'beam'):
            self.assertIn(f'value="{effect}"', index)
            self.assertIn(f'data-effect="{effect}"', css)
            self.assertIn(f"'{effect}'", app)
        self.assertIn('id="vinylImage"', index)
        self.assertIn('role="status" aria-live="polite"', index)
        self.assertIn('sonar-vinyl-image', app)
        self.assertIn('canvas.toDataURL', app)
        self.assertIn('5 * 1024 * 1024', app)
        self.assertIn('.art-disc[data-style="custom"]', css)

    def test_online_results_map_is_accessible_and_keeps_deezer_radio_separate(self):
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        for element_id in (
            'id="resultsViewToolbar"', 'id="resultsViewCards"', 'id="resultsViewMap"',
            'id="relationshipMap"', 'id="relationshipMapNodes"', 'id="relationshipMapDetail"',
        ):
            with self.subTest(element_id=element_id):
                self.assertIn(element_id, index)
        self.assertIn('aria-pressed="true"', index)
        self.assertIn("function renderRelationshipMap(data, results)", app)
        self.assertIn("ui.relationshipMapField.classList.toggle('is-radio', isRadio)", app)
        self.assertIn("Орбита Deezer Radio", app)
        self.assertIn("не является рекомендацией по сходству с выбранным треком", app)
        self.assertIn("расстояние не показывает меру сходства", app)

    def test_relationship_map_nodes_support_pointer_keyboard_reset_and_live_edges(self):
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        css = (Path(server.ROOT) / "styles.css").read_text(encoding="utf-8")
        for control in (
            'id="relationshipMapDragHint"', 'id="relationshipMapInteractionStatus"',
            'id="relationshipMapReset"', 'role="status" aria-live="polite"',
        ):
            with self.subTest(control=control):
                self.assertIn(control, index)
        self.assertIn("function setRelationshipMapNodePosition(index, x, y, mapBounds = null)", app)
        self.assertIn("function resetRelationshipMapLayout()", app)
        self.assertIn("function bindRelationshipMapNodeInteractions(data, results)", app)
        self.assertIn("ui.relationshipMapReset.addEventListener('click', resetRelationshipMapLayout)", app)
        self.assertIn("button.addEventListener('pointerdown'", app)
        self.assertIn("button.addEventListener('keydown'", app)
        self.assertIn("ArrowLeft: [-1, 0]", app)
        self.assertIn("state.relationshipMapPositions[index] = position", app)
        self.assertIn("edge.setAttribute('x2', (position.x * 10).toFixed(1))", app)
        self.assertIn("edge.setAttribute('y2', (position.y * 6).toFixed(1))", app)
        self.assertIn('data-map-edge="${index}"', app)
        self.assertIn("touch-action: none;", css)
        self.assertIn(".relationship-map-node.is-dragging", css)
        self.assertIn(".relationship-map-reset:focus-visible", css)
        self.assertIn("#onlineWorkbench .relationship-map-controls", css)
        self.assertIn("function rotateRelationshipMapBy(deltaAngle, mapBounds = null)", app)
        self.assertIn("function bindRelationshipMapRotation()", app)
        self.assertIn("function rotateRelationshipMapByStep(direction)", app)
        self.assertIn('id="relationshipMapRotateLeft"', index)
        self.assertIn('id="relationshipMapRotateRight"', index)
        self.assertIn("ui.relationshipMapRotateLeft.addEventListener('click', () => rotateRelationshipMapByStep(-1))", app)
        self.assertIn("ui.relationshipMapRotateRight.addEventListener('click', () => rotateRelationshipMapByStep(1))", app)
        self.assertIn("bindRelationshipMapRotation();", app)
        self.assertIn("ui.relationshipMapField.addEventListener('pointerdown'", app)
        self.assertIn("event.target.closest?.('[data-map-result], .relationship-map-rotate-controls')", app)
        self.assertIn("touch-action: pan-y;", css)
        self.assertIn(".relationship-map-field.is-rotating", css)
        self.assertIn(".relationship-map-rotate-controls", css)
        self.assertIn(".relationship-map-rotate:focus-visible", css)
        self.assertIn("↶/↷", index)
        self.assertIn("тяни пустое место мышью", index)
        self.assertIn("window.addEventListener('pointermove', onMove)", app)
        self.assertIn("window.addEventListener('pointerup', finish)", app)

    def test_online_search_inputs_are_clearable_and_offer_explicit_title_only_retry(self):
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        for control in (
            'data-search-clear="onlineTrack"', 'data-search-clear="onlineArtist"',
            'id="onlineTrackHint"', 'id="onlineArtistHint"',
        ):
            with self.subTest(control=control):
                self.assertIn(control, index)
        self.assertIn("function normalizeSearchText(value)", app)
        self.assertIn("data-search-title-only", app)
        self.assertIn("runOnlineSearch({ titleOnly: true })", app)
        self.assertIn("state.onlineQuery?.titleOnly", app)
        self.assertIn("setOnlineSearchBusy(true)", app)
        self.assertIn("ui.onlineTrack.readOnly = busy", app)

    def test_online_vibe_search_keeps_track_search_and_labels_approximation(self):
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        css = (Path(server.ROOT) / "styles.css").read_text(encoding="utf-8")
        self.assertIn('id="onlineSearchForm"', index)
        self.assertIn('id="onlineTrack" name="track" type="search" required', index)
        self.assertIn('id="onlineVibeForm" hidden', index)
        for control in (
            'id="onlineVibeEnergy" class="is-energy" type="range"', 'id="onlineVibeRhythm" class="is-rhythm" type="range"',
            'id="onlineVibeTimbre" class="is-timbre" type="range"', 'id="onlineVibeHarmony" class="is-harmony" type="range"',
        ):
            with self.subTest(control=control):
                self.assertIn(control, index)
        for direction in ("Спокойная", "Энергичная", "Медленный", "Быстрый", "Акустический", "Электронный", "Простая", "Сложная"):
            with self.subTest(direction=direction):
                self.assertIn(direction, index)
        self.assertIn("Подбор приблизительный", index)
        self.assertIn("жанровые чарты Deezer", index)
        self.assertIn("function setOnlineSearchMode(mode)", app)
        self.assertIn("ui.onlineSearchForm.hidden = vibeMode", app)
        self.assertIn("ui.onlineVibeForm.hidden = !vibeMode", app)
        self.assertIn("'/api/vibe-search/start' : '/api/vibe-search'", app)
        self.assertIn("function onlineVibeProfile()", app)
        self.assertIn("ui.onlineVibeSearchButton.disabled = busy", app)
        self.assertIn("приблизительное сопоставление с жанровыми чартами Deezer", app)
        self.assertIn("@media (max-width: 640px)", css)
        self.assertIn("#onlineWorkbench .online-vibe-grid", css)

    def test_vibe_profile_validation_requires_four_finite_values_from_zero_to_one_hundred(self):
        profile = {"energy": 0, "rhythm": 35, "timbre": 70, "harmony": 100}
        self.assertEqual(server.validate_vibe_profile(profile), profile)
        invalid_profiles = (
            None,
            [],
            {"energy": 50, "rhythm": 50, "timbre": 50},
            {"energy": True, "rhythm": 50, "timbre": 50, "harmony": 50},
            {"energy": "50", "rhythm": 50, "timbre": 50, "harmony": 50},
            {"energy": math.nan, "rhythm": 50, "timbre": 50, "harmony": 50},
            {"energy": math.inf, "rhythm": 50, "timbre": 50, "harmony": 50},
            {"energy": -1, "rhythm": 50, "timbre": 50, "harmony": 50},
            {"energy": 101, "rhythm": 50, "timbre": 50, "harmony": 50},
            {"energy": 10**500, "rhythm": 50, "timbre": 50, "harmony": 50},
        )
        for candidate in invalid_profiles:
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError):
                    server.validate_vibe_profile(candidate)

    def test_vibe_language_filters_only_recordings_linked_to_works_with_explicit_lyrics_language(self):
        first = {"title": "Song One", "artist": "Artist One", "duration_ms": 200000}
        second = {"title": "Song Two", "artist": "Artist Two", "duration_ms": 180000}
        unknown = {"title": "Unknown Song", "artist": "Artist Three", "duration_ms": 150000}
        ids = ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"]
        recordings = [
            {"id": ids[i], "title": item["title"], "length": item["duration_ms"], "artist-credit": [{"name": item["artist"]}]}
            for i, item in enumerate([first, second, unknown])
        ]
        works = [
            {"language": "eng", "relations": [{"type": "performance", "recording": {"id": ids[0]}}]},
            {"language": "rus", "relations": [{"type": "performance", "recording": {"id": ids[1]}}]},
            {"relations": [{"type": "performance", "recording": {"id": ids[2]}}]},
        ]
        with patch.object(server, "musicbrainz_recording_query", return_value=recordings), patch.object(server, "musicbrainz_work_query", return_value=works) as work_query:
            result = server.filter_vibe_tracks_by_language([first, second, unknown], "eng")
        self.assertEqual([item["title"] for item in result], ["Song One"])
        self.assertEqual(result[0]["lyric_language"], "eng")
        self.assertIn("lang:eng", work_query.call_args.args[0])
        works[0]["relations"][0]["attributes"] = ["instrumental"]
        with patch.object(server, "musicbrainz_recording_query", return_value=recordings), patch.object(server, "musicbrainz_work_query", return_value=works):
            self.assertEqual(server.filter_vibe_tracks_by_language([first], "eng"), [])
        recordings[0]["length"] = 100000
        with patch.object(server, "musicbrainz_recording_query", return_value=recordings), patch.object(server, "musicbrainz_work_query") as work_query:
            self.assertEqual(server.filter_vibe_tracks_by_language([first], "eng"), [])
            work_query.assert_not_called()

    def test_vibe_language_is_optional_validated_and_forwarded(self):
        self.assertEqual(server.validate_vibe_language({}), "")
        self.assertEqual(server.validate_vibe_language({"language": "rus"}), "rus")
        for value in (None, True, "xx", "eng OR *"):
            with self.assertRaises(ValueError):
                server.validate_vibe_language({"language": value})
        index = (Path(server.ROOT) / "index.html").read_text(encoding="utf-8")
        app = (Path(server.ROOT) / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="onlineVibeLanguage"', index)
        self.assertIn('language: ui.onlineVibeLanguage.value', app)
        self.assertIn('profile.language ? 15000 : 30000', app)
        self.assertIn('/api/vibe-search/status?id=', app)
        profile = {"energy": 50, "rhythm": 50, "timbre": 50, "harmony": 50, "language": "eng"}
        row = {"id": 123, "title": "Test", "artist": {"id": 7, "name": "Singer"}, "album": {"title": "Album"}, "duration": 120}
        with patch.object(server, "deezer_genre_chart", return_value=[row]), patch.object(server, "language_playlist_candidates", return_value=([], "")), patch.object(server, "filter_vibe_tracks_by_language", return_value=[]) as filtered:
            data = server.do_vibe_search(profile)
        self.assertEqual(filtered.call_args.args[1], "eng")
        self.assertEqual(data['results'], [])
        self.assertIn('MusicBrainz', data['message'])
        with patch.object(server, "deezer_genre_chart", return_value=[row]), patch.object(server, "filter_vibe_tracks_by_language", side_effect=server.ProviderError('failed')), patch.object(server, 'cached_language_candidates', return_value=([], '')):
            with self.assertRaisesRegex(server.ProviderError, 'сохранённых проверенных песен'):
                server.do_vibe_search(profile)
        profile['language'] = 'rus'
        with patch.object(server, "deezer_genre_chart", return_value=[row]), patch.object(server, "filter_vibe_tracks_by_language", side_effect=server.ProviderError('MusicBrainz unavailable')):
            cached = server.do_vibe_search(profile)
        self.assertTrue(cached['language_cache_fallback'])
        self.assertGreater(len(cached['results']), 0)
        self.assertTrue(all(row['lyric_language'] == 'rus' and row['language_work_mbid'] and row['language_recording_mbid'] for row in cached['results']))
        fallback = {"title": "Russian Song", "artist": "Artist", "duration_ms": 120000, "lyric_language": "rus"}
        profile['language'] = 'rus'
        with patch.object(server, "deezer_genre_chart", return_value=[row]), patch.object(server, "language_playlist_candidates", return_value=([fallback], 'Rock')), patch.object(server, "filter_vibe_tracks_by_language", side_effect=[[], [fallback]]):
            data = server.do_vibe_search(profile)
        self.assertTrue(data['language_playlist_fallback'])
        self.assertEqual(data['language_playlist_genre'], 'Rock')
        self.assertEqual(data['results'], [fallback])

    def test_vibe_genre_ranking_uses_all_four_target_dimensions(self):
        quiet_acoustic = {"energy": 10, "rhythm": 10, "timbre": 5, "harmony": 5}
        energetic_electronic = {"energy": 95, "rhythm": 95, "timbre": 95, "harmony": 95}
        acoustic_ranked = server.rank_vibe_genres(quiet_acoustic)
        electronic_ranked = server.rank_vibe_genres(energetic_electronic)
        self.assertEqual(len(acoustic_ranked), len(server.DEEZER_VIBE_GENRES))
        self.assertEqual(acoustic_ranked[0]["name"], "Folk")
        self.assertEqual(electronic_ranked[0]["name"], "Metal")
        self.assertGreater(acoustic_ranked[0]["fit"], acoustic_ranked[-1]["fit"])
        self.assertNotEqual([item["id"] for item in acoustic_ranked[:4]], [item["id"] for item in electronic_ranked[:4]])
        self.assertEqual(server.vibe_profile_summary(quiet_acoustic), "Энергия: спокойная · ритм: медленный · тембр: акустический · гармония: простая")

    def test_deezer_genre_chart_uses_public_chart_endpoint_and_caches(self):
        original_cache = dict(server._deezer_genre_chart_cache)
        server._deezer_genre_chart_cache.clear()
        rows = [{"id": 12345, "title": "Chart Song"}]
        try:
            with patch.object(server, "fetch_json", return_value={"data": rows}) as fetch:
                self.assertEqual(server.deezer_genre_chart(132), rows)
                self.assertEqual(server.deezer_genre_chart(132), rows)
            fetch.assert_called_once()
            self.assertIn("/chart/132/tracks?limit=50", fetch.call_args.args[0])
            self.assertEqual(fetch.call_args.kwargs["service"], "Deezer")
            with self.assertRaises(server.ProviderError):
                server.deezer_genre_chart(999999)
        finally:
            server._deezer_genre_chart_cache.clear()
            server._deezer_genre_chart_cache.update(original_cache)

    def test_vibe_search_combines_deduplicated_genre_chart_tracks_without_remasters(self):
        profile = {"energy": 10, "rhythm": 10, "timbre": 5, "harmony": 5}
        genres = server.rank_vibe_genres(profile)[:4]
        first = {
            "id": 9001, "title": "Chart Favorite", "position": 2,
            "artist": {"id": 81, "name": "Test Artist"},
            "album": {"title": "Studio Album", "cover_medium": "https://cdn.example/cover.jpg"},
            "duration": 200,
        }
        duplicate = {**first, "position": 4}
        remaster = {**first, "id": 9002, "title": "Unrequested Remastered Song"}
        extra = {
            "id": 9003, "title": "Another Chart Song", "position": 1,
            "artist": {"id": 82, "name": "Other Artist"}, "album": {"title": "Single"}, "duration": 180,
        }
        rows_by_id = {
            genres[0]["id"]: [first, remaster],
            genres[1]["id"]: [duplicate],
            genres[2]["id"]: [extra],
            genres[3]["id"]: [],
        }
        with patch.object(server, "deezer_genre_chart", side_effect=lambda genre_id: rows_by_id[genre_id]):
            result = server.do_vibe_search(profile)
        self.assertTrue(result["ok"])
        self.assertEqual(result["recommendation_mode"], "vibe_search")
        self.assertEqual(result["input"]["vibe_profile"], profile)
        self.assertIn("Энергия: спокойная", result["matched"]["artist"])
        self.assertEqual(result["providers"], ["Deezer genre charts"])
        self.assertEqual([item["title"] for item in result["results"]].count("Chart Favorite"), 1)
        titles = [item["title"] for item in result["results"]]
        self.assertNotIn("Unrequested Remastered Song", titles)
        favorite = next(item for item in result["results"] if item["title"] == "Chart Favorite")
        self.assertEqual(favorite["vibe_genres"], [genres[0]["name"], genres[1]["name"]])
        self.assertEqual(favorite["sources"], ["Deezer"])
        self.assertTrue(all("_profile_score" not in item for item in result["results"]))

    def test_saved_language_results_do_not_require_network_and_invalid_flag_is_rejected(self):
        profile = {"energy": 50, "rhythm": 73, "timbre": 50, "harmony": 100, "language": "rus", "use_saved": True}
        with patch.object(server, 'deezer_genre_chart', side_effect=AssertionError('unexpected network call')), patch.object(server, 'musicbrainz_recording_query', side_effect=AssertionError('unexpected network call')):
            data = server.do_vibe_search(profile)
        self.assertTrue(data['language_cache_fallback'])
        self.assertEqual(data['language_cache_reason'], 'requested')
        self.assertTrue(data['results'])
        self.assertTrue(all(row['lyric_language'] == 'rus' and row['language_work_mbid'] and row['language_recording_mbid'] for row in data['results']))
        self.assertGreater(len({row['artist'] for row in data['results']}), 2)
        with self.assertRaises(ValueError):
            server.do_vibe_search({**profile, 'use_saved': 'yes'})
        with self.assertRaises(ValueError):
            server.do_vibe_search({**profile, 'language': '', 'use_saved': True})
        index = (Path(server.ROOT) / 'index.html').read_text(encoding='utf-8')
        app = (Path(server.ROOT) / 'app.js').read_text(encoding='utf-8')
        for name in ('vibeResultGenre', 'vibeResultYear', 'vibeHideListened', 'vibeResetFilters', 'retryMusicBrainzError', 'retryMusicBrainzResult'):
            self.assertIn(f'id="{name}"', index)
        for token in ('LISTENED_STORAGE_KEY', 'filterVibeResults', 'language_work_mbid', 'data-vibe-action="saved"', 'language_checked_at'):
            self.assertIn(token, app)

    def test_vibe_language_job_runs_in_background_and_returns_result(self):
        entered, release = threading.Event(), threading.Event()
        profile = {"energy": 81, "rhythm": 70, "timbre": 36, "harmony": 100, "language": "rus"}
        result = {"ok": True, "results": [], "message": "Нет подтверждённых песен"}
        def search(payload):
            entered.set()
            release.wait(3)
            return result
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.SonarHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        headers = {"Content-Type": "application/json", "X-Sonar-Client": "sonar-ui-v1"}
        try:
            with patch.object(server, "do_vibe_search", side_effect=search):
                req = Request(base + '/api/vibe-search/start', data=json.dumps(profile).encode(), headers=headers, method='POST')
                with urlopen(req, timeout=2) as response:
                    self.assertEqual(response.status, 202)
                    job_id = json.load(response)['job_id']
                self.assertTrue(entered.wait(2))
                req = Request(base + '/api/vibe-search/status?id=' + job_id, headers=headers)
                with urlopen(req, timeout=2) as response:
                    self.assertEqual(json.load(response)['status'], 'pending')
                release.set()
                thread_deadline = __import__('time').monotonic() + 2
                while server.get_vibe_job(job_id)['status'] == 'pending' and __import__('time').monotonic() < thread_deadline:
                    __import__('time').sleep(.01)
                with urlopen(req, timeout=2) as response:
                    body = json.load(response)
                    self.assertEqual(body['status'], 'ready')
                    self.assertEqual(body['result'], result)
                blocked = Request(base + '/api/vibe-search/status?id=' + job_id, headers={'Sec-Fetch-Site': 'cross-site'})
                with self.assertRaises(HTTPError) as error:
                    urlopen(blocked, timeout=2)
                self.assertEqual(error.exception.code, 403)
        finally:
            release.set()
            httpd.shutdown()
            httpd.server_close()

    def test_vibe_search_timeout_error_is_specific_to_genre_charts(self):
        message = server.user_facing_provider_error(
            server.ProviderError("Deezer genre chart: Не удалось связаться с Deezer: timed out")
        )
        self.assertIn("Жанровые чарты Deezer", message)
        self.assertIn("по звучанию", message)

    def test_vibe_search_endpoint_accepts_profile_and_rejects_invalid_or_cross_site_posts(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.SonarHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{httpd.server_address[1]}/api/vibe-search"
        headers = {"Content-Type": "application/json", "X-Sonar-Client": "sonar-ui-v1"}
        try:
            payload = {"ok": True, "recommendation_mode": "vibe_search", "results": []}
            with patch.object(server, "do_vibe_search", return_value=payload) as search:
                request = Request(base_url, data=json.dumps({"energy": 50, "rhythm": 50, "timbre": 50, "harmony": 50}).encode(), headers=headers, method="POST")
                with urlopen(request, timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.loads(response.read()), payload)
            search.assert_called_once()

            invalid = Request(base_url, data=json.dumps({"energy": 50}).encode(), headers=headers, method="POST")
            with self.assertRaises(HTTPError) as error:
                urlopen(invalid, timeout=3)
            self.assertEqual(error.exception.code, 400)
            self.assertIn("ползунков", json.loads(error.exception.read())["error"])

            cross_site = Request(
                base_url, data=b"{}",
                headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"}, method="POST",
            )
            with self.assertRaises(HTTPError) as blocked:
                urlopen(cross_site, timeout=3)
            self.assertEqual(blocked.exception.code, 403)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

    def test_private_env_paths_are_blocked_case_insensitively(self):
        handler = SimpleNamespace()
        is_secret = server.SonarHandler._is_secret_file_path
        for path in ("/.env", "/%2eenv", "/.ENV", "/.env.local", "/a/../.Env.production", r"/a\\.ENVrc"):
            with self.subTest(path=path):
                self.assertTrue(is_secret(handler, path))
        self.assertFalse(is_secret(handler, "/.env.example"))
        self.assertFalse(is_secret(handler, "/index.html"))

    def test_cross_site_api_requests_are_flagged(self):
        check = server.SonarHandler._is_cross_site_api_request
        self.assertTrue(check(SimpleNamespace(headers={"Sec-Fetch-Site": "cross-site"})))
        self.assertFalse(check(SimpleNamespace(headers={"Sec-Fetch-Site": "same-site"})))
        self.assertFalse(check(SimpleNamespace(headers={"Sec-Fetch-Site": "same-origin"})))
        self.assertTrue(check(SimpleNamespace(headers={})))
        self.assertFalse(check(SimpleNamespace(headers={"Sec-Fetch-Site": "cross-site", "X-Sonar-Client": "sonar-ui-v1"})))
        self.assertFalse(check(SimpleNamespace(headers={"X-Sonar-Client": "sonar-ui-v1"})))

    def test_website_fallback_search_renders_safe_selectable_matches(self):
        payload = {
            "ok": True,
            "phase": "select",
            "providers": ["MusicBrainz"],
            "matches": [{
                "mbid": "11111111-2222-4333-8444-555555555555",
                "title": "<script>alert(1)</script>",
                "artist": "Unit Test Artist",
                "release": "Test Album",
                "sources": ["MusicBrainz"],
            }],
        }
        page = server.SonarHandler.render_search_fallback(
            SimpleNamespace(), "A <song>", "Unit Test Artist", payload=payload
        )
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("method=\"get\"", page)
        self.assertIn("recording_mbid", page)
        self.assertIn("Unit Test Artist", page)
        result_page = server.SonarHandler.render_search_fallback(
            SimpleNamespace(), "A Song", "An Artist",
            payload={"matched": {"title": "A Song", "artist": "An Artist"}, "results": [{"title": "New Song", "artist": "New Artist", "sources": ["ListenBrainz"]}]},
        )
        self.assertNotIn('action="/go"', result_page)
        self.assertNotIn('name="platform"', result_page)
        self.assertEqual(result_page.count('target="_top" rel="noreferrer"'), 6)
        for host in ("music.apple.com", "open.spotify.com", "music.youtube.com", "music.yandex.ru", "www.deezer.com", "soundcloud.com"):
            self.assertIn(f'href="https://{host}/', result_page)
        self.assertIn("New%20Song%20New%20Artist", result_page)

    def test_unrequested_version_labels_lower_seed_match_quality(self):
        recording = {"title": "Example Song", "score": 100, "artist-credit": [{"name": "Example Artist"}]}
        live = {**recording, "disambiguation": "live"}
        standard_score = server.match_quality(recording, "Example Song", "Example Artist")
        unrequested_live_score = server.match_quality(live, "Example Song", "Example Artist")
        requested_live_score = server.match_quality(live, "Example Song (Live)", "Example Artist")
        self.assertLess(unrequested_live_score, standard_score)
        self.assertGreater(requested_live_score, unrequested_live_score)

    def test_provider_mappers_validate_ids_and_extract_metadata(self):
        spotify = {
            "id": "ABCDEFGHIJKLMNOPQRSTUV",
            "name": "A Song",
            "artists": [{"name": "A Performer"}],
            "album": {"name": "An Album", "images": [{"url": "https://i.scdn.co/image/abc"}], "release_date": "2021-03-04"},
            "external_ids": {"isrc": "USABC2100001"},
        }
        yt = {
            "id": {"videoId": "AbCDef_1234"},
            "snippet": {"title": "A Song - Official Video", "channelTitle": "A Performer", "thumbnails": {"high": {"url": "https://i.ytimg.com/vi/AbCDef_1234/hqdefault.jpg"}}},
        }
        self.assertEqual(server.spotify_match_option(spotify)["isrc"], "USABC2100001")
        self.assertEqual(server.youtube_match_option(yt)["provider_url"], "https://www.youtube.com/watch?v=AbCDef_1234")
        self.assertIsNone(server.spotify_match_option({**spotify, "id": "bad"}))
        self.assertIsNone(server.youtube_match_option({**yt, "id": {"videoId": "short"}}))

    def test_deezer_mapper_extracts_and_validates_public_catalog_results(self):
        row = {
            "id": 3450748571, "title": "абсолютно похуй", "duration": 152, "isrc": "frx282433238",
            "artist": {"id": 12345, "name": "валюша"},
            "album": {"title": "абсолютно похуй", "cover_medium": "https://cdn-images.dzcdn.net/images/cover/example/250x250.jpg"},
        }
        option = server.deezer_match_option(row)
        self.assertEqual(option["deezer_id"], "3450748571")
        self.assertEqual(option["deezer_artist_id"], "12345")
        self.assertEqual(option["provider_url"], "https://www.deezer.com/track/3450748571")
        self.assertEqual(option["duration_ms"], 152000)
        self.assertEqual(option["isrc"], "FRX282433238")
        self.assertEqual(option["sources"], ["Deezer"])
        self.assertIsNone(server.deezer_match_option({**row, "id": "not-a-number"}))

    def test_deezer_artist_radio_uses_radio_not_artist_top(self):
        with patch.object(server, "fetch_json", return_value={"data": []}) as fetch:
            self.assertEqual(server.deezer_artist_radio("54321"), [])
        url = fetch.call_args.args[0]
        self.assertIn("/artist/54321/radio?", url)
        self.assertNotIn("/top", url)

    def test_deezer_radio_seed_resolution_uses_a_relevant_deezer_catalog_match(self):
        row = {
            "id": 555123,
            "title": "Radio Seed Song",
            "artist": {"id": 777, "name": "Radio Seed Artist"},
            "album": {"title": "Seed Album"},
            "duration": 210,
        }
        with patch.object(server, "deezer_search", return_value=[row]) as search:
            resolved = server._resolve_deezer_radio_seed(
                "Radio Seed Song", "Radio Seed Artist",
                {"title": "Radio Seed Song", "artist": "Radio Seed Artist"},
            )
        self.assertEqual(resolved, ("777", "555123", "Radio Seed Artist"))
        search.assert_called_once_with("Radio Seed Song", "Radio Seed Artist")

    def test_deezer_radio_fallback_is_labeled_excludes_seed_and_filters_unrequested_remasters(self):
        selected = {
            "title": "Seed Song",
            "artist": "Seed Artist",
            "deezer_id": "9900",
            "deezer_artist_id": "12345",
        }
        radio_rows = [
            {"id": 9900, "title": "Seed Song", "artist": {"id": 12345, "name": "Seed Artist"}, "album": {"title": "Seed Album"}},
            {"id": 9901, "title": "Radio Cut Remastered", "artist": {"id": 67890, "name": "Radio Artist"}, "album": {"title": "Radio Album"}},
            {"id": 9902, "title": "Album Cut", "artist": {"id": 67890, "name": "Another Artist"}, "album": {"title": "Album 2019 Remasteret"}},
            {"id": 9903, "title": "Clean Radio Track", "artist": {"id": 67890, "name": "Radio Artist"}, "album": {"title": "Single", "cover_medium": "https://cdn-images.dzcdn.net/images/cover/example/250x250.jpg"}},
            {"id": 9904, "title": "Clean Radio Track", "artist": {"id": 67890, "name": "Radio Artist"}, "album": {"title": "Another Single"}},
        ]
        with patch.object(server, "deezer_artist_radio", return_value=radio_rows) as radio:
            result = server.deezer_radio_fallback("Seed Song", "Seed Artist", selected)
        radio.assert_called_once_with("12345")
        self.assertEqual(result["recommendation_mode"], "deezer_radio")
        self.assertEqual(result["providers"], ["Deezer Radio"])
        self.assertEqual([item["title"] for item in result["results"]], ["Clean Radio Track"])
        self.assertEqual(result["results"][0]["sources"], ["Deezer Radio"])
        self.assertIsNone(result["results"][0]["similarity"])
        self.assertEqual(result["results"][0]["artwork_url"], radio_rows[3]["album"]["cover_medium"])
        self.assertEqual(result["matched"]["artist"], "Seed Artist")
        self.assertIn("резервный список Deezer Radio", result["message"])

    def test_selected_catalog_search_uses_deezer_radio_when_musicbrainz_is_unavailable(self):
        track, artist = "Offline Catalog Seed 2026", "Fallback Test Artist"
        selected = {
            "title": track,
            "artist": artist,
            "deezer_id": "88001",
            "deezer_artist_id": "88002",
        }
        radio_rows = [{
            "id": 88003,
            "title": "Radio Recommendation",
            "artist": {"id": 88004, "name": "Related Performer"},
            "album": {"title": "Radio Album"},
        }]
        failure = server.ProviderError("Не удалось связаться с MusicBrainz: timed out")
        with patch.object(server, "resolve_search_seeds", side_effect=failure) as musicbrainz, \
             patch.object(server, "deezer_artist_radio", return_value=radio_rows):
            result = server.do_selected_catalog_search(track, artist, selected)
        musicbrainz.assert_called_once_with(track, artist, timeout=8)
        self.assertEqual(result["recommendation_mode"], "deezer_radio")
        self.assertEqual([item["title"] for item in result["results"]], ["Radio Recommendation"])
        self.assertEqual(result["results"][0]["sources"], ["Deezer Radio"])
        self.assertEqual(result["providers"], ["Deezer Radio"])

    def test_deezer_provider_selection_falls_back_after_musicbrainz_timeout(self):
        track, artist, provider_id = "мы", "", "1099766252"
        option = {
            "title": "Мы",
            "artist": "Дайте танк (!)",
            "release": "На вырост",
            "deezer_id": provider_id,
            "deezer_artist_id": "12373790",
            "sources": ["Deezer"],
        }
        provider_cache_key = (server.normalize(track), server.normalize(artist), "deezer")
        timeout = server.ProviderError("Не удалось связаться с MusicBrainz: simulated timeout")
        radio_rows = [{
            "id": 778899,
            "title": "Radio Track",
            "artist": {"id": 12373790, "name": "Дайте танк (!)"},
            "album": {"title": "Radio Album"},
        }]
        with patch.dict(server._provider_match_cache, {provider_cache_key: (server.time.time(), {provider_id: option})}), \
             patch.dict(server._match_cache, {}, clear=True), \
             patch.object(server, "resolve_search_seeds", side_effect=timeout) as musicbrainz, \
             patch.object(server, "deezer_artist_radio", return_value=radio_rows) as radio:
            result = server.do_provider_selection(track, artist, "deezer", provider_id)
        musicbrainz.assert_called_once_with("Мы", "Дайте танк (!)", timeout=8)
        radio.assert_called_once_with("12373790")
        self.assertEqual(result["recommendation_mode"], "deezer_radio")
        self.assertEqual(result["providers"], ["Deezer Radio"])
        self.assertEqual(result["results"][0]["sources"], ["Deezer Radio"])

    def test_selected_catalog_search_uses_deezer_radio_when_listenbrainz_returns_no_recommendations(self):
        track, artist = "Empty Listener History Seed 2026", "No History Artist"
        mbid = "44444444-5555-4666-8777-888888888888"
        seed = {
            "id": mbid,
            "title": track,
            "length": 205000,
            "artist-credit": [{"name": artist}],
            "releases": [],
        }
        selected = {
            "title": track,
            "artist": artist,
            "deezer_id": "88101",
            "deezer_artist_id": "88102",
        }
        radio_rows = [{
            "id": 88103,
            "title": "A Radio Track",
            "artist": {"id": 88104, "name": "Radio Performer"},
            "album": {"title": "Radio Release"},
        }]
        with patch.object(server, "resolve_search_seeds", return_value=[seed]), \
             patch.object(server, "similar_recordings", return_value=[]) as listenbrainz, \
             patch.object(server, "deezer_artist_radio", return_value=radio_rows) as radio:
            result = server.do_selected_catalog_search(track, artist, selected)
        listenbrainz.assert_called_once()
        radio.assert_called_once_with("88102")
        self.assertEqual(result["recommendation_mode"], "deezer_radio")
        self.assertEqual(result["providers"], ["Deezer Radio"])
        self.assertTrue(all(item["sources"] == ["Deezer Radio"] for item in result["results"]))
        self.assertNotIn("ListenBrainz", result["providers"])

    def test_selected_recording_search_uses_deezer_radio_when_listenbrainz_fails(self):
        mbid = "99999999-8888-4777-8666-555555555555"
        expected = {"ok": True, "recommendation_mode": "deezer_radio", "results": []}
        with patch.object(server, "do_search", side_effect=server.ProviderError("ListenBrainz unavailable")) as search, \
             patch.object(server, "deezer_radio_fallback", return_value=expected) as radio:
            result = server.do_selected_recording_search("Selected Track", "Selected Artist", mbid)
        self.assertEqual(result, expected)
        search.assert_called_once_with("Selected Track", "Selected Artist", mbid, resolved_seeds=None)
        radio.assert_called_once_with(
            "Selected Track", "Selected Artist",
            {"mbid": mbid, "title": "Selected Track", "artist": "Selected Artist"},
        )

    def test_selected_recording_fallback_uses_cached_musicbrainz_title_and_artist(self):
        query = "Loose User Query 2026"
        mbid = "aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb"
        seed = {
            "id": mbid,
            "title": "Exact Selected Recording",
            "artist-credit": [{"name": "Actual Recording Artist"}],
            "releases": [{"id": "cccccccc-1111-4222-8333-dddddddddddd", "title": "Selected Release"}],
        }
        cache_key = (server.normalize(query), server.normalize(""))
        expected = {"ok": True, "recommendation_mode": "deezer_radio", "results": []}
        with patch.dict(server._match_cache, {cache_key: (server.time.time(), [seed])}), \
             patch.object(server, "do_search", side_effect=server.ProviderError("ListenBrainz unavailable")) as search, \
             patch.object(server, "deezer_radio_fallback", return_value=expected) as radio:
            result = server.do_selected_recording_search(query, "", mbid)
        self.assertEqual(result, expected)
        search.assert_called_once_with(query, "", mbid, resolved_seeds=[seed])
        selected = radio.call_args.args[2]
        self.assertEqual(selected["title"], "Exact Selected Recording")
        self.assertEqual(selected["artist"], "Actual Recording Artist")
        self.assertEqual(selected["release"], "Selected Release")

    def test_optional_provider_search_merge_and_selection_bridge(self):
        track = "Sonar Unit Test Cross Source"
        seed = {
            "id": "11111111-2222-4333-8444-555555555555",
            "title": track,
            "artist-credit": [{"name": "Unit Test Artist", "artist": {"id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}, "joinphrase": ""}],
            "releases": [],
            "score": 100,
        }
        apple = [{"trackId": 123456789, "trackName": track, "artistName": "Unit Test Artist", "collectionName": "Test Album"}]
        spotify = [{
            "id": "ABCDEFGHIJKLMNOPQRSTUV", "name": f"{track} (Spotify Version)", "artists": [{"name": "Spotify Artist"}],
            "album": {"name": "Spotify Album", "images": [], "release_date": "2024-01-01"},
            "external_ids": {}, "external_urls": {"spotify": "https://open.spotify.com/track/ABCDEFGHIJKLMNOPQRSTUV"},
        }]
        youtube = [{"id": {"videoId": "AbCDef_1234"}, "snippet": {"title": f"{track} - Official Audio", "channelTitle": "Video Channel"}}]
        deezer = [{"id": 987654321, "title": track, "artist": {"name": "Unit Test Artist"}, "album": {"title": "Test Album"}, "duration": 200}]
        with patch.object(server, "SPOTIFY_CLIENT_ID", "test-id"), patch.object(server, "SPOTIFY_CLIENT_SECRET", "test-secret"), patch.object(server, "YOUTUBE_API_KEY", "test-key"), \
             patch.object(server, "itunes_search", return_value=apple), patch.object(server, "deezer_search", return_value=deezer), patch.object(server, "spotify_search", return_value=spotify), \
             patch.object(server, "youtube_search", return_value=youtube), patch.object(server, "resolve_search_seeds", return_value=[seed]):
            result = server.do_match_search(track, "")
            self.assertEqual(result["unconfigured_sources"], [])
            self.assertTrue({"Apple Music", "Deezer", "Spotify", "YouTube", "MusicBrainz"}.issubset(result["providers"]))
            self.assertTrue(any({"Apple Music", "MusicBrainz", "Deezer"}.issubset(set(item["sources"])) for item in result["matches"]))
            self.assertTrue(any(item.get("spotify_id") == spotify[0]["id"] for item in result["matches"]))
            self.assertTrue(any(item.get("youtube_id") == "AbCDef_1234" for item in result["matches"]))
            self.assertTrue(any(item.get("deezer_id") == "987654321" for item in result["matches"]))
            with patch.object(server, "do_search", side_effect=lambda title, artist, mbid, **kwargs: {"ok": True, "matched": {"mbid": mbid, "title": title, "artist": artist}, "results": [{"title": "Neighbor", "artist": "Neighbor Artist", "sources": ["ListenBrainz"]}]}):
                selected = server.do_provider_selection(track, "", "spotify", spotify[0]["id"])
                self.assertEqual(selected["matched"]["mbid"], seed["id"])
                selected_deezer = server.do_provider_selection(track, "", "deezer", "987654321")
                self.assertEqual(selected_deezer["matched"]["mbid"], seed["id"])

    def test_match_search_filters_unrelated_hits_and_uses_deezer_catalog(self):
        track = "абсолютно похуй"
        apple_rows = [
            {"trackId": 10, "trackName": "Бриллиантовый огонь (feat. Иракли)", "artistName": "Samoel"},
            {"trackId": 11, "trackName": "Перепутье дорог", "artistName": "Zakovan"},
        ]
        deezer_rows = [
            {"id": 3450748571, "title": "абсолютно похуй", "artist": {"name": "валюша"}, "album": {"title": "абсолютно похуй"}, "duration": 152, "isrc": "FRX282433238"},
            {"id": 3450749001, "title": "абсолютно похуй (Sped up)", "artist": {"name": "валюша"}, "album": {"title": "абсолютно похуй (Sped up)"}, "duration": 129},
            {"id": 3602106532, "title": "офисный панк", "artist": {"name": "пожалуйста‚ хватит"}, "album": {"title": "абсолютно похуй"}, "duration": 47},
            {"id": 1491541652, "title": "АБСОЛЮТНО ПОХУЙ (Prod. by CashMoneyAp)", "artist": {"name": "YVNG DYXRD"}, "album": {"title": "ICE COLD TAPE"}, "duration": 201},
            {"id": 4015284051, "title": "так похуй (абсолютно)", "artist": {"name": "нэнси холод"}, "album": {"title": "Single"}, "duration": 180},
            {"id": 4015284052, "title": "абсолютно похуй (Remasteret)", "artist": {"name": "валюша"}, "album": {"title": "Single"}, "duration": 152},
        ]
        with patch.object(server, "itunes_search", return_value=apple_rows), \
             patch.object(server, "deezer_search", return_value=deezer_rows), \
             patch.object(server, "resolve_search_seeds", return_value=[]):
            result = server.do_match_search(track, "")
        titles = [item["title"] for item in result["matches"]]
        self.assertEqual(titles, ["абсолютно похуй", "абсолютно похуй (Sped up)", "АБСОЛЮТНО ПОХУЙ (Prod. by CashMoneyAp)"])
        self.assertTrue(all(item["sources"] == ["Deezer"] for item in result["matches"]))
        self.assertIn("Deezer", result["providers"])

    def test_unrequested_remasteret_versions_are_filtered_but_explicit_requests_work(self):
        base = {"title": "Blue Monday", "artist": "New Order"}
        remasteret = {"title": "Blue Monday (2011 Remasteret)", "artist": "New Order"}
        remastered_release = {"title": "Blue Monday", "artist": "New Order", "release": "Blue Monday Remastered Edition"}
        self.assertGreaterEqual(server.match_option_relevance("Blue Monday", "New Order", base), 0.70)
        self.assertEqual(server.match_option_relevance("Blue Monday", "New Order", remasteret), 0.0)
        self.assertEqual(server.match_option_relevance("Blue Monday", "New Order", remastered_release), 0.0)
        self.assertGreaterEqual(server.match_option_relevance("Blue Monday Remasteret", "New Order", remasteret), 0.70)

    def test_match_search_returns_clear_empty_state_instead_of_unrelated_songs(self):
        apple_rows = [{"trackId": 10, "trackName": "Бриллиантовый огонь", "artistName": "Samoel"}]
        deezer_rows = [{"id": 12, "title": "Перепутье дорог", "artist": {"name": "Zakovan"}, "album": {"title": "абсолютно похуй"}}]
        no_musicbrainz = server.ProviderError("Не нашёл эту комбинацию в MusicBrainz.")
        with patch.object(server, "itunes_search", return_value=apple_rows), \
             patch.object(server, "deezer_search", return_value=deezer_rows), \
             patch.object(server, "resolve_search_seeds", side_effect=no_musicbrainz):
            result = server.do_match_search("абсолютно похуй", "")
        self.assertEqual(result["matches"], [])
        self.assertIn("случайные треки", result["message"])

    def test_listenbrainz_recommendation_request_is_bounded(self):
        seeds = [{"id": f"seed-{index}"} for index in range(10)]
        with patch.object(server, "fetch_json", return_value=[]) as fetch:
            self.assertEqual(server.similar_recordings(seeds), [])
        url = fetch.call_args.args[0]
        self.assertEqual(url.count("recording_mbids="), 5)
        self.assertEqual(fetch.call_args.kwargs["timeout"], 8)
        self.assertEqual(fetch.call_args.kwargs["max_attempts"], 1)

    def test_musicbrainz_catalog_lookup_uses_a_short_single_attempt_deadline(self):
        with (
            patch.object(server, "_last_musicbrainz_request", 0),
            patch.object(server, "fetch_json", return_value={"recordings": []}) as fetch,
        ):
            self.assertEqual(server.musicbrainz_recording_query('recording:"Quick Song"', 10), [])
        self.assertEqual(fetch.call_args.kwargs["timeout"], 5)
        self.assertEqual(fetch.call_args.kwargs["max_attempts"], 1)

    def test_recommendation_seeds_favor_duration_matched_editions(self):
        mbid = "11111111-2222-4333-8444-555555555555"
        artist_credit = [{"name": "Seed Artist", "artist": {"id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}}]
        main = {"id": mbid, "title": "Seed Song", "length": 213000, "artist-credit": artist_credit, "releases": []}
        near = {"id": "near-id", "title": "Seed Song", "length": 214000, "artist-credit": artist_credit, "releases": []}
        extended = {"id": "extended-id", "title": "Seed Song", "length": 350000, "artist-credit": artist_credit, "releases": []}
        captured = {}
        def get_neighbors(seeds):
            captured["ids"] = [seed["id"] for seed in seeds]
            return []
        with patch.object(server, "resolve_search_seeds", return_value=[main, extended, near]), \
             patch.object(server, "similar_recordings", side_effect=get_neighbors):
            server.do_search("Seed Song", "Seed Artist", mbid)
        self.assertEqual(captured["ids"], [mbid, "near-id"])

    def test_catalog_selection_uses_duration_to_prefer_matching_recording(self):
        live = {"id": "live-id", "title": "Example Song", "disambiguation": "live", "length": 245000, "artist-credit": [{"name": "Example Artist"}]}
        studio = {"id": "studio-id", "title": "Example Song", "length": 212000, "artist-credit": [{"name": "Example Artist"}]}
        def resolve(title, artist, **kwargs):
            if "Remaster" in title:
                raise server.ProviderError("Не нашёл эту комбинацию в MusicBrainz.")
            return [live, studio]
        with patch.object(server, "resolve_search_seeds", side_effect=resolve), \
             patch.object(server, "do_search", side_effect=lambda title, artist, mbid, **kwargs: {"selected": mbid}) as do_search:
            result = server.do_selected_catalog_search(
                "Example Song", "Example Artist",
                {"title": "Example Song (2022 Remaster)", "artist": "Example Artist", "duration_ms": 213000},
            )
        self.assertEqual(result["selected"], "studio-id")
        self.assertEqual(do_search.call_args.kwargs["resolved_seeds"], [live, studio])

    def test_isrc_seed_lookup_skips_a_second_musicbrainz_search(self):
        mbid = "22222222-3333-4444-8555-666666666666"
        seed = {
            "id": mbid,
            "title": "Seed Song",
            "length": 213000,
            "artist-credit": [{"name": "Seed Artist"}],
            "releases": [],
        }
        direct_result = {"title": "Recommended Song", "artist": "Recommended Artist", "sources": ["ListenBrainz"]}
        with (
            patch.object(server, "musicbrainz_recording_query", return_value=[seed]) as query,
            patch.object(server, "resolve_search_seeds", side_effect=AssertionError("ISRC result should be reused")),
            patch.object(server, "do_search", return_value={"matched": {"mbid": mbid}, "results": [direct_result]}) as search,
        ):
            result = server.do_selected_catalog_search(
                "Seed Song", "Seed Artist",
                {"title": "Seed Song", "artist": "Seed Artist", "isrc": "USRC17607839"},
            )
        query.assert_called_once_with("isrc:USRC17607839", 10, timeout=8)
        self.assertEqual(result["matched"]["mbid"], mbid)
        passed_seeds = search.call_args.kwargs["resolved_seeds"]
        self.assertEqual(len(passed_seeds), 1)
        self.assertEqual(passed_seeds[0]["id"], mbid)

    def test_musicbrainz_timeout_is_reported_without_raw_urlopen_error(self):
        error = server.ProviderError("Не удалось связаться с MusicBrainz: <urlopen error ssl.c:1064: The handshake operation timed out>")
        with patch.object(server, "resolve_search_seeds", side_effect=error), \
             patch.object(server, "deezer_radio_fallback", side_effect=server.ProviderError("Deezer Radio unavailable")):
            with self.assertRaises(server.ProviderError) as raised:
                server.do_selected_catalog_search(
                    "Uncached song", "Uncached artist",
                    {"title": "Uncached song", "artist": "Uncached artist"},
                )
        self.assertIn("MusicBrainz не ответил вовремя", str(raised.exception))
        self.assertNotIn("urlopen", str(raised.exception))

    def test_provider_selection_reuses_cached_musicbrainz_seeds(self):
        mbid = "33333333-4444-4555-8666-777777777777"
        seed = {
            "id": mbid,
            "title": "Selected Song",
            "length": 210000,
            "artist-credit": [{"name": "Selected Artist"}],
            "releases": [],
        }
        cache_key = (server.normalize("Original query"), server.normalize("Original artist"))
        neighbor = {
            "recording_mbid": "cached-neighbor-mbid",
            "reference_mbid": mbid,
            "score": 50,
            "recording_name": "Cached Neighbor",
            "artist_credit_name": "Neighbor Artist",
        }
        with (
            patch.dict(server._match_cache, {cache_key: (server.time.time(), [seed])}),
            patch.object(server, "resolve_search_seeds", side_effect=AssertionError("cached MusicBrainz results should be reused")),
            patch.object(server, "similar_recordings", return_value=[neighbor]),
        ):
            result = server.do_selected_catalog_search(
                "Original query", "Original artist",
                {"title": "Selected Song", "artist": "Selected Artist"},
            )
        self.assertEqual(result["matched"]["mbid"], mbid)
        self.assertEqual(result["results"][0]["title"], "Cached Neighbor")

    def test_precise_search_uses_track_neighbors_without_artist_fallback(self):
        mbid = "11111111-2222-4333-8444-555555555555"
        seed = {
            "id": mbid,
            "title": "Precise Seed",
            "artist-credit": [{"name": "Seed Artist", "artist": {"id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}}],
            "releases": [],
        }
        neighbors = [{
            "recording_mbid": "neighbor-mbid",
            "reference_mbid": mbid,
            "score": 50,
            "recording_name": "Direct Neighbor",
            "artist_credit_name": "Neighbor Artist",
        }]
        with patch.object(server, "resolve_search_seeds", return_value=[seed]), \
             patch.object(server, "similar_recordings", return_value=neighbors), \
             patch.object(server, "similar_artists", side_effect=AssertionError("broad artist fallback should not run")) as artist_search:
            result = server.do_search("Precise Seed", "Seed Artist", mbid)
        self.assertEqual([item["title"] for item in result["results"]], ["Direct Neighbor"])
        self.assertEqual(result["recommendation_mode"], "track")
        artist_search.assert_not_called()

    def test_very_short_title_without_artist_skips_slow_musicbrainz_query(self):
        with (
            patch.object(server, "itunes_search", return_value=[]) as apple,
            patch.object(server, "deezer_search", return_value=[]) as deezer,
            patch.object(server, "resolve_search_seeds", side_effect=AssertionError("ambiguous one-word query should not call MusicBrainz")),
        ):
            result = server.do_match_search("мы", "")
        apple.assert_called_once()
        deezer.assert_called_once()
        self.assertEqual(result["matches"], [])
        self.assertNotIn("MusicBrainz", result["providers"])

    def test_short_title_without_artist_is_flagged_as_ambiguous(self):
        apple = [{"trackId": 123456789, "trackName": "XXL", "artistName": "Example Artist", "collectionName": "Example Album"}]
        with patch.object(server, "itunes_search", return_value=apple), patch.object(server, "deezer_search", return_value=[]), patch.object(server, "resolve_search_seeds", return_value=[]):
            ambiguous = server.do_match_search("XXL", "")
            specific = server.do_match_search("XXL", "Example Artist")
        self.assertIn("короткое", ambiguous["query_warning"])
        self.assertEqual(specific["query_warning"], "")

    def test_platform_redirect_resolves_direct_track_or_safe_search(self):
        direct = "https://music.apple.com/us/album/direct-song/123456?i=456"
        apple_row = {"trackName": "Direct Song", "artistName": "Direct Artist", "trackViewUrl": direct}
        with patch.object(server, "itunes_search", return_value=[apple_row]):
            self.assertEqual(server.resolve_listen_url("apple", "Direct Song", "Direct Artist"), direct)
        with patch.object(server, "SPOTIFY_CLIENT_ID", ""), patch.object(server, "SPOTIFY_CLIENT_SECRET", ""):
            fallback = server.resolve_listen_url("spotify", "Fallback Song", "Example Artist")
        self.assertEqual(fallback, "https://open.spotify.com/search/Fallback%20Song%20Example%20Artist")
        deezer_row = {"id": 123456, "title": "Direct Deezer Song", "artist": {"name": "Direct Artist"}, "album": {"title": "Album"}}
        with patch.object(server, "deezer_search", return_value=[deezer_row]):
            self.assertEqual(server.resolve_listen_url("deezer", "Direct Deezer Song", "Direct Artist"), "https://www.deezer.com/track/123456")
        with self.assertRaises(server.ProviderError):
            server.resolve_listen_url("attacker", "Song", "Artist")
        self.assertFalse(server._trusted_listen_url("apple", "https://evil.example/redirect"))
        self.assertTrue(server._trusted_listen_url("deezer", "https://www.deezer.com/track/123456"))
        self.assertFalse(server._trusted_listen_url("deezer", "https://evil.example/track/123456"))

    def test_listenbrainz_diagnostic_does_not_depend_on_musicbrainz(self):
        with patch.object(server, 'musicbrainz_recording_query', side_effect=AssertionError('MusicBrainz must not be called')), patch.object(server, 'similar_recordings', return_value=[]) as call:
            self.assertIn('ListenBrainz отвечает', server._check_listenbrainz())
            self.assertEqual(call.call_args.args[0][0]['id'], '719cdb35-4c99-4276-91ae-ffda1defeb87')

    def test_api_diagnostics_use_lightweight_provider_checks(self):
        with patch.object(server, "spotify_search", return_value=[{}, {}]) as spotify_search:
            self.assertIn("2", server._check_spotify_api())
        spotify_search.assert_called_once_with("Never Gonna Give You Up", "Rick Astley")
        with patch.object(server, "deezer_search", return_value=[{}, {}]) as deezer_search:
            self.assertIn("2", server._check_deezer_api())
        deezer_search.assert_called_once_with("Never Gonna Give You Up", "Rick Astley")
        with patch.object(server, "YOUTUBE_API_KEY", "dummy-youtube-key"), patch.object(server, "fetch_json", return_value={"items": []}) as fetch:
            message = server._check_youtube_api_key()
        self.assertIn("отвечает", message)
        url, = fetch.call_args.args[:1]
        self.assertIn("videos", url)
        self.assertNotIn("search?", url)

    def test_status_reports_missing_keys_and_never_returns_credentials(self):
        with patch.object(server, "SPOTIFY_CLIENT_ID", ""), patch.object(server, "SPOTIFY_CLIENT_SECRET", ""), patch.object(server, "YOUTUBE_API_KEY", ""), \
             patch.object(server, "itunes_search", return_value=[]), patch.object(server, "_check_musicbrainz", return_value="MusicBrainz OK"), \
             patch.object(server, "_check_listenbrainz", return_value="ListenBrainz OK"), patch.object(server, "_check_deezer_api", return_value="Deezer OK"), \
             patch.object(server, "_check_spotify_api", side_effect=AssertionError("unexpected Spotify call")), \
             patch.object(server, "_check_youtube_api_key", side_effect=AssertionError("unexpected YouTube call")):
            result = server.do_api_status()
        by_name = {item["name"]: item for item in result["sources"]}
        self.assertEqual([item["name"] for item in result["sources"]], ["Apple Music", "MusicBrainz", "ListenBrainz", "Deezer", "Spotify", "YouTube"])
        self.assertEqual(by_name["Deezer"]["status"], "ok")
        self.assertEqual(by_name["Spotify"]["status"], "unconfigured")
        self.assertEqual(by_name["YouTube"]["status"], "unconfigured")

        with patch.object(server, "SPOTIFY_CLIENT_ID", "private-client"), patch.object(server, "SPOTIFY_CLIENT_SECRET", "private-secret"), patch.object(server, "YOUTUBE_API_KEY", "private-key"), \
             patch.object(server, "itunes_search", return_value=[]), patch.object(server, "_check_musicbrainz", return_value="MusicBrainz OK"), \
             patch.object(server, "_check_listenbrainz", return_value="ListenBrainz OK"), patch.object(server, "_check_deezer_api", return_value="Deezer OK"), \
             patch.object(server, "_check_spotify_api", return_value="Spotify Search OK"), \
             patch.object(server, "_check_youtube_api_key", side_effect=server.ProviderError("Rejected private-key")):
            configured = server.do_api_status()
        serialized = json.dumps(configured, ensure_ascii=False)
        for secret in ("private-client", "private-secret", "private-key"):
            self.assertNotIn(secret, serialized)
        by_name = {item["name"]: item for item in configured["sources"]}
        self.assertEqual(by_name["Spotify"]["status"], "ok")
        self.assertEqual(by_name["YouTube"]["status"], "error")
        with patch.object(server, "SPOTIFY_CLIENT_ID", "private-client"), patch.object(server, "SPOTIFY_CLIENT_SECRET", "private-secret"):
            failure = server._api_status_entry("Spotify", lambda: (_ for _ in ()).throw(server.ProviderError("Rejected private-client private-secret")))
        self.assertNotIn("private-client", failure["message"])
        self.assertNotIn("private-secret", failure["message"])
        self.assertEqual(failure["status"], "error")

    def test_recommendations_prioritize_consensus_and_filter_noise(self):
        seeds = [
            {"id": "seed-a", "title": "Origin", "artist-credit": [{"name": "Seed Artist"}]},
            {"id": "seed-b", "title": "Origin", "artist-credit": [{"name": "Seed Artist"}]},
        ]
        rows = [
            {"recording_mbid": "echo-main", "reference_mbid": "seed-a", "score": 90, "recording_name": "Echo", "artist_credit_name": "Artist A"},
            {"recording_mbid": "echo-remaster", "reference_mbid": "seed-a", "score": 85, "recording_name": "Echo", "artist_credit_name": "Artist A"},
            {"recording_mbid": "echo-remaster", "reference_mbid": "seed-b", "score": 80, "recording_name": "Echo", "artist_credit_name": "Artist A"},
            {"recording_mbid": "solo", "reference_mbid": "seed-a", "score": 85, "recording_name": "One-off", "artist_credit_name": "Artist B"},
            {"recording_mbid": "seed-copy", "reference_mbid": "seed-a", "score": 100, "recording_name": "Origin", "artist_credit_name": "Seed Artist"},
            {"recording_mbid": "weak", "reference_mbid": "seed-a", "score": 1, "recording_name": "Weak noise", "artist_credit_name": "Artist C"},
        ]
        result = server.build_recommendations(rows, seeds)
        self.assertEqual(result[0]["title"], "Echo")
        self.assertEqual(result[0]["source_count"], 2)
        self.assertEqual(sum(item["title"] == "Echo" for item in result), 1)
        self.assertNotIn("Origin", [item["title"] for item in result])
        self.assertNotIn("Weak noise", [item["title"] for item in result])

    def test_direct_recommendations_filter_unrequested_remaster_labels(self):
        seeds = [{"id": "remaster-filter-seed", "title": "Seed Song"}]
        rows = [
            {"recording_mbid": "plain", "reference_mbid": "remaster-filter-seed", "score": 60, "recording_name": "Regular Recommendation", "artist_credit_name": "Regular Artist", "release_name": "Standard Album"},
            {"recording_mbid": "title-remaster", "reference_mbid": "remaster-filter-seed", "score": 60, "recording_name": "Unrequested Remastered Song", "artist_credit_name": "Remaster Artist", "release_name": "Single"},
            {"recording_mbid": "release-remaster", "reference_mbid": "remaster-filter-seed", "score": 60, "recording_name": "Album Cut", "artist_credit_name": "Album Artist", "release_name": "Album 2015 Remasteret"},
        ]
        ordinary = server.build_recommendations(rows, seeds)
        requested = server.build_recommendations(rows, seeds, requested_track="Seed Remaster")
        self.assertEqual([item["title"] for item in ordinary], ["Regular Recommendation"])
        self.assertEqual({item["title"] for item in requested}, {
            "Regular Recommendation", "Unrequested Remastered Song", "Album Cut",
        })

    def test_recommendations_report_their_source(self):
        direct = server.build_recommendations(
            [{"recording_mbid": "recommendation", "reference_mbid": "seed", "score": 50, "recording_name": "Song", "artist_credit_name": "Artist"}],
            [{"id": "seed"}],
        )
        self.assertEqual(direct[0]["sources"], ["ListenBrainz"])
        artist_row = [{"artist_mbid": "related-artist", "name": "Related Artist", "score": 0.8}]
        recording = {"id": "related-recording", "title": "Related Track", "artist-credit": [{"name": "Related Artist", "artist": {"id": "related-artist"}}]}
        with patch.object(server, "musicbrainz_recordings_for_artist", return_value=[recording]):
            fallback = server.build_artist_recommendations(artist_row, ["seed-artist"], {"seed-recording"})
        self.assertEqual(fallback[0]["sources"], ["MusicBrainz"])


if __name__ == "__main__":
    unittest.main()
