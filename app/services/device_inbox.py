"""Private installation inbox, independent of Supporter entitlement checks."""
import json
import threading
import urllib.error
import urllib.request
import uuid
from contextlib import closing

from .usage_telemetry import APP_VERSION, UsageClient
from .supporter_client import ProtectedStore, SupporterClient, SupporterError, _NoRedirect
from .app_notifications import clean_notifications, notification_items


class DeviceInboxClient:
    def __init__(self, endpoint=None, *, store=None, transport=None, identity_client=None):
        self.endpoint = SupporterClient(endpoint=endpoint).endpoint
        self.store = store or ProtectedStore(ProtectedStore().folder / 'device-inbox')
        self.transport = transport or self._request
        self.identity_client = identity_client or UsageClient()
        self._lock = threading.RLock()

    def _identity(self):
        # Share the installation shown in Admin analytics; never regenerate its ID.
        with closing(self.identity_client._db(self.endpoint)) as db, db:
            db.execute("INSERT OR IGNORE INTO identity VALUES('token',?)", (str(uuid.uuid4()) + str(uuid.uuid4()),))
            values = dict(db.execute('SELECT key,value FROM identity'))
        return values

    def _reads(self, installation_id):
        state = self.store.load()
        if state.get('endpoint') != self.endpoint or state.get('installation_id') != installation_id:
            return {}
        return dict(state.get('reads') or {})

    def cached_status(self):
        try:
            identity = self._identity()
            return {'device_inbox_available': True, 'installation_id': identity['id'],
                    'device_notifications_checked': False, 'device_notifications': [],
                    'device_notification_reads': self._reads(identity['id'])}
        except Exception:
            return {'device_inbox_available': True, 'device_notifications_checked': False,
                    'device_notifications': [], 'device_inbox_error': 'SECURE_STORAGE'}

    def _request(self, action, payload, token=''):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': f'CapCap/{APP_VERSION}'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        request = urllib.request.Request(self.endpoint + '/api/telemetry/' + action,
                                         data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=6) as response:
                raw = response.read(524289)
                if len(raw) > 524288:
                    raise ValueError('Inbox response too large')
                result = json.loads(raw.decode('utf-8'))
                if not isinstance(result, dict):
                    raise ValueError('Invalid inbox response')
                return result
        except (OSError, ValueError, UnicodeError, urllib.error.URLError):
            raise SupporterError('NETWORK', 'Cannot load private notifications.') from None

    def refresh(self):
        with self._lock:
            identity = self._identity()
            payload = {'installation_id': identity['id'], 'version': APP_VERSION}
            if identity.get('registered') != 'yes':
                result = self.transport('register', {**payload, 'token': identity['token']})
                if result.get('token') != identity['token']:
                    raise SupporterError('INVALID_DEVICE_SESSION')
                with closing(self.identity_client._db(self.endpoint)) as db, db:
                    db.execute("INSERT OR REPLACE INTO identity VALUES('registered','yes')")
            reply = self.transport('inbox', payload, identity['token'])
            if reply.get('installation_id') != identity['id'] or not isinstance(reply.get('notifications'), list):
                raise SupporterError('INVALID_DEVICE_SESSION')
            items = [item for item in clean_notifications(reply['notifications']) if item.get('private')]
            return {'device_inbox_available': True, 'installation_id': identity['id'],
                    'device_notifications_checked': True, 'device_notifications': items,
                    'device_notification_reads': self._reads(identity['id']), 'device_inbox_error': None}

    def mark_notifications_read(self, status, identifiers):
        with self._lock:
            identity = self._identity()
            if status.get('installation_id') != identity['id']:
                raise SupporterError('INVALID_DEVICE_SESSION')
            reads = self._reads(identity['id'])
            own_ids = {item['id'] for item in status.get('device_notifications', [])}
            for item in notification_items(status):
                if item['id'] in identifiers and item['id'] in own_ids:
                    reads.pop(item['id'], None)
                    reads[item['id']] = item['fingerprint']
            reads = dict(list(reads.items())[-200:])
            # Persist fingerprints only. Key-bearing message text stays in memory.
            self.store.save({'endpoint': self.endpoint, 'installation_id': identity['id'], 'reads': reads})
            return status | {'device_notification_reads': reads}
