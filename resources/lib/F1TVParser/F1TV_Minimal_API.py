try:
    from . import AccountManager
except ImportError:
    import AccountManager
import json
import xbmc
import os
import requests
try:
    from urllib.parse import urlencode, urlparse
except ImportError:
    from urlparse import urlparse
    from urllib import urlencode
import time
from datetime import datetime
import locale
import uuid
import re
import unicodedata

from resources.lib.kodicache import Cache, conditional_headers

string_types = (str,)


def _normalize_home_title(title):
    if not isinstance(title, string_types):
        return ''
    normalized = unicodedata.normalize('NFKD', title.lower())
    normalized = ''.join(
        character for character in normalized
        if not unicodedata.combining(character)
    )
    return re.sub(r'[^a-z0-9]+', '', normalized)


def _is_home_survey_title(title):
    return _normalize_home_title(title) in (
        'pesquisadaf1tv', 'f1tvpesquisa', 'f1tvsurvey',
        'f1tvsatisfaction', 'satisfaction'
    )


def _home_title_key(title):
    normalized = _normalize_home_title(title)
    aliases = {
        'documentaries': 'documentaries',
        'documentarios': 'documentaries',
        'shows': 'shows',
        'programas': 'shows',
        'mylist': 'mylist',
        'aminhalista': 'mylist',
        'minhalista': 'mylist'
    }
    return aliases.get(normalized, normalized)


def _is_search_title(title):
    if not isinstance(title, string_types):
        return False
    normalized = re.sub(r'[^a-z0-9]+', '', title.lower())
    return normalized in (
        'search', 'searchf1tv', 'pesquisa', 'pesquisanaf1tv',
        'procura', 'procuranaf1tv', 'procurar', 'procurarf1tv',
        'procurarnaf1tv'
    )


def _is_search_action(action):
    if not isinstance(action, dict):
        return False
    href = action.get('href')
    uri = action.get('uri')
    for value in (href, uri):
        if not isinstance(value, string_types):
            continue
        path = urlparse(value).path.rstrip('/').lower()
        if path == '/search' or '/page/search/' in path:
            return True
    return False

__MODERN_API_HEADERS__ = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0'
    ),
    'X-F1-Device-Info': (
        'device=web;screen=browser;os=windows;browser=edge;browserVersion=158;'
        'osVersion=11;appVersion=55.1.6;playerVersion=8.212.0;p=false;tms=1'
    )
}

def _extract_card_media(metadata):
    """Return the thumbnail and description of a menu/rail when present."""
    if not isinstance(metadata, dict):
        return {}
    media = {}
    picture = metadata.get('pictureUrl')
    if isinstance(picture, str) and picture.strip():
        media['picture'] = picture.strip()
    description = metadata.get('shortDescription') or metadata.get('longDescription')
    if isinstance(description, str) and description.strip():
        media['description'] = description.strip()
    return media


def find_manifest_url(value):
    """Find an MPD or manifest URL in a variable-shaped DASH response."""
    if isinstance(value, dict):
        for key in ('manifestUrl', 'manifestURL', 'mpdUrl', 'mpdURL'):
            manifest_url = value.get(key)
            if isinstance(manifest_url, string_types):
                return manifest_url
        generic_url = value.get('url')
        if isinstance(generic_url, string_types):
            lowered_url = generic_url.lower()
            if '.mpd' in lowered_url or 'manifest.dash' in lowered_url:
                return generic_url
        for nested in value.values():
            manifest_url = find_manifest_url(nested)
            if manifest_url:
                return manifest_url
    elif isinstance(value, list):
        for nested in value:
            manifest_url = find_manifest_url(nested)
            if manifest_url:
                return manifest_url
    return None


