import os
import json
import sys
import types
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import pytest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARSER_DIR = os.path.join(ROOT, 'resources', 'lib', 'F1TVParser')
sys.path.insert(0, ROOT)
sys.path.insert(0, PARSER_DIR)

xbmc = types.ModuleType('xbmc')
xbmc.LOGERROR = 40
xbmc.LOGWARNING = 30
xbmc.sleep = lambda milliseconds: None
xbmc.logs = []
xbmc.log = lambda message, level: xbmc.logs.append((message, level))

xmbcplugin = types.ModuleType('xbmcplugin')
xmbcplugin.SORT_METHOD_UNSORTED = 0
xmbcplugin.LOGDEBUG = 10
sys.modules['xbmcplugin'] = xmbcplugin

class MonitorStub:
    def abortRequested(self):
        return False

xbmc.Monitor = MonitorStub
sys.modules['xbmc'] = xbmc

xbmcvfs = types.ModuleType('xbmcvfs')
xbmcvfs.translatePath = lambda path: '/tmp'
sys.modules['xbmcvfs'] = xbmcvfs

xbmcgui = types.ModuleType('xbmcgui')

class DialogStub:
    messages = []
    input_value = ''

    def ok(self, heading, message):
        self.messages.append((heading, message))

    def input(self, heading):
        self.messages.append(('input', heading))
        return self.input_value

xbmcgui.Dialog = DialogStub
sys.modules['xbmcgui'] = xbmcgui

xbmcaddon = types.ModuleType('xbmcaddon')

class AddonStub:
    def getAddonInfo(self, key):
        return '/tmp'

    def getSetting(self, key):
        return ''

    def getLocalizedString(self, string_id):
        return str(string_id)

xbmcaddon.Addon = AddonStub
sys.modules['xbmcaddon'] = xbmcaddon

requests = types.ModuleType('requests')
requests.session = lambda: types.SimpleNamespace(headers={})
requests.exceptions = types.SimpleNamespace(ConnectionError=ConnectionError)
sys.modules['requests'] = requests

pyjwt = types.ModuleType('pyjwt')
pyjwt.InvalidTokenError = ValueError
pyjwt.decode = lambda token, **kwargs: {}
sys.modules['pyjwt'] = pyjwt

account_manager = types.ModuleType('AccountManager')
account_manager.AccountManager = object
sys.modules['AccountManager'] = account_manager


from F1TV_Minimal_API import F1TV_API, find_manifest_url
import F1TV_Minimal_API as api_module
from resources.lib.F1TVParser.AccountManager import AccountManager


def test_find_manifest_url_nested_mpd():
    response = {
        'resultObj': {
            'players': [{
                'manifestUrl': 'https://example.invalid/video.mpd'
            }]
        }
    }

    assert find_manifest_url(response) == 'https://example.invalid/video.mpd'


def test_find_manifest_url_returns_none_for_hls_only():
    response = {
        'resultObj': {
            'feeds': [{
                'url': 'https://example.invalid/video/index.m3u8'
            }]
        }
    }

    assert find_manifest_url(response) is None


def test_video_metadata_uses_modern_info_tag_setters(monkeypatch):
    import importlib

    monkeypatch.setattr(sys, 'argv', ['plugin://plugin.video.f1tv/', '1', ''])
    plugin = importlib.import_module('resources.lib.plugin')
    recorded = {}

    class VideoInfoTag:
        def setTitle(self, value):
            recorded['title'] = value

        def setPlot(self, value):
            recorded['plot'] = value

        def setYear(self, value):
            recorded['year'] = value

        def setGenres(self, value):
            recorded['genre'] = value

        def setMediaType(self, value):
            recorded['mediatype'] = value

    class ListItem:
        def getVideoInfoTag(self):
            return VideoInfoTag()

        def setInfo(self, info_type, info):
            pytest.fail('Kodi 20+ must use InfoTagVideo setters.')

    plugin._set_video_info(ListItem(), {
        'title': 'Race replay',
        'plot': 'Race highlights',
        'year': '2026',
        'genre': 'Motorsport',
        'mediatype': 'video'
    })

    assert recorded == {
        'title': 'Race replay',
        'plot': 'Race highlights',
        'year': 2026,
        'genre': ['Motorsport'],
        'mediatype': 'video'
    }


def test_adaptive_playback_omits_deprecated_properties(monkeypatch):
    import importlib

    monkeypatch.setattr(sys, 'argv', ['plugin://plugin.video.f1tv/', '1', ''])
    plugin = importlib.import_module('resources.lib.plugin')

    class ListItem:
        def __init__(self, path=None):
            self.path = path
            self.properties = {}

        def setProperty(self, key, value):
            self.properties[key] = value

    items = []
    xbmcplugin_stub = types.SimpleNamespace(
        setResolvedUrl=lambda handle, succeeded, listitem: items.append(listitem)
    )
    monkeypatch.setattr(plugin, 'xbmcplugin', xbmcplugin_stub)
    monkeypatch.setattr(plugin.xbmcgui, 'ListItem', ListItem, raising=False)

    plugin.playAdaptiveStream('https://example.invalid/live.m3u8', 'hls')

    assert items[0].properties['inputstream'] == 'inputstream.adaptive'
    assert 'inputstreamaddon' not in items[0].properties
    assert 'inputstream.adaptive.manifest_type' not in items[0].properties


def test_modern_manifest_extracts_hls_feed_from_playback_response():
    api = F1TV_API.__new__(F1TV_API)
    api.getModernVideoCatalog = lambda content_id: None
    api.getModernPlayback = lambda content_id, channel_id=None: {
        'entitlementToken': 'entitlement-token',
        'tme': {
            'feeds': [{
                'url': 'https://example.invalid/video/index.m3u8'
            }]
        }
    }

    assert api.getModernManifest('123') == (
        'https://example.invalid/video/index.m3u8',
        'hls',
        'entitlement-token'
    )


def test_live_event_connection_failure_keeps_home_menu_available():
    api = F1TV_API.__new__(F1TV_API)

    def fail_live_event_lookup(endpoint):
        raise ConnectionError('DNS unavailable')

    api.callAPI = fail_live_event_lookup

    assert api.getLiveEvent() is None
    assert 'opening the home menu without the live event' in xbmc.logs[-1][0]


