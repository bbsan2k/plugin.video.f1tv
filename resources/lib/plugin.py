

import sys
import os
from urllib.parse import parse_qsl, urlencode, urlparse
import xbmcgui
import xbmcaddon
import xbmcplugin
import xbmc
import xbmcvfs
from resources.lib.F1TVParser.F1TV_Minimal_API import F1TV_API
from datetime import datetime
import time
import requests
import re
import traceback


# Get the plugin url in plugin:// notation.
_url = sys.argv[0]
# Get the plugin handle as an integer number.
_handle = int(sys.argv[1])

_api_manager = F1TV_API()
_ADDON = xbmcaddon.Addon()

def fix_string(string_to_fix):
    return u' '.join(string_to_fix).strip()


F1TV_IMAGE_BASE = 'https://f1tv.formula1.com/image-resizer/image'


def _image_url(picture, width=640, height=360):
    """The API sends an image id in pictureUrl; Kodi needs a full URL."""
    if not isinstance(picture, str) or not picture.strip():
        return ''
    picture = picture.strip()
    if picture.lower().startswith(('http://', 'https://')):
        return picture
    return '{}/{}?w={}&h={}&q=HI&o=L'.format(
        F1TV_IMAGE_BASE, picture.lstrip('/'), width, height)


def _set_video_info(list_item, info):
    get_video_tag = getattr(list_item, 'getVideoInfoTag', None)
    if not callable(get_video_tag):
        list_item.setInfo('video', info)
        return
    video_tag = get_video_tag()
    if video_tag is None:
        list_item.setInfo('video', info)
        return

    fields = {
        'title': ('setTitle', str),
        'plot': ('setPlot', str),
        'year': ('setYear', int),
        'genre': ('setGenres', lambda value: [value] if isinstance(value, str) else value),
        'mediatype': ('setMediaType', str)
    }
    setters = []
    for key, (method_name, convert) in fields.items():
        value = info.get(key)
        if value is None:
            continue
        method = getattr(video_tag, method_name, None)
        if not callable(method):
            list_item.setInfo('video', info)
            return
        try:
            value = convert(value)
        except (TypeError, ValueError):
            if key == 'year':
                continue
            raise
        setters.append((method, value))

    for method, value in setters:
        method(value)


def get_url(**kwargs):
    """
    Create a URL for calling the plugin recursively from the given set of keyword arguments.
    :param kwargs: "argument=value" pairs
    :type kwargs: dict
    :return: plugin call URL
    :rtype: str
    """
    return '{0}?{1}'.format(_url, urlencode(kwargs))

def get_mainpage():
    try:
        rails = _api_manager.getHomeRails()
    except requests.exceptions.RequestException as error:
        xbmc.log('Unable to load F1 TV home page: {}'.format(error), xbmc.LOGERROR)
        xbmcgui.Dialog().notification(
            'F1 TV unavailable',
            'Could not load the current F1 TV home page.',
            xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'),
            5000
        )
        rails = []
    except ValueError as error:
        xbmc.log('Unable to load F1 TV home page: {}'.format(error), xbmc.LOGERROR)
        xbmcgui.Dialog().notification(
            'F1 TV unavailable',
            str(error),
            xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'),
            5000
        )
        rails = []

    _add_home_rails(rails)
    list_item = xbmcgui.ListItem(label="Settings")
    xbmcplugin.addDirectoryItem(_handle, get_url(action='settings'), list_item, True)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(_handle)


def _add_home_rails(rails, page_id=None):
    for rail in rails:
        title = rail['title']
        if rail.get('search'):
            title = _ADDON.getLocalizedString(40011) or 'Search F1 TV'
        list_item = xbmcgui.ListItem(label=title)
        if rail.get('search'):
            url = get_url(action='search_modern_content')
        elif rail.get('page_id'):
            url = get_url(
                action='list_modern_page',
                page_id=rail['page_id'],
                page_title=title
            )
        else:
            route_params = {
                'action': 'list_home_rail',
                'rail_id': rail['id'],
                'rail_title': title
            }
            if page_id is not None:
                route_params['page_id'] = page_id
            url = get_url(**route_params)
        xbmcplugin.addDirectoryItem(_handle, url, list_item, True)


