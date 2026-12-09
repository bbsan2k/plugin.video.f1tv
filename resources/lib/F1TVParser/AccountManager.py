import requests
import json
import os
import pyjwt as jwt
import re
import time
import webbrowser
import xbmc
import xbmcaddon
import xbmcgui
import base64
import hashlib
import secrets
import uuid
import xbmcvfs
from resources.lib.kodicache import Store

from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

# __ACCOUNT_API__='https://api.formula1.com/v1/account/'
# __ACCOUNT_CREATE_SESSION__=__ACCOUNT_API__+'Subscriber/CreateSession'
__ACCOUNT_API__='https://api.formula1.com/v2/account/'
__ACCOUNT_CREATE_SESSION__=__ACCOUNT_API__+'subscriber/authenticate/by-password'

__HEADER_CD_LANGUAGE__='de-DE'

__ACCOUNT_SOCIAL_AUTHENTICATE__="https://f1tv.formula1.com/api/social-authenticate/"
__ACCOUNT_IDENTITY_PROVIDER_URL__= "/api/identity-providers/iden_732298a17f9c458890a1877880d140f3/"

__OIDC_ISSUER__ = 'https://id.formula1.com/as'
__OIDC_CLIENT_ID__ = 'df7c78a7-b07c-4ec9-9e0e-9da2149e939f'
__OIDC_REDIRECT_URI__ = 'https://account.formula1.com/#//login/'
__OIDC_CONFIGURATION_URL__ = __OIDC_ISSUER__ + '/.well-known/openid-configuration'
__OIDC_FRONTEND_CONFIG_URL__ = 'https://account.formula1.com/scripts/main.min.js'
__OIDC_ACR_VALUES__ = 'df7178db6ded1b80e7c4a604cb5a122b'
__OIDC_SCOPE__ = 'openid profile f1tv_groups email address'
__OIDC_LANGUAGE__ = 'pt'
__OIDC_USER_AGENT__ = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36'
)
__OIDC_ACCEPT_LANGUAGE__ = 'pt-BR,pt;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6'
__OIDC_CLIENT_HINT_HEADERS__ = {
    'sec-ch-ua': '"Not_A Brand";v="99", "Chromium";v="158", "Google Chrome";v="158"',
    'sec-ch-ua-mobile': '?0',
    'sec-ch-ua-platform': '"Windows"'
}