def test_home_rails_follow_menu_page_and_extract_cards():
    api = F1TV_API.__new__(F1TV_API)
    calls = []
    responses = {
        '/2.0/R/POR/WEB_DASH/ALL/MENU/PRO/2': {
            'resultObj': {
                'containers': [{
                    'metadata': {'label': 'Home'},
                    'actions': [{
                        'href': '/',
                        'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2',
                        'targetType': 'PAGE'
                    }]
                }]
            }
        },
        '/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2': {
            'resultObj': {
                'containers': [{
                    'id': '395_1',
                    'metadata': {'label': 'Popular races'},
                    'retrieveItems': {
                        'resultObj': {
                            'containers': [{
                                'id': '123',
                                'metadata': {
                                    'contentId': 123,
                                    'contentType': 'VIDEO',
                                    'title': 'Grand Prix replay'
                                }
                            }]
                        }
                    }
                }]
            }
        }
    }

    def call_api(endpoint, api_ver):
        calls.append((endpoint, api_ver))
        return responses[endpoint]

    api.callAPI = call_api

    rails = api.getHomeRails()

    assert calls == [
        ('/2.0/R/POR/WEB_DASH/ALL/MENU/PRO/2', 1),
        ('/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2', 1)
    ]
    assert rails == [{
        'id': '395_1',
        'title': 'Popular races',
        'items': [{
            'id': '123',
            'metadata': {
                'contentId': 123,
                'contentType': 'VIDEO',
                'title': 'Grand Prix replay'
            }
        }]
    }]


def test_2026_season_page_uses_heading_for_untitled_event_grid():
    api = F1TV_API.__new__(F1TV_API)
    events = [
        {
            'id': '1500000317',
            'metadata': {
                'contentId': '1500000317',
                'contentType': 'BUNDLE',
                'title': 'FORMULA 1 QATAR AIRWAYS AUSTRALIAN GRAND PRIX 2026'
            },
            'actions': [{
                'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/12292/PRO/2',
                'targetType': 'DETAILS_PAGE'
            }]
        },
        {
            'id': '1500000328',
            'metadata': {
                'contentId': '1500000328',
                'contentType': 'BUNDLE',
                'title': 'FORMULA 1 ETIHAD AIRWAYS ABU DHABI GRAND PRIX 2026'
            },
            'actions': [{
                'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/12341/PRO/2',
                'targetType': 'DETAILS_PAGE'
            }]
        }
    ]
    api.callAPI = lambda endpoint, api_ver: {
        'resultObj': {
            'containers': [
                {
                    'id': '12343_4357',
                    'title': 'Post-Race',
                    'metadata': {'label': 'Post-Race'},
                    'retrieveItems': {'resultObj': {'containers': [{'id': 'post-race'}]}}
                },
                {
                    'id': '12343_4140',
                    'title': '2026 Season',
                    'metadata': {'label': 'Temporada de 2026'},
                    'retrieveItems': {'resultObj': {'containers': []}}
                },
                {
                    'id': '12343_4141',
                    'title': '2026 FIA FORMULA ONE WORLD CHAMPIONSHIP™',
                    'metadata': {'label': '2026 FIA FORMULA ONE WORLD CHAMPIONSHIP ™'},
                    'retrieveItems': {'resultObj': {'containers': []}}
                },
                {
                    'id': '12343_4145',
                    'metadata': {'gridLayout1': 'true'},
                    'retrieveItems': {'resultObj': {'containers': events}}
                }
            ]
        }
    }

    assert api.getHomeRails(page_id='12343') == [
        {
            'id': '12343_4357',
            'title': 'Post-Race',
            'items': [{'id': 'post-race'}]
        },
        {
            'id': '12343_4145',
            'title': '2026 FIA FORMULA ONE WORLD CHAMPIONSHIP ™',
            'items': events
        }
    ]


def test_home_rails_include_current_season_and_archive_menu_pages():
    api = F1TV_API.__new__(F1TV_API)
    responses = {
        '/2.0/R/POR/WEB_DASH/ALL/MENU/PRO/2': {
            'resultObj': {
                'containers': [
                    {
                        'id': '396_1',
                        'metadata': {'label': 'Home'},
                        'actions': [{
                            'href': '/',
                            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2'
                        }]
                    },
                    {
                        'id': '396_2',
                        'metadata': {'label': '2026 Season'},
                        'actions': [{
                            'href': '/page/12343/2026-season',
                            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/12343/PRO/2'
                        }]
                    },
                    {
                        'id': '396_3',
                        'metadata': {'label': 'Archive'},
                        'actions': [{
                            'href': '/page/493/archive',
                            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/493/PRO/2'
                        }]
                    },
                    {
                        'id': '396_4',
                        'metadata': {'label': 'Search'},
                        'actions': [{
                            'href': '/search',
                            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/5234/PRO/2'
                        }]
                    },
                    {
                        'id': '396_5',
                        'metadata': {'label': 'Procura na F1TV'},
                        'actions': [{
                            'href': '/search/',
                            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/5234/PRO/2'
                        }]
                    }
                ]
            }
        },
        '/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2': {
            'resultObj': {
                'containers': [{
                    'id': '395_4',
                    'title': 'Search F1 TV',
                    'metadata': {'label': 'Search F1 TV'},
                    'retrieveItems': {
                        'resultObj': {
                            'containers': [{'id': 'duplicate-search'}]
                        }
                    }
                }, {
                    'id': '395_5',
                    'title': 'Pesquisa',
                    'metadata': {'label': 'Pesquisa'},
                    'retrieveItems': {
                        'resultObj': {
                            'containers': [{'id': 'duplicate-pesquisa'}]
                        }
                    }
                }]
            }
        }
    }
    api.callAPI = lambda endpoint, api_ver: responses[endpoint]

    rails = api.getHomeRails()
    assert rails == [
        {'id': '396_2', 'title': '2026 Season', 'page_id': '12343'},
        {'id': '396_3', 'title': 'Archive', 'page_id': '493'},
        {'id': '396_4', 'title': 'Search', 'page_id': '5234', 'search': True}
    ]