def list_home_rail(rail_id, rail_title, page_id=None):
    source_page_id = page_id or rail_id.partition('_')[0]
    if source_page_id.isdigit():
        rails = _api_manager.getHomeRails(page_id=source_page_id)
    else:
        rails = _api_manager.getHomeRails()
    rail = next((item for item in rails if item['id'] == rail_id), None)
    if rail is None:
        raise ValueError('The selected F1 TV home section is no longer available.')

    xbmcplugin.setPluginCategory(_handle, rail_title)
    xbmcplugin.setContent(_handle, 'videos')
    _add_modern_cards(rail['items'])

    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(_handle)


def _add_modern_cards(cards):
    for card in cards:
        metadata = card.get('metadata')
        if not isinstance(metadata, dict):
            continue
        title = metadata.get('title') or metadata.get('label')
        if not title:
            continue

        content_id = metadata.get('contentId')
        content_type = metadata.get('contentType')
        actions = card.get('actions')
        action = actions[0] if isinstance(actions, list) and actions else {}
        action_uri = action.get('uri', '') if isinstance(action, dict) else ''
        page_match = (
            re.search(r'/PAGE/([0-9]+)/PRO/2(?:\?|$)', action_uri)
            if isinstance(action_uri, str) else None
        )
        emf_attributes = metadata.get('emfAttributes')
        embedded_page_id = (
            emf_attributes.get('PageID')
            if isinstance(emf_attributes, dict) else None
        )
        if embedded_page_id is not None and str(embedded_page_id).isdigit():
            page_id = str(embedded_page_id)
        else:
            page_id = page_match.group(1) if page_match else None
        is_video = content_type == 'VIDEO' and content_id is not None
        is_content_folder = (
            content_type in ('BUNDLE', 'GROUP_OF_BUNDLES') and
            content_id is not None
        )
        if not is_video and not page_id and not is_content_folder:
            continue

        list_item = xbmcgui.ListItem(label=title)
        image = _image_url(metadata.get('pictureUrl'))
        if image:
            list_item.setArt({'thumb': image, 'icon': image, 'fanart': image})
        _set_video_info(list_item, {
            'title': title,
            'plot': metadata.get('shortDescription', ''),
            'year': metadata.get('year'),
            'genre': 'Motorsport',
            'mediatype': 'video'
        })

        if is_video:
            list_item.setProperty('IsPlayable', 'true')
            url = get_url(action='playModernContent', content_id=content_id)
            is_folder = False
        elif page_id:
            url = get_url(
                action='list_modern_page',
                page_id=page_id,
                page_title=title
            )
            is_folder = True
        else:
            url = get_url(
                action='list_modern_content',
                content_id=content_id,
                content_title=title
            )
            is_folder = True
        xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)


def list_modern_content(content_id, content_title):
    xbmcplugin.setPluginCategory(_handle, content_title)
    xbmcplugin.setContent(_handle, 'videos')
    catalog = _api_manager.getModernVideoCatalog(content_id)
    cards = []
    containers = catalog.get('containers') if isinstance(catalog, dict) else None
    if isinstance(containers, list):
        for container in containers:
            if not isinstance(container, dict):
                continue
            items = container.get('contentItems')
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                metadata = item.get('metadata')
                if not isinstance(metadata, dict):
                    continue
                cards.append({
                    'id': item.get('contentId'),
                    'metadata': metadata
                })
    _add_modern_cards(cards)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(_handle)


def list_modern_page(page_id, page_title):
    xbmcplugin.setPluginCategory(_handle, page_title)
    xbmcplugin.setContent(_handle, 'videos')
    rails = _api_manager.getHomeRails(page_id=page_id)
    year_match = re.search(r'\b(20\d{2})\b', page_title)
    is_current_season = (
        year_match is not None and
        int(year_match.group(1)) == datetime.now().year and
        ('season' in page_title.lower() or 'temporada' in page_title.lower())
    )
    if is_current_season:
        season_cards = []
        for rail in rails:
            title = rail.get('title')
            if isinstance(title, str) and title.strip().lower() == 'post-race':
                continue
            items = rail.get('items')
            if isinstance(items, list):
                season_cards.extend(items)
        _add_modern_cards(season_cards)
    else:
        _add_home_rails(rails, page_id=page_id)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(_handle)


