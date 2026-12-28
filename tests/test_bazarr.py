import httpx

from app.bazarr.client import BazarrClient
from app.plugins.base import ToolPermission
from app.plugins.builtin.bazarr import BazarrSearchWantedSubtitlesTool, BazarrWantedEpisodesTool, BazarrWantedMoviesTool
from tests.real_services import Bazarr


def _mock_client(handler) -> BazarrClient:
    return BazarrClient(base_url="http://bazarr.local:6767", api_key="test-key", transport=httpx.MockTransport(handler))


def test_wanted_movies_maps_rows_and_sends_api_key_header() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/movies/wanted"
        assert request.headers["x-api-key"] == "test-key"
        return httpx.Response(200, json={"data": [{"title": "The Matrix", "missing_subtitles": ["en"]}]})

    client = _mock_client(handler)
    result = BazarrWantedMoviesTool(client).run()
    assert result == [{"title": "The Matrix", "missing_subtitles": ["en"]}]
    client.close()


def test_wanted_episodes_maps_rows() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/episodes/wanted"
        return httpx.Response(
            200,
            json={"data": [{"seriesTitle": "Breaking Bad", "episodeTitle": "Pilot", "episode_number": "1x1", "missing_subtitles": [{"name": "English", "code2": "en"}]}]},
        )

    client = _mock_client(handler)
    result = BazarrWantedEpisodesTool(client).run()
    assert result == [{"series_title": "Breaking Bad", "episode": "1x1", "episode_title": "Pilot", "missing_subtitles": ["English"]}]
    client.close()


# -- search_wanted_subtitles / bazarr_search_wanted_subtitles


def test_searching_runs_the_tasks_bazarr_really_has() -> None:
    real = Bazarr()
    client = BazarrClient(base_url="http://bazarr.local:6767", api_key="test-key", transport=real.transport())
    assert BazarrSearchWantedSubtitlesTool(client).run() == {"triggered": True, "for": ["shows", "films"]}
    assert sorted(real.ran) == ["wanted_search_missing_subtitles_movies", "wanted_search_missing_subtitles_series"]
    only_films = Bazarr(tasks=("wanted_search_missing_subtitles_movies",))
    assert BazarrClient("http://b", "k", transport=only_films.transport()).search_wanted_subtitles()["for"] == ["films"]
    client.close()


def test_search_wanted_subtitles_is_a_safe_action() -> None:
    assert BazarrSearchWantedSubtitlesTool.permission is ToolPermission.SAFE_ACTION