def test_home_rails_deduplicate_localized_sections_and_remove_f1tv_survey():
    api = F1TV_API.__new__(F1TV_API)
    menu_items = [{
        'id': 'home',
        'metadata': {'label': 'Home'},
        'actions': [{
            'href': '/',
            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2'
        }]
    }]
    menu_labels = [
        ('11', 'Documentaries'),
        ('12', 'Documentários'),
        ('21', 'Shows'),
        ('22', 'Programas'),
        ('31', 'My List'),
        ('32', 'A minha Lista'),
        ('41', 'Pesquisa da F1TV')
    ]
    for page_id, title in menu_labels:
        menu_items.append({
            'id': page_id,
            'metadata': {'label': title},
            'actions': [{
                'href': '/page/{}/{}'.format(page_id, title.lower()),
                'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/{}/PRO/2'.format(page_id)
            }]
        })

    page_containers = []
    for index, title in enumerate((
        'Documentários', 'Programas', 'A minha Lista', 'Pesquisa da F1TV'
    )):
        page_containers.append({
            'id': '395_{}'.format(index),
            'title': title,
            'metadata': {'label': title},
            'retrieveItems': {
                'resultObj': {'containers': [{'id': 'content-{}'.format(index)}]}
            }
        })

    responses = {
        '/2.0/R/POR/WEB_DASH/ALL/MENU/PRO/2': {
            'resultObj': {'containers': menu_items}
        },
        '/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2': {
            'resultObj': {'containers': page_containers}
        }
    }
    api.callAPI = lambda endpoint, api_ver: responses[endpoint]

    assert api.getHomeRails() == [
        {'id': '11', 'title': 'Documentaries', 'page_id': '11'},
        {'id': '21', 'title': 'Shows', 'page_id': '21'},
        {'id': '31', 'title': 'My List', 'page_id': '31'}
    ]


def test_modern_search_extracts_direct_catalog_cards_for_spa_2009():
    api = F1TV_API.__new__(F1TV_API)
    calls = []
    cards = [{
        'id': '1700000031',
        'metadata': {
            'contentId': 1700000031,
            'contentType': 'GROUP_OF_BUNDLES',
            'title': 'F1 2009'
        },
        'actions': [{
            'uri': '/2.0/R/POR/WEB_DASH/ALL/CONTENT/VIDEO/1700000031/PRO/2'
        }]
    }, {
        'id': '1500000042',
        'metadata': {
            'contentId': 1500000042,
            'contentType': 'BUNDLE',
            'title': 'FORMULA 1 GRAN PREMIO DE ESPAÑA EMIRATES 2018'
        },
        'actions': [{
            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/886/PRO/2'
        }]
    }]

    def call_api(endpoint, api_ver, params=None):
        calls.append((endpoint, api_ver, params))
        return {'resultObj': {'containers': cards}}

    api.callAPI = call_api

    results = api.getModernSearch(' Spa 2009 ')

    assert calls == [(
        '/2.0/R/POR/WEB_DASH/ALL/PAGE/SEARCH/VOD/PRO/2',
        1,
        {'search': 'Spa 2009'}
    )]
    assert results == cards


def test_modern_search_keeps_legacy_usersearch_rails():
    api = F1TV_API.__new__(F1TV_API)
    result_card = {
        'id': '123',
        'metadata': {'contentId': 123, 'contentType': 'VIDEO', 'title': 'Race'}
    }
    api.callAPI = lambda *args, **kwargs: {
        'resultObj': {
            'containers': [{
                'retrieveItems': {
                    'handling': 'usersearch',
                    'resultObj': {'containers': [result_card]}
                }
            }]
        }
    }

    assert api.getModernSearch('Spa 2009') == [result_card]


def test_modern_group_search_result_opens_its_catalog_page(monkeypatch):
    import importlib

    monkeypatch.setattr(sys, 'argv', ['plugin://plugin.video.f1tv/', '1', ''])
    plugin = importlib.import_module('resources.lib.plugin')
    directory_items = []

    class ListItem:
        def __init__(self, label):
            self.label = label

        def setArt(self, art):
            pass

        def setInfo(self, info_type, info):
            pass

        def setProperty(self, key, value):
            pass

    xbmcplugin_stub = types.SimpleNamespace(
        SORT_METHOD_UNSORTED=0,
        addDirectoryItem=lambda handle, url, item, folder: directory_items.append(
            (url, item.label, folder)
        ),
        setPluginCategory=lambda *args: None,
        setContent=lambda *args: None,
        addSortMethod=lambda *args: None,
        endOfDirectory=lambda *args: None
    )
    monkeypatch.setattr(plugin, 'xbmcplugin', xbmcplugin_stub)
    monkeypatch.setattr(plugin.xbmcgui, 'ListItem', ListItem, raising=False)
    monkeypatch.setattr(plugin, '_url', 'plugin://plugin.video.f1tv/')
    monkeypatch.setattr(plugin, '_handle', 1)

    group_card = {
        'metadata': {
            'contentId': 1700000031,
            'contentType': 'GROUP_OF_BUNDLES',
            'title': 'F1 2009'
        }
    }
    plugin._add_modern_cards([group_card])
    route = parse_qs(urlparse(directory_items[-1][0]).query)

    assert directory_items[-1][1:] == ('F1 2009', True)
    assert route['action'] == ['list_modern_content']
    assert route['content_id'] == ['1700000031']

    plugin._api_manager = types.SimpleNamespace(getModernVideoCatalog=lambda content_id: {
        'containers': [{
            'contentItems': [{
                'contentId': 1500000089,
                'metadata': {
                    'contentId': 1500000089,
                    'contentType': 'BUNDLE',
                    'title': 'Race replays and highlights',
                    'emfAttributes': {'PageID': '932'}
                }
            }]
        }]
    })
    plugin.list_modern_content('1700000031', 'F1 2009')
    route = parse_qs(urlparse(directory_items[-1][0]).query)

    assert directory_items[-1][1:] == ('Race replays and highlights', True)
    assert route['action'] == ['list_modern_page']
    assert route['page_id'] == ['932']