def search_modern_content():
    search_title = _ADDON.getLocalizedString(40011) or 'Search F1 TV'
    query = xbmcgui.Dialog().input(search_title)
    if not isinstance(query, str) or not query.strip():
        xbmcplugin.endOfDirectory(_handle)
        return
    query = query.strip()

    try:
        results = _api_manager.getModernSearch(query)
    except requests.exceptions.RequestException as error:
        xbmc.log('Unable to search F1 TV content: {}'.format(error), xbmc.LOGERROR)
        xbmcgui.Dialog().notification(
            'F1 TV search unavailable',
            'Could not load search results.',
            xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'),
            5000
        )
        xbmcplugin.endOfDirectory(_handle)
        return
    except ValueError as error:
        xbmc.log('Unable to search F1 TV content: {}'.format(error), xbmc.LOGERROR)
        xbmcgui.Dialog().notification(
            'F1 TV search unavailable',
            str(error),
            xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'),
            5000
        )
        xbmcplugin.endOfDirectory(_handle)
        return

    xbmcplugin.setPluginCategory(
        _handle,
        '{}: {}'.format(search_title, query)
    )
    xbmcplugin.setContent(_handle, 'videos')
    _add_modern_cards(results)

    if not results:
        xbmcgui.Dialog().notification(
            'F1 TV search',
            'No results found for "{}".'.format(query),
            xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'),
            5000
        )
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(_handle)


def list_sets():
    xbmcplugin.setPluginCategory(_handle, 'F1 TV Home')
    _add_home_rails(_api_manager.getHomeRails())
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(_handle)

def list_set_content(set_uid,set_name):
    xbmcplugin.setPluginCategory(_handle, 'Sets')
    xbmcplugin.setContent(_handle, 'videos')
    set_metadata=_api_manager.getSetMetadata(set_uid=set_uid)
    for set_content in set_metadata['items']:
        episode_uid = set_content['content_url'].split('/')[3]
        episode=_api_manager.getEpisodeMetadata(episode_uid=episode_uid)
        list_episode(episode)
    #Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)

def list_episode(episode):
    thumb = ''
    for image in episode['image_urls']:
        thumb = image['url']
        break
    # Create a list item with a text label and a thumbnail image.
    list_item = xbmcgui.ListItem(label=episode['title'])

    list_item.setArt({'thumb': thumb,
                    'icon': thumb,
                    'fanart': thumb})

    _set_video_info(list_item, {'title': episode['title'],
                                'genre': "Motorsport",
                                'mediatype': 'video'})

    list_item.setProperty('IsPlayable', 'true')
    episode_slug=episode['slug']
    url = get_url(action='playEpisode', episode_slug=episode_slug)
    xbmcplugin.addDirectoryItem(_handle, url, list_item, False)

def list_seasons():
    # Set plugin category. It is displayed in some skins as the name
    # of the current section.
    xbmcplugin.setPluginCategory(_handle, 'Season Overview')
    # Set plugin content. It allows Kodi to select appropriate views
    # for this type of content.
    xbmcplugin.setContent(_handle, 'videos')
    # Get video categories
    season_list = _api_manager.getSeasons()

    for season in season_list:
        season_uid = season['uid']

        list_item = xbmcgui.ListItem(label=str(season['year']))

        _set_video_info(list_item, {'title': str(season['year']),
                                    'genre': "Motorsport",
                                    'mediatype': 'video'})

        url = get_url(action='list_season_events', season=season_uid, year=season['year'])

        is_folder = True
        # Add our item to the Kodi virtual folder listing if the season is not in the future
        if int(season['year']) <= datetime.now().year:
            xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)
    # Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)