class AccountManager:
    def decodeCachedToken(self, token):
        try:
            return jwt.decode(token, options={'verify_signature': False})
        except TypeError:
            return jwt.decode(token, verify=False)

    def _sessionFilePath(self):
        profile_path = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo('profile'))
        return os.path.join(profile_path, 'f1tv_session.json')

    def _loadSessionTokens(self):
        path = self._sessionFilePath()
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, 'r', encoding='utf-8') as session_file:
                session_data = json.load(session_file)
        except (OSError, IOError, ValueError):
            raise ValueError('Unable to read the F1 TV session file in the add-on profile.')
        if not isinstance(session_data, dict):
            raise ValueError('The F1 TV session file must contain a JSON object.')
        return session_data

    def _saveSessionTokens(self, access_token, refresh_token, expires_in):
        path = self._sessionFilePath()
        profile_path = os.path.dirname(path)
        try:
            if not os.path.isdir(profile_path):
                os.makedirs(profile_path)
            session_data = {
                'access_token': access_token,
                'refresh_token': refresh_token,
                'expires_at': time.time() + int(expires_in)
            }
            temporary_path = path + '.tmp'
            with open(temporary_path, 'w', encoding='utf-8') as session_file:
                json.dump(session_data, session_file)
            try:
                os.chmod(temporary_path, 0o600)
            except OSError:
                pass
            os.replace(temporary_path, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except (OSError, IOError, TypeError, ValueError):
            raise ValueError('Unable to save the F1 TV session file in the add-on profile.')

    def _configuredRefreshToken(self):
        return xbmcaddon.Addon().getSetting('refresh_token').strip()

    def _findNestedString(self, value, names):
        if isinstance(value, dict):
            for key, nested in value.items():
                if (
                    isinstance(key, str) and
                    key.lower().replace('_', '') in names
                ):
                    if isinstance(nested, str) and nested:
                        return nested
            for nested in value.values():
                found = self._findNestedString(nested, names)
                if found:
                    return found
        elif isinstance(value, list):
            for nested in value:
                found = self._findNestedString(nested, names)
                if found:
                    return found
        return None

    def _findNestedValue(self, value, names):
        if isinstance(value, dict):
            for key, nested in value.items():
                if (
                    isinstance(key, str) and
                    key.lower().replace('_', '') in names
                ):
                    return nested
            for nested in value.values():
                found = self._findNestedValue(nested, names)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for nested in value:
                found = self._findNestedValue(nested, names)
                if found is not None:
                    return found
        return None

    def _requestPasswordSession(self):
        username = getattr(self, 'username', '')
        password = getattr(self, 'password', '')
        if not username or not password:
            raise ValueError('Enter an F1 TV e-mail and password in add-on settings.')

        oidc_config, token_endpoint = self._requestOidcConfiguration()
        authorize_endpoint = oidc_config.get('authorization_endpoint')
        if (
            not isinstance(authorize_endpoint, str) or
            not isinstance(token_endpoint, str) or
            not authorize_endpoint or
            not token_endpoint
        ):
            raise ValueError('Account login configuration is incomplete.')

        authorize_target = urlparse(authorize_endpoint)
        if (
            authorize_target.scheme != 'https' or
            authorize_target.hostname != 'id.formula1.com' or
            authorize_target.port is not None or
            authorize_target.username is not None or
            authorize_target.password is not None
        ):
            raise ValueError('F1 TV returned an invalid authorization endpoint.')

        verifier_bytes = secrets.token_bytes(64)
        code_verifier = base64.urlsafe_b64encode(verifier_bytes).decode('ascii').rstrip('=')
        code_challenge = base64.urlsafe_b64encode(
            hashlib.sha256(code_verifier.encode('ascii')).digest()
        ).decode('ascii').rstrip('=')
        state = uuid.uuid4().hex
        nonce = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('ascii').rstrip('=')

        client_id, policy_id = self._requestDavinciConfiguration()
        authorize_params = {
            'client_id': client_id,
            'response_type': 'code',
            'response_mode': 'pi.flow',
            'scope': 'openid',
            'state': state,
            'nonce': nonce,
            'code_challenge': code_challenge,
            'code_challenge_method': 'S256',
            'acr_values': policy_id
        }
        authorize_url = '{}?{}'.format(authorize_endpoint, urlencode(authorize_params))
        ping_headers = dict(__OIDC_CLIENT_HINT_HEADERS__)
        ping_headers.update({
            'Accept': 'application/json',
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'Origin': 'https://account.formula1.com',
            'Referer': 'https://account.formula1.com/',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-site',
            'X-Requested-With': 'ping-sdk',
            'User-Agent': __OIDC_USER_AGENT__
        })
        authorize_response = self.session.get(authorize_url, headers=ping_headers)
        if not authorize_response.ok:
            self._raiseLoginFailure(
                'starting the direct identity-provider authorization',
                authorize_response
            )
        try:
            flow_data = authorize_response.json()
        except ValueError:
            raise ValueError('F1 TV returned an invalid authentication response.')
        try:
            submit_url = flow_data['_links']['next']['href']
            interaction_id = flow_data['interactionId']
            flow_id = flow_data['id']
            event_name = flow_data['eventName']
        except (KeyError, TypeError):
            raise ValueError('F1 TV returned an incomplete authentication flow.')
        if (
            not isinstance(submit_url, str) or
            not isinstance(interaction_id, str) or
            not interaction_id or
            not isinstance(flow_id, str) or
            not flow_id or
            not isinstance(event_name, str) or
            not event_name
        ):
            raise ValueError('F1 TV returned an incomplete authentication flow.')
        try:
            submit_target = urlparse(submit_url)
            submit_port = submit_target.port
        except ValueError:
            raise ValueError('F1 TV returned an invalid authentication URL.')
        if (
            submit_target.scheme != 'https' or
            submit_target.hostname != 'id.formula1.com' or
            submit_port is not None or
            submit_target.username is not None or
            submit_target.password is not None
        ):
            raise ValueError('F1 TV returned an invalid authentication URL.')

        flow_headers = dict(ping_headers)
        flow_headers.update({
            'Content-Type': 'application/json',
            'Referer': authorize_url,
            'X-Requested-With': 'ping-sdk',
            'interactionId': interaction_id
        })
        credential_response = self.session.post(
            submit_url,
            json={
                'id': flow_id,
                'eventName': event_name,
                'interactionId': interaction_id,
                'parameters': {
                    'eventType': 'submit',
                    'data': {
                        'actionKey': 'SIGNIN',
                        'formData': {
                            'username': username,
                            'password': password
                        }
                    }
                }
            },
            headers=flow_headers
        )
        try:
            credential_data = credential_response.json()
        except ValueError:
            raise ValueError('F1 TV returned an invalid credential response.')
        if not isinstance(credential_data, dict):
            raise ValueError('F1 TV returned an invalid credential response.')
        if not credential_response.ok or credential_data.get('status') != 'COMPLETED':
            raise ValueError('F1 TV rejected the direct-login credentials.')
        auth_response = credential_data.get('authorizeResponse')
        authorization_code = (
            auth_response.get('code') if isinstance(auth_response, dict) else None
        )
        callback_state = (
            auth_response.get('state') if isinstance(auth_response, dict) else None
        )
        if (
            not isinstance(authorization_code, str) or
            not authorization_code or
            callback_state != state
        ):
            raise ValueError(
                'F1 TV direct login response is missing a valid authorization code or state.'
            )

        token_headers = dict(__OIDC_CLIENT_HINT_HEADERS__)
        token_headers.update({
            'Accept': 'application/json',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'Origin': 'https://account.formula1.com',
            'Referer': 'https://account.formula1.com/',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-site',
            'User-Agent': __OIDC_USER_AGENT__
        })
        token_response = self.session.post(
            token_endpoint,
            data={
                'grant_type': 'authorization_code',
                'client_id': client_id,
                'code': authorization_code,
                'code_verifier': code_verifier
            },
            headers=token_headers
        )
        if not token_response.ok:
            raise ValueError(
                'F1 TV direct login could not exchange its authorization code (HTTP {}).'.format(
                    token_response.status_code
                )
            )
        try:
            token_data = token_response.json()
        except ValueError:
            raise ValueError('F1 TV returned an invalid token response.')
        self._acceptTokenResponse(token_data)

    def _requestDavinciConfiguration(self):
        frontend_headers = dict(__OIDC_CLIENT_HINT_HEADERS__)
        frontend_headers.update({
            'Accept': '*/*',
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'Referer': 'https://account.formula1.com/',
            'Sec-Fetch-Dest': 'script',
            'Sec-Fetch-Mode': 'no-cors',
            'Sec-Fetch-Site': 'same-origin',
            'User-Agent': __OIDC_USER_AGENT__
        })
        response = self.session.get(
            __OIDC_FRONTEND_CONFIG_URL__,
            headers=frontend_headers
        )
        if not response.ok:
            raise ValueError(
                'Unable to retrieve the F1 TV sign-in configuration (HTTP {}).'.format(
                    response.status_code
                )
            )

        frontend_config = getattr(response, 'text', '') or ''
        davinci_match = re.search(r'\bdavinci:\{([^}]*)\}', frontend_config)
        if not davinci_match:
            raise ValueError('The F1 TV sign-in configuration is invalid.')

        davinci_config = davinci_match.group(1)
        client_match = re.search(r'\bclientId:"([^"]+)"', davinci_config)
        policy_match = re.search(r'\bacrValues:"([^"]+)"', davinci_config)
        if not client_match or not policy_match:
            raise ValueError('The F1 TV sign-in configuration is incomplete.')
        return client_match.group(1), policy_match.group(1)

    def _accessTokenIsFresh(self, access_token, expires_at=None):
        if isinstance(expires_at, (int, float)):
            return expires_at - time.time() > 300
        try:
            expiration = self.decodeCachedToken(access_token).get('exp')
            return expiration - time.time() > 300
        except (jwt.InvalidTokenError, TypeError, ValueError, AttributeError):
            return False

    def _requestOidcConfiguration(self):
        configuration_headers = dict(__OIDC_CLIENT_HINT_HEADERS__)
        configuration_headers.update({
            'Accept': 'application/json',
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'Origin': 'https://account.formula1.com',
            'Referer': 'https://account.formula1.com/',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-site',
            'User-Agent': __OIDC_USER_AGENT__
        })
        response = self.session.get(
            __OIDC_CONFIGURATION_URL__,
            headers=configuration_headers
        )
        if not response.ok:
            raise ValueError('Unable to retrieve the F1 TV login configuration.')
        try:
            config = response.json()
        except ValueError:
            raise ValueError('The F1 TV login configuration is invalid.')
        token_endpoint = config.get('token_endpoint') if isinstance(config, dict) else None
        if not isinstance(token_endpoint, str) or not token_endpoint:
            raise ValueError('The F1 TV login configuration has no token endpoint.')
        token_target = urlparse(token_endpoint)
        if (
            token_target.scheme != 'https' or
            token_target.hostname != 'id.formula1.com' or
            token_target.port is not None or
            token_target.username is not None or
            token_target.password is not None
        ):
            raise ValueError('F1 TV returned an invalid token endpoint.')
        return config, token_endpoint

    def _acceptTokenResponse(self, token_data, previous_refresh_token=None):
        if not isinstance(token_data, dict):
            raise ValueError('F1 TV returned an invalid token response.')
        access_token = token_data.get('access_token')
        if not access_token:
            raise ValueError('F1 TV did not return an access token.')
        ascendon_token = self._extractAscendonToken(access_token)
        refresh_token = token_data.get('refresh_token') or previous_refresh_token
        expires_in = token_data.get('expires_in', 3600)
        try:
            expires_in = int(expires_in)
        except (TypeError, ValueError):
            expires_in = 3600

        self.access_token = access_token
        self.ascendon_token = ascendon_token
        self.refresh_token = refresh_token
        self.session.headers['AscendonToken'] = ascendon_token
        if refresh_token:
            self._saveSessionTokens(access_token, refresh_token, expires_in)
        self._cacheOidcToken(access_token)
        self._requestEntitlementToken()

    def _extractAscendonToken(self, access_token):
        try:
            claims = self.decodeCachedToken(access_token)
        except (jwt.InvalidTokenError, TypeError, ValueError):
            raise ValueError('F1 TV returned an invalid access token.')
        ascendon_token = claims.get('subscriptionToken') if isinstance(claims, dict) else None
        if not isinstance(ascendon_token, str) or not ascendon_token:
            raise ValueError('F1 TV access token did not include a subscription token.')
        return ascendon_token

    def _requestRefreshToken(self, refresh_token, token_endpoint):
        refresh_headers = {
            'Accept': 'application/json',
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'Content-Type': 'application/x-www-form-urlencoded',
            'Origin': 'https://account.formula1.com',
            'Referer': 'https://account.formula1.com/',
            'User-Agent': __OIDC_USER_AGENT__,
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-site'
        }
        refresh_headers.update(__OIDC_CLIENT_HINT_HEADERS__)
        response = self.session.post(
            token_endpoint,
            data={
                'grant_type': 'refresh_token',
                'client_id': __OIDC_CLIENT_ID__,
                'refresh_token': refresh_token
            },
            headers=refresh_headers
        )
        try:
            token_data = response.json()
        except ValueError:
            raise ValueError(
                'F1 TV returned an invalid refresh response (HTTP {}).'.format(
                    response.status_code
                )
            )
        if not isinstance(token_data, dict):
            raise ValueError('F1 TV returned an invalid refresh response.')
        if not response.ok:
            error = token_data.get('error') if isinstance(token_data, dict) else None
            description = token_data.get('error_description') if isinstance(token_data, dict) else None
            if error == 'invalid_grant':
                if getattr(self, 'username', None) and getattr(self, 'password', None):
                    self._requestPasswordSession()
                    return
                raise ValueError(
                    'F1 TV rejected the saved refresh token. Replace it in add-on settings '
                    'or session.json, then sign in again.'
                )
            detail = ': {}'.format(error) if error else ''
            if description:
                detail += ' - {}'.format(description.replace('\n', ' ')[:200])
            raise ValueError(
                'F1 TV session refresh failed (HTTP {}{}).'.format(
                    response.status_code,
                    detail
                )
            )
        self._acceptTokenResponse(token_data, refresh_token)

    def refreshSession(self):
        """Refresh the current session after an API rejects its credentials."""
        if getattr(self, '_refreshing_session', False):
            return
        self._refreshing_session = True
        try:
            stored_session = self._loadSessionTokens()
            refresh_token = (
                getattr(self, 'refresh_token', None) or
                stored_session.get('refresh_token') or
                self._configuredRefreshToken()
            )
            if refresh_token:
                _, token_endpoint = self._requestOidcConfiguration()
                self._requestRefreshToken(refresh_token, token_endpoint)
            elif getattr(self, 'username', None) and getattr(self, 'password', None):
                self._requestPasswordSession()
            else:
                self.__requestSessionToken()
        finally:
            self._refreshing_session = False

    def exteractSessionData(self):
        config_response = self.session.get('https://f1tv.formula1.com/config')
        if config_response.ok:
            try:
                config = config_response.json()
                authentication = config.get('authentication', {})
                apikey = authentication.get('apiKey')
                system_id = authentication.get('systemID')
                distribution_channel = authentication.get('distributionChannel')
                device_type = authentication.get('deviceType')
                if apikey:
                    self.auth_headers['apikey'] = apikey
                if system_id:
                    self.auth_headers['cd-systemid'] = system_id
                if distribution_channel:
                    self.auth_headers['cd-distributionchannel'] = distribution_channel
                if device_type is not None:
                    self.auth_headers['cd-devicetype'] = str(device_type)
                if apikey and system_id:
                    return apikey, system_id
            except (ValueError, TypeError, KeyError):
                pass

        env_url = 'https://static.formula1.com/account/2.0.51/config/env.config.json'
        env_response = self.session.get(env_url)
        if env_response.ok:
            try:
                env = env_response.json()
                apikey = env.get('channelId')
                system_id = env.get('CD-SystemId') or env.get('systemId')
                if apikey:
                    self.auth_headers['apikey'] = apikey
                if system_id:
                    self.auth_headers['cd-systemid'] = system_id
                if apikey and system_id:
                    return apikey, system_id
            except (ValueError, TypeError, KeyError):
                pass

        return self.auth_headers.get('apikey', ''), self.auth_headers.get('cd-systemid', '')

    def _raiseLoginFailure(self, step, response=None):
        status = ''
        provider_code = None
        if response is not None:
            status = ' (HTTP {})'.format(response.status_code)
            try:
                error_data = response.json()
            except ValueError:
                error_data = None
            if isinstance(error_data, dict):
                for key in ('error', 'errorCode', 'error_code', 'code', 'resultCode'):
                    value = error_data.get(key)
                    if (
                        isinstance(value, str) and
                        re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', value)
                    ):
                        provider_code = value
                        break
        if provider_code:
            status = status[:-1] + ', provider code {})'.format(provider_code)
        raise ValueError(
            'F1 TV sign-in failed while {}{}. Check the sign-in and retry.'.format(
                step, status
            )
        )

    def __requestSessionToken(self):
        verifier_bytes = secrets.token_bytes(64)
        code_verifier = base64.urlsafe_b64encode(verifier_bytes).decode('ascii').rstrip('=')
        code_challenge = base64.urlsafe_b64encode(
            hashlib.sha256(code_verifier.encode('ascii')).digest()
        ).decode('ascii').rstrip('=')
        state = uuid.uuid4().hex
        nonce = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode('ascii').rstrip('=')

        oidc_config, token_endpoint = self._requestOidcConfiguration()
        authorize_endpoint = oidc_config.get('authorization_endpoint')
        if not authorize_endpoint or not token_endpoint:
            raise ValueError('Account login configuration is incomplete.')
        authorize_target = urlparse(authorize_endpoint)
        if (
            authorize_target.scheme != 'https' or
            authorize_target.hostname != 'id.formula1.com' or
            authorize_target.username is not None or
            authorize_target.password is not None
        ):
            raise ValueError('F1 TV returned an invalid authorization endpoint.')

        authorize_params = {
            'client_id': __OIDC_CLIENT_ID__,
            'redirect_uri': __OIDC_REDIRECT_URI__,
            'response_type': 'code',
            'scope': __OIDC_SCOPE__,
            'state': state,
            'nonce': nonce,
            'code_challenge': code_challenge,
            'code_challenge_method': 'S256',
            'acr_values': __OIDC_ACR_VALUES__,
            'journey': 'login',
            'ch': 'TVWB',
            'language': __OIDC_LANGUAGE__
        }
        authorize_url = '{}?{}'.format(authorize_endpoint, urlencode(authorize_params))
        addon = xbmcaddon.Addon()
        dialog = xbmcgui.Dialog()
        dialog.ok(
            addon.getLocalizedString(40008),
            addon.getLocalizedString(40009)
        )
        if not webbrowser.open(authorize_url, new=2):
            raise ValueError('Unable to open the system browser for F1 TV sign-in.')

        callback_url = dialog.input(addon.getLocalizedString(40010))
        if not callback_url:
            raise ValueError('F1 TV browser sign-in was cancelled before returning to Kodi.')
        callback = urlparse(callback_url.strip())
        if (
            callback.scheme != 'https' or
            callback.hostname != 'account.formula1.com' or
            callback.username is not None or
            callback.password is not None
        ):
            raise ValueError('F1 TV returned an invalid browser callback URL.')

        callback_params = parse_qs(callback.query)
        fragment = callback.fragment
        if '?' in fragment:
            fragment = fragment.split('?', 1)[1]
        else:
            fragment = fragment.lstrip('/?')
        fragment_params = parse_qs(fragment)
        for key in ('code', 'state', 'error'):
            if not callback_params.get(key) and fragment_params.get(key):
                callback_params[key] = fragment_params[key]

        oauth_error = callback_params.get('error', [None])[0]
        if oauth_error:
            safe_error = (
                oauth_error
                if re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', oauth_error)
                else 'unknown_error'
            )
            raise ValueError('F1 TV browser sign-in was rejected ({})'.format(safe_error))

        authorization_code = callback_params.get('code', [None])[0]
        callback_state = callback_params.get('state', [None])[0]
        if not authorization_code or callback_state != state:
            raise ValueError(
                'F1 TV browser callback is missing a valid authorization code or state.'
            )

        token_headers = {
            'Accept': 'application/json',
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'Content-Type': 'application/x-www-form-urlencoded',
            'Origin': 'https://account.formula1.com',
            'Referer': 'https://account.formula1.com/',
            'User-Agent': __OIDC_USER_AGENT__,
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-site'
        }
        token_headers.update(__OIDC_CLIENT_HINT_HEADERS__)
        token_response = self.session.post(
            token_endpoint,
            data={
                'grant_type': 'authorization_code',
                'client_id': __OIDC_CLIENT_ID__,
                'code': authorization_code,
                'redirect_uri': __OIDC_REDIRECT_URI__,
                'code_verifier': code_verifier
            },
            headers=token_headers
        )
        if not token_response.ok:
            self._raiseLoginFailure(
                'exchanging the browser authorization code',
                token_response
            )
        try:
            token_data = token_response.json()
        except ValueError:
            self._raiseLoginFailure('reading the token response', token_response)
        self._acceptTokenResponse(token_data, getattr(self, 'refresh_token', None))
        webbrowser.open('https://f1tv.formula1.com/', new=0)

    def _cacheOidcToken(self, access_token):
        try:
            store = Store("app://tokens/oidc/{username}".format(username=self.username))
            store.clear()
            store.append(access_token)
        except (OSError, IOError, ValueError, TypeError):
            pass

    def _loadCachedOidcToken(self):
        try:
            store = Store("app://tokens/oidc/{username}".format(username=self.username))
            tokens = store.retrieve()
            if tokens:
                for token in tokens:
                    payload = self.decodeCachedToken(token)
                    expiration = datetime.fromtimestamp(payload['exp'])
                    if expiration - datetime.now() > timedelta(minutes=60):
                        return token
        except (OSError, IOError, ValueError, TypeError, KeyError):
            pass
        return None

    def _requestEntitlementToken(self):
        if not getattr(self, 'ascendon_token', None):
            if not getattr(self, 'access_token', None):
                return
            self.ascendon_token = self._extractAscendonToken(self.access_token)
        correlation_id = 'WEB-{0}'.format(uuid.uuid4())
        entitlement_headers = {
            'AscendonToken': self.ascendon_token,
            'SessionId': self.session_id,
            'CorrelationId': correlation_id,
            'Accept': 'application/json'
        }
        response = self.session.get(
            'https://f1tv.formula1.com/2.0/R/POR/WEB_DASH/ALL/USER/ENTITLEMENT',
            headers=entitlement_headers
        )
        if response.status_code == 401 and not getattr(self, '_refreshing_session', False):
            self.refreshSession()
            return
        if not response.ok:
            try:
                error_data = response.json()
            except ValueError:
                error_data = {}
            if not isinstance(error_data, dict):
                error_data = {}
            result_code = error_data.get('resultCode')
            description = error_data.get('errorDescription') or error_data.get('message')
            detail = str(result_code) if result_code else ''
            if description:
                description = str(description).replace('\n', ' ').replace('\r', ' ')[:180]
                detail = '{}: {}'.format(detail, description) if detail else description
            raise ValueError(
                'Unable to retrieve F1 TV entitlement (HTTP {}{}).'.format(
                    response.status_code,
                    ', {}'.format(detail) if detail else ''
                )
            )
        try:
            data = response.json()
        except ValueError:
            raise ValueError('F1 TV returned an invalid entitlement response.')
        result = data.get('resultObj') if isinstance(data, dict) else None
        entitlement_token = result.get('entitlementToken') if isinstance(result, dict) else None
        if not entitlement_token:
            raise ValueError('F1 TV entitlement response is incomplete.')
        try:
            entitlement_payload = self.decodeCachedToken(entitlement_token)
            subscription_status = entitlement_payload.get('SubscriptionStatus')
            if subscription_status is not None and subscription_status.lower() != 'active':
                raise ValueError('Subscription is not active.')
        except (jwt.InvalidTokenError, KeyError, AttributeError, TypeError, ValueError):
            if 'SubscriptionStatus' in locals():
                raise

        self.entitlement_token = entitlement_token
        self.session.headers['AscendonToken'] = self.ascendon_token
        self.session.headers['EntitlementToken'] = entitlement_token
        self.session.headers['SessionId'] = self.session_id

    def __createSession__(self):
        stored_session = self._loadSessionTokens()
        refresh_token = stored_session.get('refresh_token') or self._configuredRefreshToken()
        if refresh_token:
            access_token = stored_session.get('access_token')
            expires_at = stored_session.get('expires_at')
            self.refresh_token = refresh_token
            if access_token and self._accessTokenIsFresh(access_token, expires_at):
                self.access_token = access_token
                try:
                    self.ascendon_token = self._extractAscendonToken(access_token)
                except ValueError:
                    self.ascendon_token = access_token
                self._requestEntitlementToken()
                return

            _, token_endpoint = self._requestOidcConfiguration()
            self._requestRefreshToken(refresh_token, token_endpoint)
            return

        direct_token = stored_session.get('access_token')
        direct_expires_at = stored_session.get('expires_at')
        if direct_token and self._accessTokenIsFresh(direct_token, direct_expires_at):
            self.access_token = direct_token
            try:
                self.ascendon_token = self._extractAscendonToken(direct_token)
            except ValueError:
                self.ascendon_token = direct_token
            self._requestEntitlementToken()
            return

        if getattr(self, 'username', None) and getattr(self, 'password', None):
            self._requestPasswordSession()
            return

        cached_token = self._loadCachedOidcToken()
        if cached_token:
            self.access_token = cached_token
            self._requestEntitlementToken()

    def __init__(self):

        self.auth_headers = {"CD-Language": "de-DE",
                             "Content-Type": "application/json"}
        self.session = requests.session()
        self.session.headers.update({
            'Accept-Language': __OIDC_ACCEPT_LANGUAGE__,
            'User-Agent': __OIDC_USER_AGENT__
        })
        self.session_token = None
        self.access_token = None
        self.ascendon_token = None
        self.refresh_token = None
        self.entitlement_token = None
        self.session_id = 'WEB-{0}'.format(uuid.uuid4())

    def getSession(self):
        if self.access_token is None:
            self.__createSession__()
        elif not self._accessTokenIsFresh(self.access_token):
            self.refreshSession()

        return self.session

    def setSessionData(self, apikey, system_id):
        self.auth_headers['apikey'] = apikey
        self.auth_headers['cd-systemid'] = system_id
        self.auth_headers['User-Agent'] = "RaceControl"

    def login(self, username, password):
        self.username = username
        self.password = password
        return self.getSession()