def test_modern_page_rail_route_retains_source_page_id(monkeypatch):
    directory_items = []

    class ListItem:
        def __init__(self, label):
            self.label = label

        def setInfo(self, info_type, info):
            pass

    xbmcplugin_stub = types.ModuleType('xbmcplugin')
    xbmcplugin_stub.SORT_METHOD_UNSORTED = 0
    xbmcplugin_stub.addDirectoryItem = lambda handle, url, item, folder: directory_items.append(
        (url, item.label, folder)
    )
    xbmcplugin_stub.setPluginCategory = lambda *args: None
    xbmcplugin_stub.setContent = lambda *args: None
    xbmcplugin_stub.addSortMethod = lambda *args: None
    xbmcplugin_stub.endOfDirectory = lambda *args: None
    monkeypatch.setitem(sys.modules, 'xbmcplugin', xbmcplugin_stub)
    monkeypatch.setattr(xbmcgui, 'ListItem', ListItem, raising=False)
    monkeypatch.setattr(sys, 'argv', ['plugin://plugin.video.f1tv/', '1', ''])

    import importlib
    plugin = importlib.import_module('resources.lib.plugin')
    monkeypatch.setattr(plugin, 'xbmcplugin', xbmcplugin_stub)
    monkeypatch.setattr(plugin, '_url', 'plugin://plugin.video.f1tv/')
    monkeypatch.setattr(plugin, '_handle', 1)
    monkeypatch.setattr(
        plugin,
        '_ADDON',
        types.SimpleNamespace(getLocalizedString=lambda string_id: 'Procurar na F1TV')
    )

    plugin._add_home_rails(
        [{'id': '12343_4357', 'title': 'Post-Race'}],
        page_id='12343'
    )
    route = parse_qs(urlparse(directory_items[-1][0]).query)
    assert route['action'] == ['list_home_rail']
    assert route['page_id'] == ['12343']

    event_cards = [
        {
            'metadata': {
                'contentId': '1500000317',
                'contentType': 'BUNDLE',
                'title': 'FORMULA 1 QATAR AIRWAYS AUSTRALIAN GRAND PRIX 2026'
            },
            'actions': [{
                'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/12292/PRO/2'
            }]
        },
        {
            'metadata': {
                'contentId': '1500000328',
                'contentType': 'BUNDLE',
                'title': 'FORMULA 1 ETIHAD AIRWAYS ABU DHABI GRAND PRIX 2026'
            },
            'actions': [{
                'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/12341/PRO/2'
            }]
        }
    ]
    page_requests = []
    plugin._api_manager = types.SimpleNamespace(
        getHomeRails=lambda page_id=None: (
            page_requests.append(page_id) or [{
                'id': '12343_4357',
                'title': 'Post-Race',
                'items': event_cards
            }]
        )
    )
    plugin.list_home_rail(
        route['rail_id'][0],
        route['rail_title'][0]
    )
    assert page_requests == ['12343']
    assert [
        (label, parse_qs(urlparse(url).query)['page_id'][0], is_folder)
        for url, label, is_folder in directory_items[1:]
    ] == [
        (
            'FORMULA 1 QATAR AIRWAYS AUSTRALIAN GRAND PRIX 2026',
            '12292',
            True
        ),
        (
            'FORMULA 1 ETIHAD AIRWAYS ABU DHABI GRAND PRIX 2026',
            '12341',
            True
        )
    ]
    plugin._add_home_rails([{
        'id': '396_4',
        'title': 'Search',
        'page_id': '5234',
        'search': True
    }])
    assert directory_items[-1][1] == 'Procurar na F1TV'
    assert parse_qs(urlparse(directory_items[-1][0]).query)['action'] == [
        'search_modern_content'
    ]
    dialog_titles = []

    class SearchDialog:
        def input(self, title):
            dialog_titles.append(title)
            return ''

    monkeypatch.setattr(plugin.xbmcgui, 'Dialog', SearchDialog)
    plugin.search_modern_content()
    assert dialog_titles == ['Procurar na F1TV']


def test_current_season_page_lists_events_directly_and_omits_post_race(monkeypatch):
    import importlib

    directory_items = []

    class ListItem:
        def __init__(self, label):
            self.label = label

        def setArt(self, art):
            pass

        def setInfo(self, info_type, info):
            pass

        def setProperty(self, key, value):
            pass

    xbmcplugin_stub = types.ModuleType('xbmcplugin')
    xbmcplugin_stub.SORT_METHOD_UNSORTED = 0
    xbmcplugin_stub.addDirectoryItem = lambda handle, url, item, folder: directory_items.append(
        (url, item.label, folder)
    )
    xbmcplugin_stub.setPluginCategory = lambda *args: None
    xbmcplugin_stub.setContent = lambda *args: None
    xbmcplugin_stub.addSortMethod = lambda *args: None
    xbmcplugin_stub.endOfDirectory = lambda *args: None
    monkeypatch.setitem(sys.modules, 'xbmcplugin', xbmcplugin_stub)
    monkeypatch.setattr(xbmcgui, 'ListItem', ListItem, raising=False)
    monkeypatch.setattr(sys, 'argv', ['plugin://plugin.video.f1tv/', '1', ''])

    plugin = importlib.import_module('resources.lib.plugin')
    monkeypatch.setattr(plugin, 'xbmcplugin', xbmcplugin_stub)
    monkeypatch.setattr(plugin, '_url', 'plugin://plugin.video.f1tv/')
    monkeypatch.setattr(plugin, '_handle', 1)
    event_cards = [{
        'metadata': {
            'contentId': '1500000317',
            'contentType': 'BUNDLE',
            'title': 'FORMULA 1 AUSTRALIAN GRAND PRIX 2026'
        },
        'actions': [{
            'uri': '/2.0/R/POR/WEB_DASH/ALL/PAGE/12292/PRO/2'
        }]
    }]
    plugin._api_manager = types.SimpleNamespace(
        getHomeRails=lambda page_id: [
            {
                'id': '12343_4357',
                'title': 'Post-Race',
                'items': [{'metadata': {'title': 'Post-Race'}}]
            },
            {
                'id': '12343_4145',
                'title': '2026 FIA FORMULA ONE WORLD CHAMPIONSHIP ™',
                'items': event_cards
            }
        ]
    )

    plugin.list_modern_page(
        '12343',
        '{} Season'.format(datetime.now().year)
    )

    assert [(label, is_folder) for _, label, is_folder in directory_items] == [
        ('FORMULA 1 AUSTRALIAN GRAND PRIX 2026', True)
    ]
    assert parse_qs(urlparse(directory_items[0][0]).query)['page_id'] == ['12292']