def list_circuits():

    # Set plugin category. It is displayed in some skins as the name
    # of the current section.
    xbmcplugin.setPluginCategory(_handle, 'Circuits')
    # Set plugin content. It allows Kodi to select appropriate views
    # for this type of content.
    xbmcplugin.setContent(_handle, 'videos')
    # Get video categories
    circuits = _api_manager.getCircuits()['objects']

    for circuit in circuits:
        circuit_url = circuit['self']

        if len(circuit['eventoccurrence_urls']) == 0:
            continue
        list_item = xbmcgui.ListItem(label=circuit['name'])

        _set_video_info(list_item, {'title': circuit['name'],
                                    'genre': "Motorsport",
                                    'mediatype': 'video'})

        url = get_url(action='list_circuit_events', circuit=circuit_url, name=fix_string(circuit['name']))

        is_folder = True
        # Add our item to the Kodi virtual folder listing.
        xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)
    # Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_LABEL)
    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)


def list_season_events(season_uid, year):

    # Set plugin category. It is displayed in some skins as the name
    # of the current section.
    xbmcplugin.setPluginCategory(_handle, 'Season ' + str(year))
    # Set plugin content. It allows Kodi to select appropriate views
    # for this type of content.
    xbmcplugin.setContent(_handle, 'videos')
    # Get video categories
    season = _api_manager.getSeason(season_uid)
    round_counter = 1

    for event in season:
        event = _api_manager.getEventMetadata(event['uid'])

        if 'start_date' in event and event['start_date'] is not None:
            try:
                start_date = datetime.strptime(event['start_date'], "%Y-%m-%d")
            except TypeError:
                start_date = datetime(*(time.strptime(event['start_date'], "%Y-%m-%d")[0:6]))
            if start_date > datetime.today():
                continue
        if event['name'].strip().endswith('Grand Prix') or event['name'].strip() == 'Indianapolis 500':
            list_item = xbmcgui.ListItem(label="Round {:01d} - {}".format(round_counter, event['name']))
            round_counter += 1
        else:
            list_item = xbmcgui.ListItem(label=event['name'])
        thumb = ""
        for image in event['image_urls']:
            if image['type'] == "Thumbnail":
                thumb = image['url']
                break
        # Create a list item with a text label and a thumbnail image.

        list_item.setArt({'thumb': thumb,
                          'icon': thumb,
                          'fanart': thumb})

        _set_video_info(list_item, {'title': event['name'],
                                    'genre': "Motorsport",
                                    'mediatype': 'video'})

        url = get_url(action='list_sessions', event_uid=event['uid'], event_name=event['name'])

        is_folder = True
        # Add our item to the Kodi virtual folder listing.
        xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)


    # Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_LABEL)

    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)


def list_circuit_events(circuit_url, circuit_name):

    # Set plugin category. It is displayed in some skins as the name
    # of the current section.
    xbmcplugin.setPluginCategory(_handle, circuit_name)
    # Set plugin content. It allows Kodi to select appropriate views
    # for this type of content.
    xbmcplugin.setContent(_handle, 'videos')
    # Get video categories
    circuit = _api_manager.getCircuit(circuit_url)

    for event in circuit['eventoccurrence_urls']:

        if 'start_date' in event and event['start_date'] is not None:
            try:
                start_date = datetime.strptime(event['start_date'], "%Y-%m-%d")
            except TypeError:
                start_date = datetime(*(time.strptime(event['start_date'], "%Y-%m-%d")[0:6]))
            if start_date > datetime.today():
                continue

        list_item = xbmcgui.ListItem(label=event['official_name'])
        thumb = ""
        for image in event['image_urls']:
            if image['type'] == "Thumbnail":
                thumb = image['url']
                break
        # Create a list item with a text label and a thumbnail image.

        list_item.setArt({'thumb': thumb,
                          'icon': thumb,
                          'fanart': thumb})

        _set_video_info(list_item, {'title': event['official_name'],
                                    'genre': "Motorsport",
                                    'mediatype': 'video'})
        event_uid=event['self'].split('/')[3]
        url = get_url(action='list_sessions', event_uid=event_uid, event_name=event['name'])

        is_folder = True
        # Add our item to the Kodi virtual folder listing.
        xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)

    # Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_LABEL)

    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)