''' Parameters for different F1TV API calls'''
__TV_API_PARAMS__ = {"event-occurrence": {"fields_to_expand": "image_urls,sessionoccurrence_urls,sessionoccurrence_urls__image_urls",
                               "fields": "name,self,image_urls,sessionoccurrence_urls,official_name,start_date,end_date,"
                                         "sessionoccurrence_urls__session_name,sessionoccurrence_urls__self,"
                                         "sessionoccurrence_urls__image_urls,sessionoccurrence_urls__start_time,sessionoccurrence_urls__available_for_user,sessionoccurrence_urls__content_urls"},
                     "race-season": {"fields": "year,name,self,eventoccurrence_urls,eventoccurrence_urls__name,eventoccurrence_urls__start_date,"
                                          "eventoccurrence_urls__self,eventoccurrence_urls__image_urls,image_urls",
                                "fields_to_expand": "eventoccurrence_urls,eventoccurrence_urls__image_urls,image_urls"},
                     "session-occurrence": {"fields": "name,self,image_urls,status,channel_urls,start_time,content_urls,session_name",
                                 "fields_to_expand": "channel_urls,image_urls,content_urls,channel_urls__image_urls,content_urls__image_urls,channel_urls__driver_urls,channel_urls__driver_urls__image_urls"},
                     "circuit": {"fields": "name,self,eventoccurrence_urls,eventoccurrence_urls__name,eventoccurrence_urls__start_date,"
                                          "eventoccurrence_urls__self,eventoccurrence_urls__image_urls,eventoccurrence_urls__official_name",
                                "fields_to_expand": "eventoccurrence_urls,eventoccurrence_urls__image_urls"}
                     }

__TV_API_ENDPOINTS__ = {
    "home":"home",
    "seasons":"archive-filters/{year}",
    "season":"archive",
    "event":"video-collection/{event_uid}/sessions",
    "event_metadata":"event-occurrence/{event_uid}/",
    "session":"session-occurrence/{session_uid}/archive",
    "channel":"channels/{channel_uid}",
    "episode":"episodes/{episode_uid}",
    "episode_playback":"episodes/{episode_slug}/playback",
    "video-set":"video-set/{set_uid}",
    "viewings":"/api/viewings",
    "video_catalog":"/4.0/R/POR/WEB_DASH/ALL/CONTENT/VIDEO/{content_id}/PRO/2",
    "dash_feature_steering":"/3.0/R/POR/WEB_DASH/ALL/FEATURESTEERING/PRO/2",
    "hls_play":"/3.0/R/POR/WEB_HLS/ALL/CONTENT/PLAY",
    "home_menu":"/2.0/R/POR/WEB_DASH/ALL/MENU/PRO/2",
    "home_page":"/2.0/R/POR/WEB_DASH/ALL/PAGE/{page_id}/PRO/2",
    "search":"/2.0/R/POR/WEB_DASH/ALL/PAGE/SEARCH/VOD/PRO/2"
}