def test_run_uses_configured_credentials(monkeypatch):
    import importlib
    monkeypatch.setattr(
        sys,
        'argv',
        ['plugin://plugin.video.f1tv/', '1', ''],
        raising=False
    )

    plugin = importlib.import_module('resources.lib.plugin')
    events = []

    class Addon:
        settings = {
            'username': 'user@example.invalid',
            'password': 'test-password',
            'apikey': '',
            'system_id': ''
        }

        def getSetting(self, key):
            return self.settings.get(key, '')

        def setSetting(self, key, value):
            self.settings[key] = value


    addon = Addon()
    manager = types.SimpleNamespace(
        account_manager=types.SimpleNamespace(
            exteractSessionData=lambda: (
                events.append('fetch_config') or ('api-key', 'system-id')
            ),
            setSessionData=lambda *args: events.append('set_session_data')
        ),
        setLanguage=lambda language: events.append('set_language'),
        login=lambda username, password: (
            events.append(('login', username, password))
        )
    )
    monkeypatch.setattr(plugin, '_ADDON', addon)
    monkeypatch.setattr(plugin, '_api_manager', manager)
    monkeypatch.setattr(
        sys,
        'argv',
        ['plugin://plugin.video.f1tv/', '1', '']
    )
    monkeypatch.setattr(
        plugin.xbmc,
        'getLanguage',
        lambda **kwargs: 'en',
        raising=False
    )
    monkeypatch.setattr(plugin.xbmc, 'ISO_639_1', 'iso_639_1', raising=False)
    monkeypatch.setattr(plugin, 'router', lambda params: events.append('router'))

    plugin.run()

    assert events == [
        'set_language',
        'fetch_config',
        ('login', 'user@example.invalid', 'test-password'),
        'router'
    ]


def test_modern_search_uses_f1tv_query_endpoint_and_extracts_video_cards():
    api = F1TV_API.__new__(F1TV_API)
    calls = []
    search_card = {
        'metadata': {
            'contentId': 123,
            'contentType': 'VIDEO',
            'title': 'Grand Prix highlights'
        }
    }

    def call_api(endpoint, api_ver, params):
        calls.append((endpoint, api_ver, params))
        return {
            'resultObj': {
                'containers': [{
                    'retrieveItems': {
                        'handling': 'usersearch',
                        'resultObj': {
                            'searchResultTotal': 1,
                            'containers': [search_card]
                        }
                    }
                }]
            }
        }

    api.callAPI = call_api

    assert api.getModernSearch('  Grand Prix  ') == [search_card]
    assert calls == [(
        '/2.0/R/POR/WEB_DASH/ALL/PAGE/SEARCH/VOD/PRO/2',
        1,
        {'search': 'Grand Prix'}
    )]


def test_modern_endpoints_build_valid_f1tv_urls(monkeypatch):
    class CacheStub:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def get(self, key):
            return None

        def set(self, key, blob, headers):
            pass

    class Response:
        status_code = 200
        content = b'{}'
        headers = {}

        def json(self):
            return {}

    class Session:
        def __init__(self):
            self.headers = {}
            self.urls = []

        def get(self, url, params=None, data=None, headers=None):
            self.urls.append(url)
            return Response()

    session = Session()
    api = F1TV_API.__new__(F1TV_API)
    api.account_manager = types.SimpleNamespace(getSession=lambda: session)
    monkeypatch.setattr(api_module, 'Cache', CacheStub)

    for endpoint in (
        api_module.__TV_API_ENDPOINTS__['video_catalog'].format(content_id=123),
        api_module.__TV_API_ENDPOINTS__['dash_feature_steering'],
        api_module.__TV_API_ENDPOINTS__['hls_play']
    ):
        api.callAPI(endpoint, api_ver=1)

    assert session.urls == [
        'https://f1tv.formula1.com/4.0/R/POR/WEB_DASH/ALL/CONTENT/VIDEO/123/PRO/2',
        'https://f1tv.formula1.com/3.0/R/POR/WEB_DASH/ALL/FEATURESTEERING/PRO/2',
        'https://f1tv.formula1.com/3.0/R/POR/WEB_HLS/ALL/CONTENT/PLAY'
    ]
    assert session.headers['User-Agent'].endswith('Edg/158.0.0.0')
    assert session.headers['X-F1-Device-Info'].startswith('device=web;screen=browser;')


def test_modern_api_logs_http_errors_without_exposing_response_body(monkeypatch):
    class CacheStub:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def get(self, key):
            return None

    class Response:
        status_code = 403
        headers = {}
        content = b'{"error":"private response detail"}'

    class Session:
        headers = {}

        def get(self, url, params=None, data=None, headers=None):
            return Response()

    api = F1TV_API.__new__(F1TV_API)
    api.account_manager = types.SimpleNamespace(getSession=lambda: Session())
    monkeypatch.setattr(api_module, 'Cache', CacheStub)
    xbmc.logs[:] = []

    assert api.callAPI('/3.0/R/POR/WEB_HLS/ALL/CONTENT/PLAY', api_ver=1) is None
    assert 'HTTP 403' in xbmc.logs[-1][0]
    assert 'private response detail' not in xbmc.logs[-1][0]


def test_api_refreshes_once_and_retries_after_http_401(monkeypatch):
    class CacheStub:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def get(self, key):
            return None

        def set(self, key, blob, headers):
            pass

    class Response:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self.content = json.dumps(body).encode('utf-8')
            self.headers = {}
            self._body = body

        def json(self):
            return self._body

    class Session:
        def __init__(self):
            self.headers = {}
            self.responses = [
                Response(401, {'message': 'expired'}),
                Response(200, {'resultObj': {'ok': True}})
            ]
            self.calls = 0

        def get(self, url, params=None, data=None, headers=None):
            self.calls += 1
            return self.responses.pop(0)

    session = Session()
    refresh_calls = []
    account_manager = types.SimpleNamespace(
        getSession=lambda: session,
        refreshSession=lambda: refresh_calls.append(True)
    )
    api = F1TV_API.__new__(F1TV_API)
    api.account_manager = account_manager
    monkeypatch.setattr(api_module, 'Cache', CacheStub)

    result = api.callAPI('/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2', api_ver=1)

    assert result == {'resultObj': {'ok': True}}
    assert session.calls == 2
    assert refresh_calls == [True]