def list_sessions(event_uid, event_name):
    xbmc.log("{} - {}".format(event_name, event_uid), xbmc.LOGINFO)
    # Set plugin category. It is displayed in some skins as the name
    # of the current section.
    xbmcplugin.setPluginCategory(_handle, event_name)
    # Set plugin content. It allows Kodi to select appropriate views
    # for this type of content.
    xbmcplugin.setContent(_handle, 'videos')
    # Get video categories
    event = _api_manager.getEvent(event_uid=event_uid)

    for session_url in event['sessionoccurrence_urls']:
        session_uid = session_url.split('/')[3]
        session = _api_manager.getSessionMetadata(session_uid=session_uid)
        #if session['available_for_user'] is False and len(session['content_urls']) == 0:
        #    continue

        thumb = ""
        #for image in session['image_urls']:
        #    if image['type'] == "Thumbnail":
        #        thumb = image['url']
        #        break
        # Create a list item with a text label and a thumbnail image.
        list_item = xbmcgui.ListItem(label=session['name'])

        list_item.setArt({'thumb': thumb,
                          'icon': thumb,
                          'fanart': thumb})

        _set_video_info(list_item, {'title': session['name'],
                                    'genre': "Motorsport",
                                    'mediatype': 'video'})

        url = get_url(action='list_session_content', session_uid=session['uid'], session_name=session['name'])

        is_folder = True

        # Add our item to the Kodi virtual folder listing if the item is not upcoming
        if session['status'] != 'upcoming':
            xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)

    # Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_LABEL)
    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)


def list_session_content(session_uid, session_name):

    # Set plugin category. It is displayed in some skins as the name
    # of the current section.
    xbmcplugin.setPluginCategory(_handle, session_name)
    # Set plugin content. It allows Kodi to select appropriate views
    # for this type of content.
    xbmcplugin.setContent(_handle, 'videos')
    # Get video categories
    session = _api_manager.getSessionMetadata(session_uid=session_uid)

    for channel_url in session['channel_urls']:
        channel_uid = channel_url.split('/')[3]
        # Create a list item with a text label and a thumbnail image.
        channel = _api_manager.getChannelMetadata(channel_uid=channel_uid)
        thumb = ''
        for image in session['image_urls']:
            if image['type'] == 'Thumbnail':
                thumb = image['url']
                break
        try:
            if 'image_urls' in channel['driveroccurrence_urls'][0]:
                for image in channel['driveroccurrence_urls'][0]['image_urls']:
                    if image['image_type'] == 'Headshot':
                        thumb = image['url']
                        break
        except:
            pass
        name = channel['name'] if 'WIF' not in channel['name'] else session['session_name']
        list_item = xbmcgui.ListItem(label=name)

        list_item.setArt({'thumb': thumb,
                          'icon': thumb,
                          'fanart': thumb})

        _set_video_info(list_item, {'title': name,
                                    'genre': "Motorsport",
                                    'mediatype': 'video'})

        url = get_url(action='playChannel', channel_url=channel_url)

        list_item.setProperty('IsPlayable', 'true')

        is_folder = False
        # Add our item to the Kodi virtual folder listing.
        xbmcplugin.addDirectoryItem(_handle, url, list_item, is_folder)

    for episode_url in session['content_urls']:
        episode_uid = episode_url.split('/')[3]
        episode = _api_manager.getEpisodeMetadata(episode_uid=episode_uid)
        thumb = ''
        list_episode(episode=episode)
    # Add a sort method for the virtual folder items (alphabetically, ignore articles)
    xbmcplugin.addSortMethod(_handle, xbmcplugin.SORT_METHOD_UNSORTED)
    # Finish creating a virtual folder.
    xbmcplugin.endOfDirectory(_handle)