class F1TV_API:
    """ Main API Object - is used to retrieve API information """

    def callAPI(self, endpoint, method="GET", api_ver=2, params=None, data=None, headers=None):
     #   locale.setlocale(locale.LC_ALL, 'en_US')
        if int(api_ver) == 1:
            complete_url = 'https://f1tv.formula1.com' + endpoint
        elif int(api_ver) == 2:
            #complete_url = 'https://f1tv-api.formula1.com/agl/1.0/deu/en/all_devices/global/' + endpoint
            complete_url = 'https://f1tv-api.formula1.com/agl/1.0/gbr/en/all_devices/global/' + endpoint
        else:
            xbmc.log("Unable to make an API with invalid API version: {}".format(api_ver), xbmc.LOGERROR)
            return

        if method.upper() == 'GET':
            session = self.account_manager.getSession()
            if int(api_ver) == 1:
                session.headers['CorrelationId'] = 'WEB-{0}'.format(uuid.uuid4())
                session.headers.setdefault('Referer', 'https://f1tv.formula1.com/')
                session.headers.setdefault('Origin', 'https://f1tv.formula1.com')
                if (
                    endpoint.startswith('/4.0/R/POR/WEB_DASH/ALL/CONTENT/VIDEO/')
                    or endpoint in (
                        __TV_API_ENDPOINTS__['dash_feature_steering'],
                        __TV_API_ENDPOINTS__['hls_play']
                    )
                ):
                    session.headers.update(__MODERN_API_HEADERS__)
            # Check to see if we've cached the response
            with Cache() as c:
                if params:
                    url_with_parameters = "{complete_url}?{parameters}".format(complete_url=complete_url,
                                                                               parameters=urlencode(params))
                else:
                    url_with_parameters = complete_url
                cached = c.get(url_with_parameters)
                if cached:
                    # If we have a fresh cached version, return it.
                    if cached["fresh"]:
                        return json.loads(cached["blob"])
                    # otherwise append applicable "If-None-Match"/"If-Modified-Since" headers
                    self.account_manager.getSession().headers.update(conditional_headers(cached))
                # request a new version of the data
                r = session.get(complete_url, params=params, data=data, headers=headers)
                if r.status_code == 401:
                    xbmc.log(
                        'F1 TV API returned HTTP 401 for {}; refreshing the session once.'.format(
                            endpoint.split('?', 1)[0]
                        ),
                        xbmc.LOGWARNING
                    )
                    self.account_manager.refreshSession()
                    r = self.account_manager.getSession().get(
                        complete_url,
                        params=params,
                        data=data,
                        headers=headers
                    )
                if 200 == r.status_code:
                    # add the new data and headers to the cache
                    c.set(url_with_parameters, r.content, r.headers)
                    return r.json()
                if 304 == r.status_code:
                    # the data hasn't been modified so just touch the cache with the new headers
                    # and return the existing data
                    c.touch(url_with_parameters, r.headers)
                    return json.loads(cached["blob"])
                xbmc.log(
                    'F1 TV API request failed with HTTP {} for {}'.format(
                        r.status_code,
                        endpoint.split('?', 1)[0]
                    ),
                    xbmc.LOGWARNING
                )


        elif method.upper() == 'POST':
            session = self.account_manager.getSession()
            r = session.post(complete_url, params=params, data=data, headers=headers)
            if r.status_code == 401:
                xbmc.log(
                    'F1 TV API returned HTTP 401 for {}; refreshing the session once.'.format(
                        endpoint.split('?', 1)[0]
                    ),
                    xbmc.LOGWARNING
                )
                self.account_manager.refreshSession()
                r = self.account_manager.getSession().post(
                    complete_url,
                    params=params,
                    data=data,
                    headers=headers
                )
            if r.ok:
                return r.json()
            else:
                xbmc.log(
                    'F1 TV API request failed with HTTP {} for {}'.format(
                        r.status_code,
                        endpoint.split('?', 1)[0]
                    ),
                    xbmc.LOGWARNING
                )
                return
        else:
            return

    def getFields(self, url):
        for key in __TV_API_PARAMS__:
            if key in url:
                return __TV_API_PARAMS__[key]

    def __init__(self):
        """ Initialize by creating AccountManager object"""
        self.account_manager = AccountManager.AccountManager()

    def login(self, username, password):
        """ Log in with supplied credentials."""
        return self.account_manager.login(username, password)

    def getEpisodeStream(self,asset_url):
        """ Get M3U8 URL for Episode """
        post_data = {
            "asset_url":asset_url
        }
        viewing_json = self.callAPI(__TV_API_ENDPOINTS__['viewings'], api_ver=1, method='POST', data=json.dumps(post_data))
        return viewing_json["objects"][0]["tata"]["tokenised_url"]

    def getChannelStream(self,channel_url):
        post_data = {
            "channel_url":channel_url
        }
        viewing_json = self.callAPI(__TV_API_ENDPOINTS__['viewings'], api_ver=1, method='POST', data=json.dumps(post_data))
        return viewing_json["tokenised_url"]

    def getSessionMetadata(self,session_uid):
        """ Get Session Object from API by supplying uid """
        session = self.callAPI(__TV_API_ENDPOINTS__['session'].format(session_uid=session_uid))
        return session

    def getEvent(self, event_uid):
        """ Get Event object from API by supplying event_uid"""
        event = self.callAPI(__TV_API_ENDPOINTS__['event'].format(event_uid=event_uid))
        return event

    def getLiveEvent(self):
        """ Returns event_uid from API"""
        try:
            response = self.callAPI("home")
        except requests.exceptions.ConnectionError as error:
            xbmc.log(
                'Live event lookup failed; opening the home menu without the live event: {}'.format(error),
                xbmc.LOGWARNING
            )
            return None
        if not isinstance(response, dict):
            xbmc.log(
                'Live event lookup returned no home data; opening the home menu without the live event.',
                xbmc.LOGWARNING
            )
            return None
        try:
            elements = response['objects'][0]['items']
        except (KeyError, IndexError, TypeError):
            xbmc.log(
                'Live event lookup returned an unexpected home response; opening the home menu without the live event.',
                xbmc.LOGWARNING
            )
            return None
        for element in elements:
            if 'set_type_slug' in element['content_url']:
                if element['content_url']['set_type_slug'] == 'grand-prix-header':
                    return element['content_url']['items'][0]['content_url']['uid']
        return None

    def getSetMetadata(self,set_uid):
        """ Return Video-Set Object from API by supplying set_uid """
        return self.callAPI(__TV_API_ENDPOINTS__['video-set'].format(set_uid=set_uid))

    def getSeason(self, year_uid):
        """ Get Season object from API by supplying an url"""
        params={
            "race_season_url":year_uid
        }
        season = self.callAPI(__TV_API_ENDPOINTS__['season'], params=params)
        return season['objects']

    def getChannelMetadata(self,channel_uid):
        """ Get Channel object from API by supplying uid"""
        channel = self.callAPI(__TV_API_ENDPOINTS__['channel'].format(channel_uid=channel_uid))
        return channel

    def getEpisodeMetadata(self,episode_uid):
        """ Get Content object from API by supplying uid"""
        episode = self.callAPI(__TV_API_ENDPOINTS__['episode'].format(episode_uid=episode_uid))
        return episode

    def getEpisodePlaybackData(self,slug):
        """ Get extended content object from API by supplying uid"""
        episode_playback = self.callAPI(__TV_API_ENDPOINTS__['episode_playback'].format(episode_slug=slug))
        return episode_playback['objects'][0]

    def getModernVideoCatalog(self, content_id):
        """Get current F1 TV content metadata from the DASH catalog endpoint."""
        endpoint = __TV_API_ENDPOINTS__['video_catalog'].format(content_id=content_id)
        response = self.callAPI(endpoint, api_ver=1)
        if not isinstance(response, dict):
            return None
        return response.get('resultObj')

    def getDashFeatureSteering(self, content_id, tech_pack="F1_FER", video_type="FER", obc="true", extra_headers=None):
        """Get DASH feature steering data for a content item."""
        params = {
            "techPack": tech_pack,
            "obc": obc,
            "videoType": video_type,
            "contentId": str(content_id)
        }
        response = self.callAPI(
            __TV_API_ENDPOINTS__['dash_feature_steering'],
            api_ver=1,
            params=params,
            headers=extra_headers
        )
        if not isinstance(response, dict):
            return None
        return response.get('resultObj')

    def getModernPlayback(self, content_id, channel_id=None, extra_headers=None):
        """Get current HLS playback data and entitlement for a content item."""
        params = {
            "channelId": "" if channel_id is None else str(channel_id),
            "contentId": str(content_id),
            "player": "player_tm"
        }
        response = self.callAPI(
            __TV_API_ENDPOINTS__['hls_play'],
            api_ver=1,
            params=params,
            headers=extra_headers
        )
        if not isinstance(response, dict):
            return None
        return response.get('resultObj')

    def getModernManifest(self, content_id, channel_id=None):
        """Return (manifest_url, manifest_type, entitlement_token) for modern playback."""
        headers = {}
        catalog = self.getModernVideoCatalog(content_id)
        if isinstance(catalog, dict):
            steering = catalog.get('steering')
            if isinstance(steering, dict):
                tech_pack = catalog.get('techPack') or "F1_FER"
                video_type = ""
                containers = catalog.get('containers')
                if isinstance(containers, list) and containers:
                    metadata = containers[0].get('metadata', {})
                    video_type = metadata.get('videoType') or ""
                dash_result = self.getDashFeatureSteering(
                    content_id,
                    tech_pack=tech_pack,
                    video_type=video_type or "FER",
                    extra_headers=headers
                )
                if isinstance(dash_result, dict):
                    manifest_url = find_manifest_url(dash_result)
                    if isinstance(manifest_url, string_types):
                        return manifest_url, 'mpd', None

        playback = self.getModernPlayback(content_id, channel_id=channel_id)
        if not isinstance(playback, dict):
            return None, None, None

        entitlement_token = playback.get('entitlementToken')
        tme = playback.get('tme')
        if isinstance(tme, dict):
            for feed in tme.get('feeds', []):
                feed_url = feed.get('url')
                if isinstance(feed_url, string_types):
                    return feed_url, 'hls', entitlement_token
        return None, None, entitlement_token

    def getEventMetadata(self,event_uid):
        """ Get Event object from API by supplying event_uid"""
        event = self.callAPI(__TV_API_ENDPOINTS__['event_metadata'].format(event_uid=event_uid))
        return event

    def getSeasons(self):
        """ Get all season urls that are available at API"""
        #test with macOS
        now = datetime.now()
        current_year = now.year
        seasons = self.callAPI(__TV_API_ENDPOINTS__['seasons'].format(year=current_year+1))
        return seasons['objects']

    def getCircuits(self):
        """ Get all Circuit urls that are available at API"""
        circuits = self.callAPI("/api/circuit/", api_ver=1, params={"fields": "name,eventoccurrence_urls,self"})
        return circuits

    def getCircuit(self, url):
        """ Get Circuit object from API by supplying an url"""
        circuit = self.callAPI(url, api_ver=1, params=__TV_API_PARAMS__["circuit"])
        return circuit

    def getF2(self):
        f2 = self.callAPI("/api/sets/coll_4440e712d31d42fb95c9a2145ab4dac7")
        return f2

    def getSets(self):
        return self.getHomeRails()

    def getHomeRails(self, page_id=None):
        """Return the current F1 TV home page as displayable rails."""
        menu_links = []
        if page_id is None:
            menu = self.callAPI(__TV_API_ENDPOINTS__['home_menu'], api_ver=1)
            menu_result = menu.get('resultObj') if isinstance(menu, dict) else None
            menu_items = menu_result.get('containers', []) if isinstance(menu_result, dict) else []
            home_uri = None
            for item in menu_items:
                actions = item.get('actions', []) if isinstance(item, dict) else []
                metadata = item.get('metadata', {}) if isinstance(item, dict) else {}
                for action in actions:
                    if action.get('href') == '/' or metadata.get('label', '').lower() == 'home':
                        home_uri = action.get('uri')
                        break
                if home_uri:
                    break
            page_match = re.fullmatch(
                r'/2\.0/R/POR/WEB_DASH/ALL/PAGE/([0-9]+)/PRO/2',
                home_uri or ''
            )
            if not page_match:
                raise ValueError('F1 TV menu did not identify a valid home page.')
            page_id = page_match.group(1)

            for item in menu_items:
                if not isinstance(item, dict):
                    continue
                metadata = item.get('metadata')
                if not isinstance(metadata, dict):
                    continue
                title = metadata.get('label') or metadata.get('title')
                if not title:
                    continue
                actions = item.get('actions')
                if not isinstance(actions, list):
                    continue
                for action in actions:
                    if not isinstance(action, dict):
                        continue
                    action_uri = action.get('uri', '')
                    if not isinstance(action_uri, str):
                        continue
                    is_search = _is_search_action(action)
                    if is_search:
                        if not any(link.get('search') for link in menu_links):
                            menu_link = {
                                'id': str(item.get('id', '')),
                                'title': title,
                                'search': True
                            }
                            menu_link.update(_extract_card_media(metadata))
                            page_match = re.search(
                                r'/PAGE/([0-9]+)/PRO/2(?:\?.*)?$',
                                action_uri
                            )
                            if page_match:
                                menu_link['page_id'] = page_match.group(1)
                            menu_links.append(menu_link)
                        break
                    page_match = re.search(
                        r'/PAGE/([0-9]+)/PRO/2(?:\?.*)?$',
                        action_uri
                    )
                    if page_match and action_uri != home_uri:
                        menu_link = {
                            'id': str(item.get('id', '')),
                            'title': title,
                            'page_id': page_match.group(1)
                        }
                        menu_link.update(_extract_card_media(metadata))
                        menu_links.append(menu_link)
                        break

        if not str(page_id).isdigit():
            raise ValueError('F1 TV page identifier is invalid.')
        page = self.callAPI(
            __TV_API_ENDPOINTS__['home_page'].format(page_id=page_id),
            api_ver=1
        )
        page_result = page.get('resultObj') if isinstance(page, dict) else None
        containers = page_result.get('containers', []) if isinstance(page_result, dict) else []
        if not isinstance(containers, list):
            raise ValueError('F1 TV home page returned an invalid container list.')

        rails = []
        pending_title = ''
        for container in containers:
            if not isinstance(container, dict):
                continue
            metadata = container.get('metadata')
            if not isinstance(metadata, dict):
                metadata = {}
            retrieved = container.get('retrieveItems')
            retrieved_result = retrieved.get('resultObj') if isinstance(retrieved, dict) else None
            items = retrieved_result.get('containers', []) if isinstance(retrieved_result, dict) else []
            if not isinstance(items, list):
                items = []
            title = metadata.get('label') or container.get('title') or ''
            if title and not items:
                pending_title = title
            elif title and items:
                pending_title = ''
            elif items:
                title = pending_title
                pending_title = ''
            if title and items:
                rail = {
                    'id': str(container.get('id', '')),
                    'title': title,
                    'items': items
                }
                rail.update(_extract_card_media(metadata))
                rails.append(rail)
        search_rail = None
        filtered_rails = []
        for rail in rails:
            if _is_search_title(rail.get('title')):
                if search_rail is None:
                    search_rail = rail
                continue
            filtered_rails.append(rail)
        rails = filtered_rails
        if not any(link.get('search') for link in menu_links) and search_rail:
            menu_links.append({
                'id': search_rail['id'],
                'title': search_rail['title'],
                'search': True
            })
        items = []
        seen_titles = set()
        for item in menu_links + rails:
            title = item.get('title')
            if _is_home_survey_title(title):
                continue
            title_key = _home_title_key(title)
            if title_key in seen_titles:
                continue
            seen_titles.add(title_key)
            items.append(item)
        return items

    def getModernSearch(self, query):
        """Return video and page cards from the current F1 TV search endpoint."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError('A search term is required.')

        response = self.callAPI(
            __TV_API_ENDPOINTS__['search'],
            api_ver=1,
            params={'search': query.strip()}
        )
        result = response.get('resultObj') if isinstance(response, dict) else None
        containers = result.get('containers') if isinstance(result, dict) else None
        if not isinstance(containers, list):
            raise ValueError('F1 TV returned an invalid search response.')

        results = []
        for container in containers:
            if not isinstance(container, dict):
                continue
            retrieved = container.get('retrieveItems')
            if isinstance(retrieved, dict) and retrieved.get('handling') == 'usersearch':
                retrieved_result = retrieved.get('resultObj')
                items = retrieved_result.get('containers') if isinstance(retrieved_result, dict) else None
                if isinstance(items, list):
                    results.extend(item for item in items if isinstance(item, dict))
                continue
            metadata = container.get('metadata')
            if isinstance(metadata, dict) and (
                metadata.get('contentId') is not None or container.get('actions')
            ):
                results.append(container)
        return results

    def setLanguage(self, language):
        self.account_manager.session.headers['Accept-Language'] = "{}, en".format(language.upper())