def test_api_does_not_retry_repeated_http_401(monkeypatch):
    class CacheStub:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def get(self, key):
            return None

    class Response:
        status_code = 401
        content = b'{}'
        headers = {}

        def json(self):
            return {}

    class Session:
        headers = {}

        def __init__(self):
            self.calls = 0

        def get(self, url, params=None, data=None, headers=None):
            self.calls += 1
            return Response()

    session = Session()
    refresh_calls = []
    api = F1TV_API.__new__(F1TV_API)
    api.account_manager = types.SimpleNamespace(
        getSession=lambda: session,
        refreshSession=lambda: refresh_calls.append(True)
    )
    monkeypatch.setattr(api_module, 'Cache', CacheStub)
    xbmc.logs[:] = []

    assert api.callAPI('/2.0/R/POR/WEB_DASH/ALL/PAGE/395/PRO/2', api_ver=1) is None
    assert session.calls == 2
    assert refresh_calls == [True]
    assert 'HTTP 401' in xbmc.logs[-1][0]


def test_post_api_refreshes_once_and_retries_after_http_401():
    class Response:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self.body = body

        def json(self):
            return self.body

    class Session:
        headers = {}

        def __init__(self):
            self.responses = [
                Response(401, {}),
                Response(200, {'resultObj': {'ok': True}})
            ]
            self.calls = 0

        def post(self, url, params=None, data=None, headers=None):
            self.calls += 1
            return self.responses.pop(0)

    session = Session()
    refresh_calls = []
    api = F1TV_API.__new__(F1TV_API)
    api.account_manager = types.SimpleNamespace(
        getSession=lambda: session,
        refreshSession=lambda: refresh_calls.append(True)
    )

    result = api.callAPI('/api/viewings', method='POST', api_ver=1, data='{}')

    assert result == {'resultObj': {'ok': True}}
    assert session.calls == 2
    assert refresh_calls == [True]


class ResponseStub:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.body = body

    def json(self):
        return self.body


class SessionStub:
    def __init__(self):
        self.headers = {}
        self.responses = []
        self.calls = []

    def post(self, url, data, headers):
        self.calls.append((url, data, headers))
        return self.responses.pop(0)

    def get(self, url, headers=None):
        self.calls.append((url, None, headers))
        return self.responses.pop(0)


def test_browser_login_completes_oauth_pkce_and_returns_home(monkeypatch):
    import importlib

    account_manager_module = importlib.import_module(
        'resources.lib.F1TVParser.AccountManager'
    )
    manager = AccountManager.__new__(AccountManager)
    manager.username = ''
    manager.password = ''
    manager.access_token = None
    manager.decodeCachedToken = lambda token: {'subscriptionToken': 'test-ascendon-token'}
    manager._requestOidcConfiguration = lambda: (
        {'authorization_endpoint': 'https://id.formula1.com/as/authorize'},
        'https://id.formula1.com/as/token'
    )
    manager._saveSessionTokens = lambda access, refresh, expires: None
    manager._cacheOidcToken = lambda token: None
    entitlement_calls = []
    manager._requestEntitlementToken = lambda: entitlement_calls.append(True)
    browser_calls = []
    dialogs = []

    def open_browser(url, new=0):
        browser_calls.append((url, new))
        return True

    class LoginDialog:
        def ok(self, heading, message):
            dialogs.append((heading, message))

        def input(self, heading):
            query = parse_qs(urlparse(browser_calls[0][0]).query)
            return (
                'https://account.formula1.com/?code=one-time-code&state={}'
                '#//login/'.format(query['state'][0])
            )

    class LoginSession:
        def __init__(self):
            self.headers = {}
            self.calls = []

        def post(self, url, data=None, headers=None):
            self.calls.append((url, data, headers))
            return ResponseStub(200, {
                'access_token': 'access-token',
                'expires_in': 3600
            })

    monkeypatch.setattr(account_manager_module.webbrowser, 'open', open_browser)
    monkeypatch.setattr(account_manager_module.xbmcgui, 'Dialog', LoginDialog)
    manager.session = LoginSession()
    manager._AccountManager__requestSessionToken()

    assert manager.access_token == 'access-token'
    assert manager.session.headers['AscendonToken'] == 'test-ascendon-token'
    authorize_url, new_tab = browser_calls[0]
    authorize_params = parse_qs(urlparse(authorize_url).query)
    assert new_tab == 2
    assert authorize_params['client_id'] == ['df7c78a7-b07c-4ec9-9e0e-9da2149e939f']
    assert authorize_params['scope'] == ['openid profile f1tv_groups email address']
    assert len(manager.session.calls) == 1
    token_call = manager.session.calls[0]
    assert token_call[0] == 'https://id.formula1.com/as/token'
    assert token_call[1]['grant_type'] == 'authorization_code'
    assert token_call[1]['client_id'] == 'df7c78a7-b07c-4ec9-9e0e-9da2149e939f'
    assert token_call[1]['code'] == 'one-time-code'
    assert token_call[1]['redirect_uri'] == 'https://account.formula1.com/#//login/'
    assert entitlement_calls == [True]
    assert browser_calls[1] == ('https://f1tv.formula1.com/', 0)
    assert dialogs


def test_browser_login_rejects_callback_with_wrong_state(monkeypatch):
    import importlib

    account_manager_module = importlib.import_module(
        'resources.lib.F1TVParser.AccountManager'
    )
    manager = AccountManager.__new__(AccountManager)
    manager._requestOidcConfiguration = lambda: (
        {'authorization_endpoint': 'https://id.formula1.com/as/authorize'},
        'https://id.formula1.com/as/token'
    )
    post_calls = []
    manager.session = types.SimpleNamespace(
        post=lambda *args, **kwargs: post_calls.append((args, kwargs))
    )
    monkeypatch.setattr(account_manager_module.webbrowser, 'open', lambda *args, **kwargs: True)

    class InvalidCallbackDialog:
        def ok(self, heading, message):
            pass

        def input(self, heading):
            return 'https://account.formula1.com/?code=one-time-code&state=incorrect'

    monkeypatch.setattr(
        account_manager_module.xbmcgui,
        'Dialog',
        InvalidCallbackDialog
    )

    with pytest.raises(ValueError, match='missing a valid authorization code or state'):
        manager._AccountManager__requestSessionToken()
    assert post_calls == []


def test_login_failure_reports_only_safe_provider_error_code():
    manager = AccountManager.__new__(AccountManager)
    response = ResponseStub(401, {
        'error': 'unauthorized_client',
        'error_description': 'response details must not be included'
    })

    try:
        manager._raiseLoginFailure(
            'starting the identity-provider login',
            response
        )
        assert False, 'Expected automatic sign-in failure'
    except ValueError as error:
        assert 'HTTP 401, provider code unauthorized_client' in str(error)
        assert 'F1 TV sign-in failed' in str(error)
        assert 'response details must not be included' not in str(error)