def getCorrectedM3U8(stream_url):
    r = requests.get(stream_url)
    parts = urlparse(stream_url)

    sub_path = ''
    for component in parts.path.split('/'):
        if 'm3u8' not in component:
            sub_path += component + '/'
    base_url = '{}://{}{}'.format(parts.scheme, parts.netloc, sub_path)

    path = os.path.join(xbmcvfs.translatePath('special://temp'), 'fixed_stream.m3u8')

    out_file = open(path, 'w+')
    if r.ok:
        content = r.content.decode('utf-8', 'ignore') if isinstance(r.content, bytes) else r.content
        if 'audio-aacl' in content:
            try:
                for line in content.splitlines():
                    out_line = ''
                    if line.startswith('#EXT-X-MEDIA:') and 'TYPE=CLOSED-CAPTIONS' not in line:
                        audio_group = re.findall('GROUP-ID=\"(.*?)\"', line)[0]
                        uri = re.findall('URI=\"(.*?)\"', line)[0]
                        corrected_uri= "{}{}".format(base_url, uri) if 'http' not in uri else uri
                        out_line = line.replace(uri, corrected_uri).replace(audio_group, 'AUDIO_1')
                    elif line.startswith('#EXT-X-STREAM-INF:'):
                        audio_group = re.findall('AUDIO=\"(.*?)\"', line)[0]
                        out_line = line.replace(audio_group, 'AUDIO_1')
                    elif not line.startswith('#'):
                        out_line = "{}{}".format(base_url, line) if 'http' not in line else line
                    else:
                        out_line = line
                    out_file.write(out_line+'\n')
            except IndexError:
                xbmc.log('Malformatted M3U8')
        else:
            path = stream_url
        xbmc.log(content, xbmc.LOGDEBUG)

    out_file.close()

    return path

def playVideo(stream_url):
    xbmc.log(stream_url, level=xbmc.LOGDEBUG)

    play_item = xbmcgui.ListItem(path=getCorrectedM3U8(stream_url=stream_url))
    xbmcplugin.setResolvedUrl(_handle, True, listitem=play_item)

