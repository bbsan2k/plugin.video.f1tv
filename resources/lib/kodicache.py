# -*- coding: utf-8 -*-

import hashlib
import json
import os
import time

import xbmcaddon
import xbmcvfs


def _profile_path():
    addon = xbmcaddon.Addon()
    return xbmcvfs.translatePath(addon.getAddonInfo('profile'))


def _ensure_directory(path):
    if not os.path.isdir(path):
        os.makedirs(path)


def conditional_headers(cached):
    headers = cached.get('headers', {}) if isinstance(cached, dict) else {}
    result = {}
    for name in headers:
        lower_name = name.lower()
        if lower_name == 'etag':
            result['If-None-Match'] = headers[name]
        elif lower_name == 'last-modified':
            result['If-Modified-Since'] = headers[name]
    return result


class Cache:
    def __init__(self):
        self.directory = os.path.join(_profile_path(), 'cache')
        _ensure_directory(self.directory)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def _path(self, key):
        digest = hashlib.sha256(key.encode('utf-8')).hexdigest()
        return os.path.join(self.directory, digest + '.json')

    def get(self, key):
        path = self._path(key)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as cache_file:
                cached = json.load(cache_file)
            cached['fresh'] = (time.time() - cached.get('timestamp', 0)) < 300
            return cached
        except (OSError, IOError, ValueError, TypeError):
            return None

    def set(self, key, blob, headers):
        path = self._path(key)
        if isinstance(blob, bytes):
            blob = blob.decode('utf-8', 'ignore')
        cached = {
            'timestamp': time.time(),
            'blob': blob if isinstance(blob, str) else json.dumps(blob),
            'headers': dict(headers)
        }
        try:
            with open(path, 'w', encoding='utf-8') as cache_file:
                json.dump(cached, cache_file)
        except (OSError, IOError, TypeError, ValueError):
            return

    def touch(self, key, headers):
        path = self._path(key)
        if not os.path.isfile(path):
            return
        try:
            with open(path, 'r', encoding='utf-8') as cache_file:
                cached = json.load(cache_file)
            cached['timestamp'] = time.time()
            cached['headers'] = dict(headers)
            with open(path, 'w', encoding='utf-8') as cache_file:
                json.dump(cached, cache_file)
        except (OSError, IOError, ValueError, TypeError):
            return


class Store:
    def __init__(self, uri):
        digest = hashlib.sha256(uri.encode('utf-8')).hexdigest()
        directory = os.path.join(_profile_path(), 'tokens')
        _ensure_directory(directory)
        self.path = os.path.join(directory, digest + '.json')

    def clear(self):
        try:
            if os.path.isfile(self.path):
                os.remove(self.path)
        except (OSError, IOError):
            return

    def append(self, value):
        values = self.retrieve()
        values.append(value)
        try:
            with open(self.path, 'w', encoding='utf-8') as store_file:
                json.dump(values, store_file)
        except (OSError, IOError, TypeError, ValueError):
            return

    def retrieve(self):
        if not os.path.isfile(self.path):
            return []
        try:
            with open(self.path, 'r', encoding='utf-8') as store_file:
                values = json.load(store_file)
            return values if isinstance(values, list) else []
        except (OSError, IOError, ValueError, TypeError):
            return []