def test_direct_login_401_reports_safe_provider_code():
    manager = AccountManager.__new__(AccountManager)
    manager.username = 'user@example.invalid'
    manager.password = 'test-password'
    manager.session = SessionStub()
    manager.session.responses = [
        ResponseStub(401, {
            'error': 'access_denied',
            'error_description': 'sensitive provider details'
        })
    ]
    manager._requestOidcConfiguration = lambda: (
        {'authorization_endpoint': 'https://id.formula1.com/as/authorize'},
        'https://id.formula1.com/as/token'
    )
    manager._requestDavinciConfiguration = lambda: (
        'discovered-client',
        'discovered-policy'
    )

    with pytest.raises(ValueError) as error:
        manager._requestPasswordSession()

    assert 'HTTP 401, provider code access_denied' in str(error.value)
    assert 'sensitive provider details' not in str(error.value)


def test_refresh_grant_rotates_and_persists_session_tokens(tmp_path, monkeypatch):
    manager = AccountManager.__new__(AccountManager)
    manager.session = SessionStub()
    manager.session.responses = [
        ResponseStub(200, {
            'access_token': 'new-access-token',
            'refresh_token': 'rotated-refresh-token',
            'expires_in': 1800
        })
    ]
    manager.access_token = None
    manager.refresh_token = None
    manager.decodeCachedToken = lambda token: {'subscriptionToken': 'test-ascendon-token'}
    manager._cacheOidcToken = lambda token: None
    manager._requestEntitlementToken = lambda: None
    monkeypatch.setattr(xbmcvfs, 'translatePath', lambda path: str(tmp_path))

    manager._requestRefreshToken(
        'initial-refresh-token',
        'https://id.formula1.com/as/token'
    )

    assert manager.access_token == 'new-access-token'
    assert manager.refresh_token == 'rotated-refresh-token'
    assert manager.session.calls[0][1] == {
        'grant_type': 'refresh_token',
        'client_id': 'df7c78a7-b07c-4ec9-9e0e-9da2149e939f',
        'refresh_token': 'initial-refresh-token'
    }
    with open(tmp_path / 'f1tv_session.json', 'r', encoding='utf-8') as session_file:
        saved_session = json.load(session_file)
    assert saved_session['refresh_token'] == 'rotated-refresh-token'
    assert saved_session['access_token'] == 'new-access-token'


def test_direct_password_login_saves_subscription_token(tmp_path, monkeypatch):
    manager = AccountManager.__new__(AccountManager)
    manager.username = 'user@example.invalid'
    manager.password = 'test-password'
    manager.auth_headers = {'CD-Language': 'de-DE'}
    manager.session_id = 'WEB-test'

    class DirectLoginResponse:
        def __init__(self, status_code=200, payload=None, headers=None, text=''):
            self.status_code = status_code
            self.payload = payload
            self.headers = headers or {}
            self.text = text
            self.ok = 200 <= status_code < 400

        def json(self):
            return self.payload

    class DirectLoginSession:
        def __init__(self):
            self.headers = {}
            self.posts = []

        def get(self, url, headers=None):
            if url == 'https://account.formula1.com/scripts/main.min.js':
                manager.frontend_headers = headers
                return DirectLoginResponse(text=(
                    'var config={davinci:{clientId:"discovered-client",'
                    'acrValues:"discovered-policy"}};'
                ))
            manager.last_authorize_url = url
            query = parse_qs(urlparse(url).query)
            manager.authorize_headers = headers
            manager.authorize_params = query
            return DirectLoginResponse(payload={
                'id': 'flow-id',
                'interactionId': 'interaction-id',
                'eventName': 'continue',
                '_links': {
                    'next': {'href': 'https://id.formula1.com/davinci/submit'}
                }
            })

        def post(self, url, headers=None, data=None, json=None, allow_redirects=True):
            self.posts.append((url, headers, data, json))
            if url.endswith('/davinci/submit'):
                manager.flow_headers = headers
                manager.flow_payload = json
                state = manager.authorize_params['state'][0]
                return DirectLoginResponse(payload={
                    'status': 'COMPLETED',
                    'authorizeResponse': {
                        'code': 'direct-code',
                        'state': state
                    }
                })
            if url.endswith('/as/token'):
                return DirectLoginResponse(payload={
                    'access_token': 'oidc-access-token',
                    'refresh_token': 'direct-refresh-token',
                    'expires_in': 3600
                })
            raise AssertionError('Unexpected URL {}'.format(url))

    manager.session = DirectLoginSession()
    manager.last_authorize_url = ''
    manager._requestOidcConfiguration = lambda: (
        {'authorization_endpoint': 'https://id.formula1.com/as/authorize'},
        'https://id.formula1.com/as/token'
    )
    manager.decodeCachedToken = lambda token: {'subscriptionToken': 'direct-subscription-token'}
    manager._cacheOidcToken = lambda token: None
    manager._saveSessionTokens = lambda access, refresh, expires: (
        setattr(manager, 'saved_session', (access, refresh, expires))
    )
    manager._requestEntitlementToken = lambda: setattr(manager, 'entitlement_requested', True)

    manager._requestPasswordSession()

    assert manager.ascendon_token == 'direct-subscription-token'
    assert manager.access_token == 'oidc-access-token'
    assert manager.saved_session == ('oidc-access-token', 'direct-refresh-token', 3600)
    assert manager.entitlement_requested is True
    assert manager.authorize_params['client_id'] == ['discovered-client']
    assert manager.authorize_params['acr_values'] == ['discovered-policy']
    assert manager.authorize_params['scope'] == ['openid']
    assert manager.authorize_params['response_mode'] == ['pi.flow']
    assert manager.authorize_headers['X-Requested-With'] == 'ping-sdk'
    for headers in (
        manager.frontend_headers,
        manager.authorize_headers,
        manager.flow_headers,
        manager.session.posts[-1][1]
    ):
        assert 'Windows NT 10.0; Win64; x64' in headers['User-Agent']
        assert 'Chrome/158.0.0.0' in headers['User-Agent']
        assert 'Edg/' not in headers['User-Agent']
        assert 'Google Chrome' in headers['sec-ch-ua']
        assert 'Microsoft Edge' not in headers['sec-ch-ua']
        assert headers['sec-ch-ua-platform'] == '"Windows"'
    assert manager.flow_headers['X-Requested-With'] == 'ping-sdk'
    assert manager.flow_headers['interactionId'] == 'interaction-id'
    assert manager.flow_payload['parameters']['data']['formData'] == {
        'username': 'user@example.invalid',
        'password': 'test-password'
    }
    token_request = manager.session.posts[-1]
    assert token_request[0] == 'https://id.formula1.com/as/token'
    assert token_request[2]['client_id'] == 'discovered-client'
    assert token_request[2]['code'] == 'direct-code'
    assert 'redirect_uri' not in token_request[2]