def playAdaptiveStream(stream_url, manifest_type='hls', entitlement_token=None):
    if not stream_url:
        xbmcgui.Dialog().notification('Playback unavailable', 'The current playback URL was not returned.', xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'), 5000)
        xbmcplugin.setResolvedUrl(_handle, False, xbmcgui.ListItem())
        return

    play_item = xbmcgui.ListItem(path=stream_url)
    play_item.setProperty('IsPlayable', 'true')
    play_item.setProperty('inputstream', 'inputstream.adaptive')

    if manifest_type.lower() == 'mpd':
        license_url = _ADDON.getSetting('license_url').strip()
        license_api_key = _ADDON.getSetting('license_api_key').strip()
        if not license_url:
            license_url = 'https://v3.license.tiled.media/renew'
        license_key = license_url + '|Referer=https://f1tv.formula1.com/&Origin=https://f1tv.formula1.com'
        if license_api_key:
            license_key += '&X-API-Key=' + license_api_key
        license_key += '|R{SSM}|JBlicense'
        play_item.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
        play_item.setProperty('inputstream.adaptive.license_key', license_key)

    if entitlement_token:
        play_item.setProperty('inputstream.adaptive.stream_headers',
                              'X-Entitlement-Token=' + entitlement_token)

    xbmcplugin.setResolvedUrl(_handle, True, listitem=play_item)

def playModernContent(content_id, channel_id=None):
    lookup_started = time.time()
    try:
        stream_url, manifest_type, entitlement_token = _api_manager.getModernManifest(
            content_id=content_id,
            channel_id=channel_id
        )
    finally:
        xbmc.log(
            'F1 TV playback manifest lookup took {:.3f}s.'.format(
                time.time() - lookup_started
            ),
            xbmc.LOGDEBUG
        )
    if manifest_type == 'mpd':
        playAdaptiveStream(stream_url, 'mpd', entitlement_token)
    elif manifest_type == 'hls':
        playAdaptiveStream(stream_url, 'hls', entitlement_token)
    else:
        xbmcgui.Dialog().notification('Playback unavailable', 'No supported manifest was returned.', xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'), 5000)
        xbmcplugin.setResolvedUrl(_handle, False, xbmcgui.ListItem())

def playEpisode(episode_slug):
    extended_episode = _api_manager.getEpisodePlaybackData(slug=episode_slug)
    asset_url = extended_episode['items'][0]['self']
    stream_url = _api_manager.getEpisodeStream(asset_url=asset_url)
    playVideo(stream_url=stream_url)

def playChannel(channel_url):
    stream_url= _api_manager.getChannelStream(channel_url=channel_url)
    playVideo(stream_url=stream_url)


def router(paramstring):
    """
    Router function that calls other functions
    depending on the provided paramstring
    :param paramstring: URL encoded plugin paramstring
    :type paramstring: str
    """
    # Parse a URL-encoded paramstring to the dictionary of
    # {<parameter>: <value>} elements
    params = dict(parse_qsl(paramstring))
    # Check the parameters passed to the plugin
    if params:
        if params['action'] == 'list_seasons':
            # List all seasons
            list_seasons()
        elif params['action'] == 'list_circuits':
            # List all seasons
            list_circuits()
        elif params['action'] == 'list_sets':
            list_sets()
        elif params['action'] == 'list_home_rail':
            list_home_rail(params['rail_id'], params['rail_title'], params.get('page_id'))
        elif params['action'] == 'list_modern_page':
            list_modern_page(params['page_id'], params['page_title'])
        elif params['action'] == 'list_modern_content':
            list_modern_content(params['content_id'], params['content_title'])
        elif params['action'] == 'search_modern_content':
            search_modern_content()
        elif params['action'] == 'list_season_events':
            # Display the list of videos in a provided category.
            list_season_events(params['season'], params['year'])
        elif params['action'] == 'list_circuit_events':
            # Display the list of videos in a provided category.
            list_circuit_events(params['circuit'], params['name'])
        elif params['action'] == 'list_sessions':
            # Play a video from a provided URL.
            list_sessions(params['event_uid'], params['event_name'])
        elif params['action'] == 'list_session_content':
            # Play a video from a provided URL.
            list_session_content(params['session_uid'], params['session_name'])
        elif params['action'] == 'list_set_content':
            list_set_content(set_uid=params['set_uid'],set_name=params['set_name'])
        elif params['action'] == 'playEpisode':
            playEpisode(params['episode_slug'])
        elif params['action'] == 'playChannel':
            playChannel(params['channel_url'])
        elif params['action'] == 'playModernContent':
            channel_id = params.get('channel_id')
            playModernContent(params['content_id'], channel_id)
        elif params['action'] == 'settings':
            _ADDON.openSettings()
        else:
            # If the provided paramstring does not contain a supported action
            # we raise an exception. This helps to catch coding errors,
            # e.g. typos in action names.
            raise ValueError('Invalid paramstring: {0}!'.format(paramstring))
    else:
        get_mainpage()
        # If the plugin is called from Kodi UI without any parameters,
        # display the list of video categories


def run():
    _api_manager.setLanguage(xbmc.getLanguage(format=xbmc.ISO_639_1))

    try:
        username = _ADDON.getSetting('username').strip()
        password = _ADDON.getSetting('password').strip()
        if not username:
            username = xbmcgui.Dialog().input('F1 TV e-mail')
            if username:
                username = username.strip()
                _ADDON.setSetting('username', username)
        if not password:
            password = xbmcgui.Dialog().input('F1 TV password')
            if password:
                _ADDON.setSetting('password', password)
        if not username or not password:
            raise ValueError('F1 TV e-mail and password are required.')

        if _ADDON.getSetting('apikey') == '' or _ADDON.getSetting('system_id') == '':
            apikey, system_id = _api_manager.account_manager.exteractSessionData()
            _ADDON.setSetting('apikey', apikey)
            _ADDON.setSetting('system_id', system_id)
        else:
            _api_manager.account_manager.setSessionData(
                _ADDON.getSetting('apikey'),
                _ADDON.getSetting('system_id')
            )
        _api_manager.login(username, password)
    except (ValueError, requests.exceptions.RequestException) as error:
        error_message = str(error)
        xbmc.log(error_message, xbmc.LOGERROR)
        xbmc.log(
            'F1 TV sign-in traceback ({}):\n{}'.format(
                type(error).__name__,
                ''.join(traceback.format_tb(error.__traceback__))
            ),
            xbmc.LOGERROR
        )
        xbmcgui.Dialog().notification(
            'F1 TV sign-in failed',
            error_message,
            xbmcvfs.translatePath('special://home/addons/plugin.video.f1tv/icon.png'),
            8000
        )
        list_item = xbmcgui.ListItem(label="Settings")
        xbmcplugin.addDirectoryItem(_handle, get_url(action='settings'), list_item, True)
        xbmcplugin.endOfDirectory(_handle)
        return
    router(sys.argv[2][1:])