def test_direct_password_login_rejects_foreign_flow_url():
    manager = AccountManager.__new__(AccountManager)
    manager.username = 'user@example.invalid'
    manager.password = 'test-password'
    manager.session = types.SimpleNamespace(
        headers={},
        get=lambda *args, **kwargs: ResponseStub(200, {
            'id': 'flow-id',
            'interactionId': 'interaction-id',
            'eventName': 'continue',
            '_links': {'next': {'href': 'https://attacker.invalid/submit'}}
        }),
        post=lambda *args, **kwargs: pytest.fail(
            'Credentials must not be sent to a foreign host.'
        )
    )
    manager._requestOidcConfiguration = lambda: (
        {'authorization_endpoint': 'https://id.formula1.com/as/authorize'},
        'https://id.formula1.com/as/token'
    )
    manager._requestDavinciConfiguration = lambda: (
        'discovered-client',
        'discovered-policy'
    )

    with pytest.raises(ValueError, match='invalid authentication URL'):
        manager._requestPasswordSession()


def test_direct_password_login_accepts_nested_subscription_token(monkeypatch):
    # This legacy response shape is no longer accepted as a substitute for
    # OAuth: keep the assertion on the modern subscription-token claim below.
    manager = AccountManager.__new__(AccountManager)
    manager.decodeCachedToken = lambda token: {'subscriptionToken': 'nested-subscription-token'}
    assert manager._extractAscendonToken('oidc-access-token') == 'nested-subscription-token'


def test_rejected_refresh_token_falls_back_to_configured_kodi_credentials():
    manager = AccountManager.__new__(AccountManager)
    manager.session = SessionStub()
    manager.session.responses = [ResponseStub(400, {'error': 'invalid_grant'})]
    manager.username = 'user@example.invalid'
    manager.password = 'test-password'
    fallback_calls = []
    manager._requestPasswordSession = lambda: fallback_calls.append(True)

    manager._requestRefreshToken(
        'rejected-refresh-token',
        'https://id.formula1.com/as/token'
    )

    assert fallback_calls == [True]


def test_entitlement_uses_subscription_token_claim():
    manager = AccountManager.__new__(AccountManager)
    manager.session = SessionStub()
    manager.session.responses = [
        ResponseStub(200, {
            'resultObj': {'entitlementToken': 'entitlement-token'}
        })
    ]
    manager.access_token = None
    manager.ascendon_token = None
    manager.refresh_token = None
    manager.session_id = 'WEB-test'
    manager.decodeCachedToken = lambda token: (
        {'subscriptionToken': 'ascendon-token'}
        if token == 'oidc-access-token'
        else {'SubscriptionStatus': 'active'}
    )
    manager._cacheOidcToken = lambda token: None

    manager._acceptTokenResponse({'access_token': 'oidc-access-token'})

    assert manager.session.calls[0][2]['AscendonToken'] == 'ascendon-token'
    assert manager.session.headers['AscendonToken'] == 'ascendon-token'
    assert manager.session.headers['EntitlementToken'] == 'entitlement-token'


def test_session_uses_configured_refresh_token_when_no_profile_token(tmp_path, monkeypatch):
    manager = AccountManager.__new__(AccountManager)
    manager.session = SessionStub()
    manager.access_token = None
    manager.refresh_token = None
    monkeypatch.setattr(xbmcvfs, 'translatePath', lambda path: str(tmp_path))
    manager._configuredRefreshToken = lambda: 'configured-refresh-token'
    manager._requestOidcConfiguration = lambda: ({}, 'https://id.formula1.com/as/token')
    refresh_requests = []
    manager._requestRefreshToken = lambda token, endpoint: refresh_requests.append((token, endpoint))

    manager.__createSession__()

    assert refresh_requests == [
        ('configured-refresh-token', 'https://id.formula1.com/as/token')
    ]


def test_refresh_session_uses_persisted_refresh_token():
    manager = AccountManager.__new__(AccountManager)
    manager.refresh_token = None
    manager._loadSessionTokens = lambda: {'refresh_token': 'profile-refresh-token'}
    manager._configuredRefreshToken = lambda: ''
    manager._requestOidcConfiguration = lambda: (
        {},
        'https://id.formula1.com/as/token'
    )
    refresh_requests = []
    manager._requestRefreshToken = lambda token, endpoint: refresh_requests.append(
        (token, endpoint)
    )

    manager.refreshSession()

    assert refresh_requests == [
        ('profile-refresh-token', 'https://id.formula1.com/as/token')
    ]


def test_get_session_refreshes_expiring_access_token():
    manager = AccountManager.__new__(AccountManager)
    manager.access_token = 'expiring-access-token'
    manager.session = SessionStub()
    refreshed = []
    manager._accessTokenIsFresh = lambda token: False
    manager.refreshSession = lambda: refreshed.append(True)

    assert manager.getSession() is manager.session
    assert refreshed == [True]


def test_entitlement_failure_includes_http_status_and_service_reason():
    manager = AccountManager.__new__(AccountManager)
    manager.session = SessionStub()
    manager.session.responses = [
        ResponseStub(403, {
            'resultCode': 'FORBIDDEN',
            'errorDescription': 'Entitlement access denied'
        })
    ]
    manager.access_token = 'access-token'
    manager.ascendon_token = 'ascendon-token'
    manager.session_id = 'WEB-test'

    try:
        manager._requestEntitlementToken()
        assert False, 'Expected entitlement request to fail'
    except ValueError as error:
        assert str(error) == (
            'Unable to retrieve F1 TV entitlement '
            '(HTTP 403, FORBIDDEN: Entitlement access denied).'
        )
